"""Lista de desejos: o que o coletor visita todo dia.

Ela define o **escopo** da coleta agendada — o coletor busca preço do que está
aqui e de mais nada (R7.6). Duas regras assimétricas dão a forma do módulo:

**Incluir manda buscar na hora.** A carta recém-adicionada entra na fila com
prioridade imediata, à frente da varredura noturna inteira, para que o usuário
veja preço em segundos e não na madrugada seguinte.

**Remover não apaga nada do que já foi medido.** As cotações ficam. Parar de
acompanhar é uma decisão sobre o futuro; apagar o histórico destruiria meses de
série que não voltam.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

import structlog
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.collector.queue import (
    ESTADOS_ATIVOS,
    PRIORIDADE_IMEDIATA,
    FalhaAoEnfileirar,
    enfileirar,
)
from app.db.models import (
    Card,
    CollectionTask,
    Game,
    Market,
    PriceQuote,
    Print,
    WishlistItem,
)
from app.services.erros import ImpressaoDesconhecida
from app.sources.base import Capability, GameCode
from app.sources.registry import RegistroDeFontes

logger = structlog.get_logger(__name__)

CENTAVO = Decimal("0.01")


class NaoEstaNaLista(LookupError):
    """A impressão pedida não está sendo acompanhada."""


@dataclass(frozen=True, slots=True)
class ResultadoDeInclusao:
    print_id: int
    already_tracked: bool
    enqueued: tuple[str, ...]


@dataclass(frozen=True, slots=True)
class ItemDaLista:
    """Uma carta acompanhada, com o preço mais recente que se conhece dela."""

    print_id: int
    game: str
    name_en: str
    name_pt: str | None
    set_code: str
    set_name: str
    collector_number: str | None
    language: str
    finish: str
    added_at: datetime
    amount_brl: Decimal | None = None
    market: str | None = None
    collected_at: datetime | None = None
    # Há coleta enfileirada ou em execução para esta impressão (R6.3). Sem este
    # campo, a tela teria de deduzir "coletando" de "sem preço" — e diria isso
    # para sempre sobre uma carta cuja coleta já falhou ou já não achou preço.
    collection_pending: bool = False


def _de_centavos(centavos: int) -> Decimal:
    return (Decimal(centavos) / 100).quantize(CENTAVO)


class ServicoDeListaDeDesejos:
    """Inclui, remove e lista as impressões acompanhadas."""

    def __init__(
        self,
        registro: RegistroDeFontes,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
    ) -> None:
        self._registro = registro
        self._fabrica = fabrica_de_sessoes

    async def adicionar(self, print_id: int) -> ResultadoDeInclusao:
        jogo = await self._jogo_da_impressao(print_id)

        async with self._fabrica() as sessao:
            existente = (
                await sessao.execute(
                    select(WishlistItem.id).where(WishlistItem.print_id == print_id)
                )
            ).first()
            if existente is not None:
                # R6.4: nada muda, e nada é enfileirado. Reenfileirar aqui
                # gastaria requisição contra o orçamento de ritmo à toa.
                logger.info("impressao_ja_acompanhada", print_id=print_id)
                return ResultadoDeInclusao(print_id, already_tracked=True, enqueued=())

            sessao.add(WishlistItem(print_id=print_id))
            await sessao.commit()

        codigos = self._fontes_de_preco(jogo)
        enfileirados: Sequence[str] = ()
        if codigos:
            try:
                enfileirados = await enfileirar(
                    self._fabrica,
                    print_id=print_id,
                    codigos=codigos,
                    priority=PRIORIDADE_IMEDIATA,
                )
            except FalhaAoEnfileirar as erro:
                # Deliberado: a entrada vale mais que a coleta imediata. A
                # varredura das 03:00 cobre esta carta de qualquer forma.
                logger.error(
                    "falha_ao_enfileirar_primeira_coleta",
                    print_id=print_id,
                    motivo=str(erro),
                    consequencia="a varredura diaria cobre",
                )
        else:
            logger.warning(
                "sem_fonte_de_preco_para_o_jogo", print_id=print_id, game=jogo.value
            )

        logger.info(
            "impressao_acompanhada", print_id=print_id, enfileirados=list(enfileirados)
        )
        return ResultadoDeInclusao(
            print_id, already_tracked=False, enqueued=tuple(enfileirados)
        )

    async def remover(self, print_id: int) -> None:
        """Apaga a entrada. As cotações ficam onde estão (R6.5)."""
        async with self._fabrica() as sessao:
            # Confere antes de apagar em vez de olhar o rowcount depois: o
            # resultado de um DELETE assíncrono não expõe rowcount de forma
            # tipada, e "não estava lá" é uma resposta, não um detalhe do driver.
            existente = (
                await sessao.execute(
                    select(WishlistItem.id).where(WishlistItem.print_id == print_id)
                )
            ).first()
            if existente is None:
                raise NaoEstaNaLista(
                    f"a impressão {print_id} não está na lista de desejos"
                )

            await sessao.execute(
                delete(WishlistItem).where(WishlistItem.print_id == print_id)
            )
            await sessao.commit()

        logger.info("impressao_removida_da_lista", print_id=print_id)

    async def listar(self) -> list[ItemDaLista]:
        """As cartas acompanhadas, cada uma com sua cotação mais recente (R6.6)."""
        consulta = (
            select(WishlistItem, Print, Card, Game)
            .join(Print, Print.id == WishlistItem.print_id)
            .join(Card, Card.id == Print.card_id)
            .join(Game, Game.id == Card.game_id)
            .order_by(WishlistItem.added_at.desc(), WishlistItem.id.desc())
        )

        async with self._fabrica() as sessao:
            linhas = (await sessao.execute(consulta)).all()
            itens: list[ItemDaLista] = []
            for entrada, impressao, carta, jogo in linhas:
                cotacao = await self._cotacao_mais_recente(sessao, entrada.print_id)
                itens.append(
                    ItemDaLista(
                        print_id=entrada.print_id,
                        game=jogo.code,
                        name_en=carta.name_en,
                        name_pt=carta.name_pt,
                        set_code=impressao.set_code,
                        set_name=impressao.set_name,
                        collector_number=impressao.collector_number,
                        language=impressao.language,
                        finish=impressao.finish,
                        added_at=entrada.added_at,
                        amount_brl=(
                            _de_centavos(cotacao[0]) if cotacao is not None else None
                        ),
                        market=cotacao[1] if cotacao is not None else None,
                        collected_at=cotacao[2] if cotacao is not None else None,
                        collection_pending=await self._tem_coleta_ativa(
                            sessao, entrada.print_id
                        ),
                    )
                )

        return itens

    async def _tem_coleta_ativa(self, sessao: AsyncSession, print_id: int) -> bool:
        """Se alguma fonte ainda deve visitar esta impressão."""
        consulta = (
            select(CollectionTask.id)
            .where(
                CollectionTask.print_id == print_id,
                CollectionTask.status.in_(ESTADOS_ATIVOS),
            )
            .limit(1)
        )
        return (await sessao.execute(consulta)).first() is not None

    async def _cotacao_mais_recente(
        self, sessao: AsyncSession, print_id: int
    ) -> tuple[int, str, datetime] | None:
        """O valor em real mais novo desta impressão, e de qual mercado veio.

        Só entra quem tem valor em real: uma linha sem conversão não serve para
        a coluna que a lista mostra.
        """
        consulta = (
            select(PriceQuote.amount_brl_cents, Market.code, PriceQuote.collected_at)
            .join(Market, Market.id == PriceQuote.market_id)
            .where(
                PriceQuote.print_id == print_id,
                PriceQuote.amount_brl_cents.is_not(None),
            )
            .order_by(PriceQuote.collected_at.desc(), PriceQuote.id.desc())
            .limit(1)
        )
        linha = (await sessao.execute(consulta)).first()
        if linha is None:
            return None
        centavos, mercado, instante = linha
        return int(centavos), str(mercado), instante

    async def _jogo_da_impressao(self, print_id: int) -> GameCode:
        consulta = (
            select(Game.code)
            .join(Card, Card.game_id == Game.id)
            .join(Print, Print.card_id == Card.id)
            .where(Print.id == print_id)
        )
        async with self._fabrica() as sessao:
            codigo = (await sessao.execute(consulta)).scalar_one_or_none()

        if codigo is None:
            raise ImpressaoDesconhecida(f"impressão {print_id} não encontrada")
        return GameCode(codigo)

    def _fontes_de_preco(self, jogo: GameCode) -> list[str]:
        """As fontes que realmente sabem dar preço deste jogo.

        Enfileirar para um provedor sem integração criaria uma tarefa que o
        trabalhador só consegue falhar três vezes antes de desistir.
        """
        return [
            fonte.code
            for fonte in self._registro.for_game(jogo, Capability.PRICES)
        ]


__all__ = [
    "ImpressaoDesconhecida",
    "ItemDaLista",
    "NaoEstaNaLista",
    "ResultadoDeInclusao",
    "ServicoDeListaDeDesejos",
]
