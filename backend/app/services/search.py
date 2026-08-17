"""Busca de cartas: catálogo local primeiro, fontes externas só na falta.

O cache local não é otimização acessória — é o que torna a segunda busca pela
mesma carta instantânea, e é dele que sai a meta de resposta em menos de dois
segundos. Uma carta já vista nunca mais sai para a rede.

É também o que faz a busca em português funcionar. O Scryfall devolve o nome
traduzido junto do inglês; gravamos os dois normalizados, e a partir daí "Raio"
encontra Lightning Bolt sem consultar ninguém.

Uma fonte que falha é registrada e ignorada: as demais continuam respondendo
(R5.11). Zerar a busca inteira porque uma API caiu seria trocar resultado parcial
por resultado nenhum.
"""

import asyncio
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date

import structlog
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import Card, Game, Print
from app.matching.normalize import normalize
from app.sources.base import Capability, CatalogQuery, GameCode, PrintRecord
from app.sources.registry import RegistroDeFontes

logger = structlog.get_logger(__name__)

TAMANHO_MINIMO_DO_TERMO = 3
LIMITE_PADRAO = 50


class TermoMuitoCurto(ValueError):
    """O termo é curto demais para justificar uma consulta."""


@dataclass(frozen=True, slots=True)
class PrintEncontrado:
    """Uma impressão como a interface precisa vê-la (R1.6)."""

    id: int
    game: str
    name_en: str
    name_pt: str | None
    set_code: str
    set_name: str
    collector_number: str | None
    language: str
    finish: str
    released_at: date | None


@dataclass(frozen=True, slots=True)
class ResultadoDeBusca:
    items: list[PrintEncontrado]
    total: int
    truncated: bool


