"""Comparação de preços: uma linha por mercado, cada ausência com nome próprio.

Três regras carregam este módulo:

**A linha é do mercado, não do provedor.** Uma única chamada ao Scryfall devolve
o preço do TCGplayer e o do Cardmarket; emitir uma linha por chamada nomearia o
mensageiro. O vínculo (jogo, mercado) → provedor vive no banco, e é ele que diz
quem perguntar (R5.15, R5.17).

**Nenhuma linha some.** Toda ausência vira um ``status``, nunca uma omissão. São
cinco maneiras diferentes de não ter preço, e confundi-las mente para o usuário:
não achou a carta, ainda não foi coletada, está sendo coletada agora, a fonte
falhou, ou a integração não existe.

**O matcher não é chamado aqui.** As fontes implementadas são APIs consultadas
por identidade exata — o Scryfall busca em ``/cards/{edicao}/{numero}``, então a
URL já *é* a identificação e não há candidato a escolher. O casamento existe para
vitrine raspada, que a task 9 não conseguiu entregar; quando a primeira aparecer,
é aqui que ela entra.
"""

import asyncio
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal
from typing import Protocol

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.models import (
    Card,
    CollectionTask,
    Game,
    Market,
    PriceQuote,
    Print,
    Provider,
    ProviderMarket,
    agora_utc,
)
from app.services.fx import Conversion
from app.sources.base import Capability, GameCode, PrintRef, QuoteRecord
from app.sources.registry import RegistroDeFontes, SourceKind

logger = structlog.get_logger(__name__)

VALIDADE = timedelta(hours=24)
CENTAVO = Decimal("0.01")

PRECIFICADO = "priced"
NAO_ENCONTRADO = "not_found"
NAO_COLETADO = "not_collected_yet"
COLETA_EM_ANDAMENTO = "collection_in_progress"
FALHOU = "failed"
INDISPONIVEL = "unavailable"


class ImpressaoDesconhecida(LookupError):
    """Não existe impressão com o id pedido."""


class Cambio(Protocol):
    """O que a comparação precisa do câmbio — só a conversão."""

    async def to_brl(self, amount: Decimal, currency: str) -> Conversion | None: ...


@dataclass(frozen=True, slots=True)
class LinhaDeComparacao:
    """Uma linha da tabela: um mercado e o que se sabe do preço dele."""

    market: str
    provider: str
    kind: str
    status: str
    amount: Decimal | None = None
    currency: str | None = None
    amount_brl: Decimal | None = None
    fx_rate: Decimal | None = None
    fx_stale: bool = False
    # Quando a taxa foi obtida. Fica None numa linha lida do banco: price_quote
    # guarda a taxa aplicada, não o instante em que ela foi buscada.
    fx_fetched_at: datetime | None = None
    collected_at: datetime | None = None
    stale: bool = False
    listing_url: str | None = None
    failure_reason: str | None = None


@dataclass(frozen=True, slots=True)
class FalhaDeFonte:
    """Uma fonte que não respondeu, e os mercados que ela teria servido.

    A falha é do **provedor**: é ele que emitiu a requisição. Listar os mercados
    junto é o que permite à interface ligar cada linha ``failed`` à sua causa.
    """

    provider: str
    markets: tuple[str, ...]
    reason: str


@dataclass(frozen=True, slots=True)
class ResultadoDaComparacao:
    rows: tuple[LinhaDeComparacao, ...]
    failures: tuple[FalhaDeFonte, ...]


@dataclass(frozen=True, slots=True)
class _Vinculo:
    """Um mercado e quem deveria servi-lo neste jogo."""

    market_code: str
    market_id: int
    provider_code: str
    provider_id: int


def _de_centavos(centavos: int) -> Decimal:
    return (Decimal(centavos) / 100).quantize(CENTAVO)


def _para_centavos(valor: Decimal) -> int:
    return int(valor.quantize(CENTAVO, rounding=ROUND_HALF_UP) * 100)


