"""Rota de comparação de preços.

O ponto que decide o desenho desta rota: **fonte falhando não é erro de servidor.**
Mesmo que todas falhem, a resposta é 200 com cada linha marcada e cada motivo
listado. Um 500 apagaria justamente o que o usuário precisa ver — quais lojas
foram consultadas e por que cada uma não deu preço (R2.10).

Só o 404 de impressão inexistente é erro, porque aí não há o que comparar.
"""


from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel

from app.api.tempo import InstanteUtc
from app.composicao import Componentes, obter_componentes
from app.services.comparison import (
    LinhaDeComparacao,
    ResultadoDaComparacao,
    StatusDaLinha,
)
from app.services.erros import ImpressaoDesconhecida
from app.services.fx import MOEDA_DESTINO
from app.services.history import PERIODO_PADRAO, Historico, PeriodoInvalido
from app.sources.base import SourceKind

roteador = APIRouter(tags=["prices"])


class LinhaResposta(BaseModel):
    """O contrato QuoteRow do design.

    Dinheiro trafega como string decimal, nunca como número: JSON não tem
    decimal exato, e um float aqui reintroduziria o erro de arredondamento que o
    resto do sistema evita usando Decimal e centavos inteiros.
    """

    market: str
    provider: str
    # Enumerados no esquema publicado: uma string livre aqui seria sugestão, não
    # contrato, e a interface poderia ignorar um estado sem nada quebrar.
    kind: SourceKind
    status: StatusDaLinha
    amount: str | None
    currency: str | None
    amount_brl: str | None
    fx_rate: str | None
    fx_stale: bool
    collected_at: InstanteUtc | None
    stale: bool
    listing_url: str | None
    failure_reason: str | None


class TaxaAplicada(BaseModel):
    base: str
    quote: str
    rate: str
    fetched_at: InstanteUtc | None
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


class PontoResposta(BaseModel):
    collected_at: InstanteUtc
    amount_brl: str


class SerieResposta(BaseModel):
    market: str
    points: list[PontoResposta]


class EstatisticasResposta(BaseModel):
    # Os nomes vêm do contrato do design; `min` e `max` sombreiam embutidos do
    # Python apenas como nomes de campo, o que é inofensivo aqui.
    min: str
    max: str
    latest: str


class HistoricoResposta(BaseModel):
    days: int
    series: list[SerieResposta]
    stats: EstatisticasResposta | None
    insufficient: bool


def _historico(origem: Historico) -> HistoricoResposta:
    return HistoricoResposta(
        days=origem.days,
        series=[
            SerieResposta(
                market=serie.market,
                points=[
                    PontoResposta(
                        collected_at=ponto.collected_at,
                        amount_brl=str(ponto.amount_brl),
                    )
                    for ponto in serie.points
                ],
            )
            for serie in origem.series
        ],
        stats=(
            EstatisticasResposta(
                min=str(origem.stats.minimum),
                max=str(origem.stats.maximum),
                latest=str(origem.stats.latest),
            )
            if origem.stats is not None
            else None
        ),
        insufficient=origem.insufficient,
    )


@roteador.get("/prints/{print_id}/history", response_model=HistoricoResposta)
async def historico(
    print_id: int,
    days: int = Query(PERIODO_PADRAO, description="Janela em dias: 30, 90 ou 365"),
    componentes: Componentes = Depends(obter_componentes),
) -> HistoricoResposta:
    """Série de preços em real, uma por mercado.

    Histórico curto devolve 200 com ``insufficient``, e não uma lista vazia: a
    tela precisa saber a diferença entre "ainda não medimos o bastante" e "não
    há nada aqui" (R8.3).
    """
    try:
        resultado = await componentes.historico.serie(print_id, days)
    except PeriodoInvalido as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro
    except ImpressaoDesconhecida as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro

    return _historico(resultado)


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