class ServicoDeBusca:
    """Resolve um termo em impressões, populando o catálogo local quando falta."""

    def __init__(
        self,
        registro: RegistroDeFontes,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
    ) -> None:
        self._registro = registro
        self._fabrica = fabrica_de_sessoes

    async def buscar(
        self, game: GameCode, termo: str, limite: int = LIMITE_PADRAO
    ) -> ResultadoDeBusca:
        """Busca por nome, em português ou inglês.

        A validação vem antes de qualquer I/O: um termo curto demais não deve
        custar uma requisição a ninguém (R1.5).
        """
        limpo = termo.strip()
        if len(limpo) < TAMANHO_MINIMO_DO_TERMO:
            raise TermoMuitoCurto(
                f"o parâmetro term precisa de ao menos "
                f"{TAMANHO_MINIMO_DO_TERMO} caracteres, recebeu {len(limpo)}"
            )

        local = await self._buscar_local(game, limpo, limite)
        if local.items:
            return local

        await self._popular_do_catalogo(game, limpo, limite)
        return await self._buscar_local(game, limpo, limite)

    async def _buscar_local(
        self, game: GameCode, termo: str, limite: int
    ) -> ResultadoDeBusca:
        alvo = f"%{normalize(termo)}%"
        consulta = (
            select(Print, Card, Game)
            .join(Card, Card.id == Print.card_id)
            .join(Game, Game.id == Card.game_id)
            .where(
                Game.code == game.value,
                or_(Card.normalized_en.like(alvo), Card.normalized_pt.like(alvo)),
            )
        )

        async with self._fabrica() as sessao:
            total = await sessao.scalar(
                select(func.count()).select_from(consulta.subquery())
            )
            # No SQLite o NULL é menor que qualquer valor, então em DESC as
            # impressões sem data de lançamento caem naturalmente no fim.
            linhas = await sessao.execute(
                consulta.order_by(Print.released_at.desc(), Print.id).limit(limite)
            )
            itens = [
                PrintEncontrado(
                    id=impressao.id,
                    game=jogo.code,
                    name_en=carta.name_en,
                    name_pt=carta.name_pt,
                    set_code=impressao.set_code,
                    set_name=impressao.set_name,
                    collector_number=impressao.collector_number,
                    language=impressao.language,
                    finish=impressao.finish,
                    released_at=impressao.released_at,
                )
                for impressao, carta, jogo in linhas.all()
            ]

        contagem = int(total or 0)
        return ResultadoDeBusca(
            items=itens, total=contagem, truncated=contagem > len(itens)
        )

    async def _popular_do_catalogo(
        self, game: GameCode, termo: str, limite: int
    ) -> None:
        fontes = self._registro.for_game(game, Capability.CATALOG)
        if not fontes:
            logger.warning("sem_fonte_de_catalogo", game=game.value)
            return

        consulta = CatalogQuery(game=game, term=termo, limit=limite)
        # Concorrente: a latência da busca é a da fonte mais lenta, não a soma.
        resultados = await asyncio.gather(
            *(fonte.search_catalog(consulta) for fonte in fontes),
            return_exceptions=True,
        )

        registros: list[tuple[str, PrintRecord]] = []
        for fonte, resultado in zip(fontes, resultados, strict=True):
            if isinstance(resultado, BaseException):
                logger.warning(
                    "fonte_de_catalogo_falhou",
                    provider=fonte.code,
                    game=game.value,
                    motivo=str(resultado),
                )
                continue
            registros.extend((fonte.code, registro) for registro in resultado)

        if registros:
            await self._persistir(game, registros)

    async def _persistir(
        self, game: GameCode, registros: Sequence[tuple[str, PrintRecord]]
    ) -> None:
        async with self._fabrica() as sessao:
            try:
                jogo = (
                    await sessao.execute(select(Game).where(Game.code == game.value))
                ).scalar_one()

                conhecidas: dict[str, Card] = {}
                for codigo_da_fonte, registro in registros:
                    carta = await self._carta(sessao, jogo, registro, conhecidas)
                    await self._impressao(sessao, carta, codigo_da_fonte, registro)

                await sessao.commit()
            except Exception as erro:
                await sessao.rollback()
                raise RuntimeError(
                    f"falha ao gravar o catálogo local de {game.value}"
                ) from erro

        logger.info(
            "catalogo_local_atualizado", game=game.value, registros=len(registros)
        )

    async def _carta(
        self,
        sessao: AsyncSession,
        jogo: Game,
        registro: PrintRecord,
        conhecidas: dict[str, Card],
    ) -> Card:
        normalizado = normalize(registro.name_en)
        carta = conhecidas.get(normalizado)
        if carta is None:
            carta = (
                await sessao.execute(
                    select(Card).where(
                        Card.game_id == jogo.id, Card.normalized_en == normalizado
                    )
                )
            ).scalar_one_or_none()

        if carta is None:
            carta = Card(
                game_id=jogo.id,
                name_en=registro.name_en,
                normalized_en=normalizado,
                name_pt=registro.name_pt,
                normalized_pt=(
                    normalize(registro.name_pt) if registro.name_pt else None
                ),
            )
            sessao.add(carta)
            await sessao.flush()
        elif registro.name_pt and not carta.name_pt:
            # A tradução pode chegar numa passada posterior; preenche sem
            # sobrescrever o que já existe.
            carta.name_pt = registro.name_pt
            carta.normalized_pt = normalize(registro.name_pt)

        conhecidas[normalizado] = carta
        return carta

    async def _impressao(
        self,
        sessao: AsyncSession,
        carta: Card,
        codigo_da_fonte: str,
        registro: PrintRecord,
    ) -> None:
        existente = (
            await sessao.execute(
                select(Print).where(
                    Print.catalog_source == codigo_da_fonte,
                    Print.external_id == registro.external_id,
                )
            )
        ).scalar_one_or_none()
        if existente is not None:
            return

        sessao.add(
            Print(
                card_id=carta.id,
                set_code=registro.set_code,
                set_name=registro.set_name,
                collector_number=registro.collector_number,
                language=registro.language,
                finish=registro.finish,
                catalog_source=codigo_da_fonte,
                external_id=registro.external_id,
                released_at=registro.released_at,
            )
        )