class ServicoDeComparacao:
    """Monta a tabela de comparação de uma impressão."""

    def __init__(
        self,
        registro: RegistroDeFontes,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        cambio: Cambio,
    ) -> None:
        self._registro = registro
        self._fabrica = fabrica_de_sessoes
        self._cambio = cambio

    async def comparar(self, print_id: int) -> ResultadoDaComparacao:
        ref, game_id, jogo = await self._referencia(print_id)
        vinculos = await self._vinculos(game_id)

        # Um provedor, uma requisição — mesmo servindo dois mercados.
        por_provedor: dict[str, list[_Vinculo]] = {}
        for vinculo in vinculos:
            por_provedor.setdefault(vinculo.provider_code, []).append(vinculo)

        servidos = {
            fonte.code
            for fonte in self._registro.for_game(jogo, Capability.PRICES)
        }

        linhas: list[LinhaDeComparacao] = []
        falhas: list[FalhaDeFonte] = []
        tarefas = []

        for codigo, grupo in por_provedor.items():
            if codigo not in servidos:
                linhas.extend(self._indisponiveis(codigo, grupo))
            elif self._registro.kind_de(codigo) is SourceKind.LIVE:
                tarefas.append(self._ao_vivo(codigo, grupo, ref, print_id))
            else:
                linhas.extend(await self._armazenado(codigo, grupo, print_id))

        # return_exceptions garante que uma fonte que estoure de um jeito não
        # previsto não leve as outras junto — a promessa da R5.11.
        for resultado in await asyncio.gather(*tarefas, return_exceptions=True):
            if isinstance(resultado, BaseException):
                logger.error(
                    "comparacao_falhou_de_forma_inesperada", erro=str(resultado)
                )
                continue
            novas, falha = resultado
            linhas.extend(novas)
            if falha is not None:
                falhas.append(falha)

        linhas.sort(key=_ordem)
        logger.info(
            "comparacao_montada",
            print_id=print_id,
            linhas=len(linhas),
            com_preco=sum(1 for linha in linhas if linha.status == PRECIFICADO),
            falhas=len(falhas),
        )
        return ResultadoDaComparacao(rows=tuple(linhas), failures=tuple(falhas))

    async def _referencia(self, print_id: int) -> tuple[PrintRef, int, GameCode]:
        consulta = (
            select(Print, Card, Game)
            .join(Card, Card.id == Print.card_id)
            .join(Game, Game.id == Card.game_id)
            .where(Print.id == print_id)
        )
        async with self._fabrica() as sessao:
            linha = (await sessao.execute(consulta)).first()

        if linha is None:
            raise ImpressaoDesconhecida(f"impressão {print_id} não encontrada")

        impressao, carta, jogo = linha
        ref = PrintRef(
            game=GameCode(jogo.code),
            name_en=carta.name_en,
            name_pt=carta.name_pt,
            set_code=impressao.set_code,
            collector_number=impressao.collector_number,
            language=impressao.language,
            finish=impressao.finish,
        )
        return ref, jogo.id, GameCode(jogo.code)

    async def _vinculos(self, game_id: int) -> list[_Vinculo]:
        """Os mercados habilitados deste jogo e quem serve cada um (R2.1)."""
        consulta = (
            select(Market.code, Market.id, Provider.code, Provider.id)
            .join(ProviderMarket, ProviderMarket.market_id == Market.id)
            .join(Provider, Provider.id == ProviderMarket.provider_id)
            .where(ProviderMarket.game_id == game_id, Market.enabled.is_(True))
            .order_by(Market.code)
        )
        async with self._fabrica() as sessao:
            linhas = (await sessao.execute(consulta)).all()

        return [
            _Vinculo(
                market_code=codigo_mercado,
                market_id=id_mercado,
                provider_code=codigo_provedor,
                provider_id=id_provedor,
            )
            for codigo_mercado, id_mercado, codigo_provedor, id_provedor in linhas
        ]

    def _kind_declarado(self, codigo: str) -> str:
        """O tipo que a configuração declara, mesmo sem fonte implementada."""
        try:
            return self._registro.kind_de(codigo).value
        except Exception:
            return SourceKind.COLLECTION_ONLY.value

    def _indisponiveis(
        self, codigo: str, grupo: list[_Vinculo]
    ) -> list[LinhaDeComparacao]:
        """O mercado existe no banco, a integração não existe no código.

        Some sozinho quando o provedor ganhar uma fonte — não há lista de
        exceção mantida à mão em lugar nenhum.
        """
        motivo = f"não há integração de preço implementada para o provedor {codigo}"
        logger.info(
            "mercado_sem_integracao",
            provider=codigo,
            markets=[v.market_code for v in grupo],
        )
        return [
            LinhaDeComparacao(
                market=vinculo.market_code,
                provider=codigo,
                kind=self._kind_declarado(codigo),
                status=INDISPONIVEL,
                failure_reason=motivo,
            )
            for vinculo in grupo
        ]

    async def _ao_vivo(
        self, codigo: str, grupo: list[_Vinculo], ref: PrintRef, print_id: int
    ) -> tuple[list[LinhaDeComparacao], FalhaDeFonte | None]:
        """Consulta o provedor agora e reparte a resposta entre seus mercados."""
        fonte = self._registro.get(codigo)
        try:
            cotacoes = await fonte.fetch_prices(ref)
        except Exception as erro:
            motivo = str(erro) or type(erro).__name__
            logger.warning("fonte_falhou", provider=codigo, motivo=motivo)
            falha = FalhaDeFonte(
                provider=codigo,
                markets=tuple(v.market_code for v in grupo),
                reason=motivo,
            )
            return (
                [
                    LinhaDeComparacao(
                        market=vinculo.market_code,
                        provider=codigo,
                        kind=SourceKind.LIVE.value,
                        status=FALHOU,
                        failure_reason=motivo,
                    )
                    for vinculo in grupo
                ],
                falha,
            )

        por_mercado: dict[str, QuoteRecord] = {c.market_code: c for c in cotacoes}
        linhas: list[LinhaDeComparacao] = []
        for vinculo in grupo:
            cotacao = por_mercado.get(vinculo.market_code)
            if cotacao is None:
                # R2.9: o provedor respondeu, e não tinha essa carta neste
                # mercado. É diferente de falhar, e a linha diz qual dos dois.
                linhas.append(
                    LinhaDeComparacao(
                        market=vinculo.market_code,
                        provider=codigo,
                        kind=SourceKind.LIVE.value,
                        status=NAO_ENCONTRADO,
                    )
                )
                continue
            linhas.append(await self._precificada(codigo, vinculo, cotacao, print_id))

        return linhas, None

    async def _precificada(
        self, codigo: str, vinculo: _Vinculo, cotacao: QuoteRecord, print_id: int
    ) -> LinhaDeComparacao:
        conversao = await self._cambio.to_brl(cotacao.amount, cotacao.currency)
        instante = agora_utc()

        await self._gravar(print_id, vinculo, cotacao, conversao, instante)

        return LinhaDeComparacao(
            market=vinculo.market_code,
            provider=codigo,
            kind=SourceKind.LIVE.value,
            status=PRECIFICADO,
            amount=cotacao.amount,
            currency=cotacao.currency,
            # R4.4: sem taxa, o valor original fica e a coluna em real some.
            amount_brl=conversao.amount_brl if conversao else None,
            fx_rate=conversao.rate if conversao else None,
            fx_stale=conversao.stale if conversao else False,
            fx_fetched_at=conversao.fetched_at if conversao else None,
            collected_at=instante,
            stale=False,
            listing_url=cotacao.listing_url,
        )

    async def _gravar(
        self,
        print_id: int,
        vinculo: _Vinculo,
        cotacao: QuoteRecord,
        conversao: Conversion | None,
        instante: datetime,
    ) -> None:
        """Grava o ponto de preço. A linha da tela de hoje é o histórico de amanhã.

        Falhar aqui não pode custar a comparação: o usuário perde um ponto de
        série, não a resposta que pediu.
        """
        try:
            async with self._fabrica() as sessao:
                sessao.add(
                    PriceQuote(
                        print_id=print_id,
                        market_id=vinculo.market_id,
                        amount_cents=_para_centavos(cotacao.amount),
                        currency=cotacao.currency,
                        amount_brl_cents=(
                            _para_centavos(conversao.amount_brl) if conversao else None
                        ),
                        fx_rate=float(conversao.rate) if conversao else None,
                        fx_stale=conversao.stale if conversao else False,
                        listing_url=cotacao.listing_url,
                        collected_at=instante,
                    )
                )
                await sessao.commit()
        except Exception as erro:
            logger.error(
                "falha_ao_gravar_cotacao",
                print_id=print_id,
                market=vinculo.market_code,
                motivo=str(erro),
            )

    async def _armazenado(
        self, codigo: str, grupo: list[_Vinculo], print_id: int
    ) -> list[LinhaDeComparacao]:
        """Lê o que o coletor já trouxe. Não emite requisição alguma (R2.4)."""
        agora = agora_utc()
        linhas: list[LinhaDeComparacao] = []

        async with self._fabrica() as sessao:
            for vinculo in grupo:
                cotacao = await self._ultima_cotacao(sessao, print_id, vinculo)
                if cotacao is None:
                    linhas.append(
                        LinhaDeComparacao(
                            market=vinculo.market_code,
                            provider=codigo,
                            kind=SourceKind.COLLECTION_ONLY.value,
                            status=await self._ausencia(sessao, print_id, vinculo),
                        )
                    )
                    continue

                linhas.append(
                    LinhaDeComparacao(
                        market=vinculo.market_code,
                        provider=codigo,
                        kind=SourceKind.COLLECTION_ONLY.value,
                        status=PRECIFICADO,
                        amount=_de_centavos(cotacao.amount_cents),
                        currency=cotacao.currency,
                        amount_brl=(
                            _de_centavos(cotacao.amount_brl_cents)
                            if cotacao.amount_brl_cents is not None
                            else None
                        ),
                        fx_rate=(
                            Decimal(str(cotacao.fx_rate))
                            if cotacao.fx_rate is not None
                            else None
                        ),
                        fx_stale=cotacao.fx_stale,
                        collected_at=cotacao.collected_at,
                        # R2.8: preço velho continua aparecendo, mas avisado.
                        stale=(agora - cotacao.collected_at) >= VALIDADE,
                        listing_url=cotacao.listing_url,
                    )
                )

        return linhas

    async def _ultima_cotacao(
        self, sessao: AsyncSession, print_id: int, vinculo: _Vinculo
    ) -> PriceQuote | None:
        consulta = (
            select(PriceQuote)
            .where(
                PriceQuote.print_id == print_id,
                PriceQuote.market_id == vinculo.market_id,
            )
            .order_by(PriceQuote.collected_at.desc())
            .limit(1)
        )
        return (await sessao.execute(consulta)).scalar_one_or_none()

    async def _ausencia(
        self, sessao: AsyncSession, print_id: int, vinculo: _Vinculo
    ) -> str:
        """Distingue "a fila já sabe" de "ninguém pediu ainda" (R2.5)."""
        consulta = (
            select(CollectionTask.id)
            .where(
                CollectionTask.print_id == print_id,
                CollectionTask.provider_id == vinculo.provider_id,
                CollectionTask.status == "pending",
            )
            .limit(1)
        )
        pendente = (await sessao.execute(consulta)).first()
        return COLETA_EM_ANDAMENTO if pendente is not None else NAO_COLETADO


def _ordem(linha: LinhaDeComparacao) -> tuple[int, Decimal, str]:
    """Mais barata primeiro; sem preço no fim (R2.6).

    O preço sem conversão fica entre os dois: tem valor, mas não em real, então
    não dá para compará-lo com os outros — e escondê-lo no fim, junto das linhas
    vazias, apagaria a informação de que existe preço ali.
    """
    if linha.status == PRECIFICADO and linha.amount_brl is not None:
        return (0, linha.amount_brl, linha.market)
    if linha.status == PRECIFICADO:
        return (1, Decimal(0), linha.market)
    return (2, Decimal(0), linha.market)
