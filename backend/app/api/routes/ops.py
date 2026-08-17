"""Rotas operacionais: saúde, inventário de fontes e taxas de câmbio.

A rota de fontes lê do **registro**, e não da tabela de provedores. A diferença
importa: só aparece o que tem uma ``Source`` de fato implementada. O provedor
``fx`` serve câmbio e nunca é registrado, então some sozinho — e as lojas
brasileiras que a task 9 não conseguiu implementar também. Ler do banco listaria
oito provedores, quatro dos quais nunca dariam preço nenhum.
"""


import structlog
from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from sqlalchemy import select, text

from app.api.tempo import InstanteUtc
from app.composicao import Componentes, obter_componentes
from app.db.models import FxRate, Provider, agora_utc
from app.services.fx import MOEDA_DESTINO, VALIDADE
from app.sources.base import SourceKind

logger = structlog.get_logger(__name__)

roteador = APIRouter(tags=["ops"])


class FonteResposta(BaseModel):
    code: str
    # O mesmo enumerado do QuoteRow: publicar um como enum e o outro como string
    # livre deixaria metade do contrato verificável e a outra metade não.
    kind: SourceKind
    enabled: bool
    games: list[str]
    markets: list[str]
    min_interval_seconds: float
    last_request_at: InstanteUtc | None


class TaxaResposta(BaseModel):
    base: str
    quote: str
    # String, e não número, para casar com a taxa que a comparação publica. Duas
    # formas para o mesmo conceito obrigariam a interface a manter dois
    # analisadores de taxa — e a errar em um deles.
    rate: str
    fetched_at: InstanteUtc
    stale: bool


class TaxasResposta(BaseModel):
    rates: list[TaxaResposta]


@roteador.get("/health")
async def saude(
    componentes: Componentes = Depends(obter_componentes),
) -> JSONResponse:
    """Reporta a falha do banco como 503, em vez de deixar estourar (R12.4)."""
    try:
        async with componentes.fabrica_de_sessoes() as sessao:
            await sessao.execute(text("SELECT 1"))
    except Exception as erro:
        logger.error("health_banco_inacessivel", motivo=str(erro))
        return JSONResponse(
            status_code=503,
            content={"status": "degraded", "database": "error", "detail": str(erro)},
        )

    return JSONResponse(
        status_code=200, content={"status": "ok", "database": "ok"}
    )


@roteador.get("/sources", response_model=list[FonteResposta])
async def listar_fontes(
    componentes: Componentes = Depends(obter_componentes),
) -> list[FonteResposta]:
    registro = componentes.registro
    codigos = registro.enabled_codes()

    async with componentes.fabrica_de_sessoes() as sessao:
        linhas = await sessao.execute(
            select(Provider).where(Provider.code.in_(codigos))
        )
        ultimo = {p.code: p.last_request_at for p in linhas.scalars().all()}

    respostas: list[FonteResposta] = []
    for codigo in codigos:
        fonte = registro.get(codigo)
        respostas.append(
            FonteResposta(
                code=codigo,
                kind=registro.kind_de(codigo),
                enabled=True,
                games=sorted(j.value for j in fonte.games),
                markets=sorted(fonte.markets),
                min_interval_seconds=fonte.min_interval_seconds,
                last_request_at=ultimo.get(codigo),
            )
        )
    return respostas


@roteador.get("/fx", response_model=TaxasResposta)
async def taxas_de_cambio(
    componentes: Componentes = Depends(obter_componentes),
) -> TaxasResposta:
    """Taxas em cache com a idade explícita — nada é buscado aqui."""
    agora = agora_utc()
    async with componentes.fabrica_de_sessoes() as sessao:
        linhas = await sessao.execute(
            select(FxRate).where(FxRate.quote == MOEDA_DESTINO).order_by(FxRate.base)
        )
        taxas = [
            TaxaResposta(
                base=linha.base,
                quote=linha.quote,
                rate=str(linha.rate),
                fetched_at=linha.fetched_at,
                stale=(agora - linha.fetched_at) >= VALIDADE,
            )
            for linha in linhas.scalars().all()
        ]

    return TaxasResposta(rates=taxas)
