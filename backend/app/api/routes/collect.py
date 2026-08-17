"""Rotas de coleta: disparo manual e histórico de execuções.

O disparo devolve **202**, e não 200: a coleta foi aceita e enfileirada, não
concluída. Quantos pontos ela gravou aparece depois, em ``/collect/runs`` — que
é onde a R7.4 se completa.

Uma varredura recusada por sobreposição devolve **409**. Responder 202 a algo que
não começou seria mentir sobre o resultado justamente para quem pediu.
"""


from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.api.tempo import InstanteUtc
from app.collector.scheduler import GATILHO_MANUAL, ForaDaLista
from app.composicao import Componentes, obter_componentes
from app.db.models import CollectionRun

roteador = APIRouter(tags=["collect"])

LIMITE_PADRAO = 20


class ColetaPedido(BaseModel):
    print_id: int | None = None


class ColetaResposta(BaseModel):
    run_id: int
    enqueued: int


class ExecucaoResposta(BaseModel):
    id: int
    trigger: str
    status: str
    points_recorded: int
    started_at: InstanteUtc
    finished_at: InstanteUtc | None


class ExecucoesResposta(BaseModel):
    runs: list[ExecucaoResposta]


@roteador.post("/collect", response_model=ColetaResposta, status_code=202)
async def coletar(
    pedido: ColetaPedido,
    componentes: Componentes = Depends(obter_componentes),
) -> ColetaResposta:
    try:
        resumo = await componentes.agendador.varrer(
            trigger=GATILHO_MANUAL, print_id=pedido.print_id
        )
    except ForaDaLista as erro:
        # R7.6: só se coleta o que está sendo acompanhado.
        raise HTTPException(status_code=400, detail=str(erro)) from erro

    if resumo.skipped:
        raise HTTPException(
            status_code=409,
            detail=(
                f"há uma execução de coleta em andamento (id {resumo.blocked_by}); "
                "esta foi registrada como ignorada"
            ),
        )

    return ColetaResposta(run_id=resumo.run_id, enqueued=resumo.enfileiradas)


@roteador.get("/collect/runs", response_model=ExecucoesResposta)
async def execucoes(
    limit: int = Query(LIMITE_PADRAO, ge=1, le=200),
    componentes: Componentes = Depends(obter_componentes),
) -> ExecucoesResposta:
    consulta = (
        select(CollectionRun).order_by(CollectionRun.id.desc()).limit(limit)
    )
    async with componentes.fabrica_de_sessoes() as sessao:
        linhas = (await sessao.execute(consulta)).scalars().all()

    return ExecucoesResposta(
        runs=[
            ExecucaoResposta(
                id=linha.id,
                trigger=linha.trigger,
                status=linha.status,
                points_recorded=linha.points_recorded,
                started_at=linha.started_at,
                finished_at=linha.finished_at,
            )
            for linha in linhas
        ]
    )
