"""Conversão e gravação de um ponto de preço.

Dois chamadores precisam exatamente do mesmo cálculo: a comparação, quando
consulta uma fonte ao vivo, e o coletor, quando drena a fila. Duplicar o
arredondamento em centavos entre eles seria o jeito mais fácil de a tela e o
histórico discordarem em um centavo sem ninguém saber por quê.

A separação entre **converter** e **gravar** existe porque os dois tratam a
falha de escrita de forma oposta: a comparação segue mostrando a linha, o
coletor precisa saber que falhou para tentar de novo. Ambos convertem igual.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_HALF_UP, Decimal
from typing import Any, Protocol

import structlog

from app.db.models import PriceQuote
from app.services.fx import Conversion
from app.sources.base import QuoteRecord

logger = structlog.get_logger(__name__)

CENTAVO = Decimal("0.01")


class Cambio(Protocol):
    """O que a precificação precisa do câmbio — só a conversão."""

    async def to_brl(self, amount: Decimal, currency: str) -> Conversion | None: ...


def de_centavos(centavos: int) -> Decimal:
    return (Decimal(centavos) / 100).quantize(CENTAVO)


def para_centavos(valor: Decimal) -> int:
    """Centavos inteiros, meio para cima — a mesma regra do serviço de câmbio."""
    return int(valor.quantize(CENTAVO, rounding=ROUND_HALF_UP) * 100)


@dataclass(frozen=True, slots=True)
class CotacaoConvertida:
    """Um preço pronto para virar linha na tela e ponto no histórico."""

    market_id: int
    amount: Decimal
    currency: str
    collected_at: datetime
    amount_brl: Decimal | None = None
    fx_rate: Decimal | None = None
    fx_stale: bool = False
    fx_fetched_at: datetime | None = None
    listing_url: str | None = None


async def converter(
    cambio: Cambio,
    cotacao: QuoteRecord,
    *,
    market_id: int,
    instante: datetime,
) -> CotacaoConvertida:
    """Aplica o câmbio. Sem taxa alguma, o valor original permanece (R4.4)."""
    conversao = await cambio.to_brl(cotacao.amount, cotacao.currency)
    return CotacaoConvertida(
        market_id=market_id,
        amount=cotacao.amount,
        currency=cotacao.currency,
        collected_at=instante,
        amount_brl=conversao.amount_brl if conversao else None,
        fx_rate=conversao.rate if conversao else None,
        fx_stale=conversao.stale if conversao else False,
        fx_fetched_at=conversao.fetched_at if conversao else None,
        listing_url=cotacao.listing_url,
    )


async def gravar(
    fabrica_de_sessoes: Callable[[], Any],
    print_id: int,
    convertida: CotacaoConvertida,
) -> bool:
    """Grava o ponto. Devolve se conseguiu, em vez de propagar.

    Quem chama decide o que fazer com o não: a comparação segue devolvendo a
    linha, o coletor conta como tentativa falha e volta na próxima.
    """
    try:
        async with fabrica_de_sessoes() as sessao:
            sessao.add(
                PriceQuote(
                    print_id=print_id,
                    market_id=convertida.market_id,
                    amount_cents=para_centavos(convertida.amount),
                    currency=convertida.currency,
                    amount_brl_cents=(
                        para_centavos(convertida.amount_brl)
                        if convertida.amount_brl is not None
                        else None
                    ),
                    fx_rate=(
                        float(convertida.fx_rate)
                        if convertida.fx_rate is not None
                        else None
                    ),
                    fx_stale=convertida.fx_stale,
                    listing_url=convertida.listing_url,
                    collected_at=convertida.collected_at,
                )
            )
            await sessao.commit()
    except Exception as erro:
        logger.error(
            "falha_ao_gravar_cotacao",
            print_id=print_id,
            market_id=convertida.market_id,
            motivo=str(erro),
        )
        return False

    return True
