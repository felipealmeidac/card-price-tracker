"""Histórico de preços: a série que o gráfico desenha.

Não existe tabela de histórico. ``price_quote`` é append-only e serve às duas
leituras: a linha mais recente por ``(impressão, mercado)`` é a comparação, e a
coleção inteira é a série. Uma tabela separada de "preço atual" exigiria manter
as duas em sincronia, e é dessa sincronia que nascem os preços contraditórios.

Duas regras de recorte importam mais que o resto:

**Só entra ponto com valor em real.** É um gráfico de reais; uma cotação que
nunca foi convertida não tem onde ser plotada. Contá-la para o mínimo de dois
pontos faria a tela prometer uma linha que ela não consegue desenhar.

**Menos de dois pontos não vira gráfico.** Um ponto isolado desenhado como série
sugere uma tendência que ninguém mediu (R8.3).
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import Decimal
from typing import Any

import structlog
from sqlalchemy import select

from app.db.models import Market, PriceQuote, Print, agora_utc
from app.services.erros import ImpressaoDesconhecida
from app.services.precos import de_centavos

logger = structlog.get_logger(__name__)

PERIODOS_PERMITIDOS = (30, 90, 365)
PERIODO_PADRAO = 90
# Dois: o menor número de pontos que define um segmento de reta.
PONTOS_MINIMOS = 2


class PeriodoInvalido(ValueError):
    """O período pedido não é um dos oferecidos pela interface."""


@dataclass(frozen=True, slots=True)
class Ponto:
    collected_at: datetime
    amount_brl: Decimal


@dataclass(frozen=True, slots=True)
class Serie:
    """A linha de um mercado no gráfico, do ponto mais antigo ao mais novo."""

    market: str
    points: tuple[Ponto, ...]


@dataclass(frozen=True, slots=True)
class Estatisticas:
    """Resumo do período. ``latest`` é o mais recente no tempo, não o maior."""

    minimum: Decimal
    maximum: Decimal
    latest: Decimal


@dataclass(frozen=True, slots=True)
class Historico:
    days: int
    series: tuple[Serie, ...] = ()
    stats: Estatisticas | None = None
    insufficient: bool = False


class ServicoDeHistorico:
    """Monta a série de preços de uma impressão."""

    def __init__(
        self,
        fabrica_de_sessoes: Callable[[], Any],
        agora: Callable[[], datetime] = agora_utc,
    ) -> None:
        self._fabrica = fabrica_de_sessoes
        self._agora = agora

    async def serie(
        self, print_id: int, days: int = PERIODO_PADRAO
    ) -> Historico:
        """A série do período, uma por mercado, com o resumo do intervalo."""
        # Antes de qualquer I/O: recusar um período inválido depois da consulta
        # gastaria banco para negar uma entrada que a assinatura já rejeita.
        if days not in PERIODOS_PERMITIDOS:
            permitidos = ", ".join(str(d) for d in PERIODOS_PERMITIDOS)
            raise PeriodoInvalido(
                f"days precisa ser um de {permitidos}; recebido {days}"
            )

        await self._exigir_impressao(print_id)

        desde = self._agora() - timedelta(days=days)
        consulta = (
            select(Market.code, PriceQuote.collected_at, PriceQuote.amount_brl_cents)
            .join(Market, Market.id == PriceQuote.market_id)
            .where(
                PriceQuote.print_id == print_id,
                PriceQuote.collected_at >= desde,
                # Um gráfico de reais não plota o que não foi convertido.
                PriceQuote.amount_brl_cents.is_not(None),
            )
            .order_by(Market.code, PriceQuote.collected_at)
        )
        async with self._fabrica() as sessao:
            linhas = (await sessao.execute(consulta)).all()

        if len(linhas) < PONTOS_MINIMOS:
            logger.info(
                "historico_insuficiente",
                print_id=print_id,
                days=days,
                pontos=len(linhas),
            )
            return Historico(days=days, insufficient=True)

        por_mercado: dict[str, list[Ponto]] = {}
        for mercado, instante, centavos in linhas:
            por_mercado.setdefault(str(mercado), []).append(
                Ponto(collected_at=instante, amount_brl=de_centavos(int(centavos)))
            )

        series = tuple(
            Serie(market=mercado, points=tuple(pontos))
            for mercado, pontos in sorted(por_mercado.items())
        )

        valores = [de_centavos(int(centavos)) for _, _, centavos in linhas]
        # O mais recente é o último no tempo, e as linhas vêm ordenadas por
        # mercado — então a ordenação por instante tem de ser feita aqui.
        mais_recente = max(linhas, key=lambda linha: linha[1])

        return Historico(
            days=days,
            series=series,
            stats=Estatisticas(
                minimum=min(valores),
                maximum=max(valores),
                latest=de_centavos(int(mais_recente[2])),
            ),
            insufficient=False,
        )

    async def _exigir_impressao(self, print_id: int) -> None:
        """Separa "essa carta não existe" de "essa carta ainda não tem série"."""
        async with self._fabrica() as sessao:
            existe = (
                await sessao.execute(select(Print.id).where(Print.id == print_id))
            ).first()

        if existe is None:
            raise ImpressaoDesconhecida(f"impressão {print_id} não encontrada")
