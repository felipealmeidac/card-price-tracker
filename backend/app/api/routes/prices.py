"""Rota de comparação de preços.

O ponto que decide o desenho desta rota: **fonte falhando não é erro de servidor.**
Mesmo que todas falhem, a resposta é 200 com cada linha marcada e cada motivo
listado. Um 500 apagaria justamente o que o usuário precisa ver — quais lojas
foram consultadas e por que cada uma não deu preço (R2.10).

Só o 404 de impressão inexistente é erro, porque aí não há o que comparar.
"""

from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from app.composicao import Componentes, obter_componentes
from app.services.comparison import (
    ImpressaoDesconhecida,
    LinhaDeComparacao,
    ResultadoDaComparacao,
)
from app.services.fx import MOEDA_DESTINO

roteador = APIRouter(tags=["prices"])


class LinhaResposta(BaseModel):
    """O contrato QuoteRow do design.

    Dinheiro trafega como string decimal, nunca como número: JSON não tem
    decimal exato, e um float aqui reintroduziria o erro de arredondamento que o
    resto do sistema evita usando Decimal e centavos inteiros.
    """

    market: str
    provider: str
    kind: str
    status: str
    amount: str | None
    currency: str | None
    amount_brl: str | None
    fx_rate: str | None
    fx_stale: bool
    collected_at: datetime | None
    stale: bool
    listing_url: str | None
    failure_reason: str | None


class TaxaAplicada(BaseModel):
    base: str
    quote: str
    rate: str
    fetched_at: datetime | None
    stale: bool


class CambioResposta(BaseModel):
    rates: list[TaxaAplicada]


class FalhaResposta(BaseModel):
    provider: str
    markets: list[str]
    reason: str


class ComparacaoResposta(BaseModel):
    rows: list[LinhaResposta]
    fx: CambioResposta
    failures: list[FalhaResposta]


def _linha(origem: LinhaDeComparacao) -> LinhaResposta:
    return LinhaResposta(
        market=origem.market,
        provider=origem.provider,
        kind=origem.kind,
        status=origem.status,
        amount=str(origem.amount) if origem.amount is not None else None,
        currency=origem.currency,
        amount_brl=str(origem.amount_brl) if origem.amount_brl is not None else None,
        fx_rate=str(origem.fx_rate) if origem.fx_rate is not None else None,
        fx_stale=origem.fx_stale,
        collected_at=origem.collected_at,
        stale=origem.stale,
        listing_url=origem.listing_url,
        failure_reason=origem.failure_reason,
    )


def _cambio(resultado: ResultadoDaComparacao) -> CambioResposta:
    """As taxas **realmente aplicadas**, deduzidas das linhas.

    Listar a tabela de câmbio inteira daria a entender que todas participaram
    desta comparação. Preço já em real não entra: não houve conversão.
    """
    taxas: dict[str, TaxaAplicada] = {}
    for linha in resultado.rows:
        if linha.fx_rate is None or linha.currency in (None, MOEDA_DESTINO):
            continue
        moeda = str(linha.currency)
        if moeda in taxas:
            continue
        taxas[moeda] = TaxaAplicada(
            base=moeda,
            quote=MOEDA_DESTINO,
            rate=str(linha.fx_rate),
            fetched_at=linha.fx_fetched_at,
            stale=linha.fx_stale,
        )
    return CambioResposta(rates=[taxas[moeda] for moeda in sorted(taxas)])


@roteador.get("/prints/{print_id}/quotes", response_model=ComparacaoResposta)
async def comparar(
    print_id: int,
    componentes: Componentes = Depends(obter_componentes),
) -> ComparacaoResposta:
    try:
        resultado = await componentes.comparacao.comparar(print_id)
    except ImpressaoDesconhecida as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro

    return ComparacaoResposta(
        rows=[_linha(linha) for linha in resultado.rows],
        fx=_cambio(resultado),
        failures=[
            FalhaResposta(
                provider=falha.provider,
                markets=list(falha.markets),
                reason=falha.reason,
            )
            for falha in resultado.failures
        ],
    )
