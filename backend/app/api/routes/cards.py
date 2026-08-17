"""Rotas de busca e de detalhe de impressão."""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import select

from app.composicao import Componentes, obter_componentes
from app.db.models import Card, Game, Print
from app.services.search import PrintEncontrado, TermoMuitoCurto
from app.sources.base import GameCode

roteador = APIRouter(tags=["cards"])


class JogoResposta(BaseModel):
    code: str
    name: str


class ImpressaoResposta(BaseModel):
    """Os campos que a R1.6 exige em todo resultado."""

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


class BuscaResposta(BaseModel):
    items: list[ImpressaoResposta]
    total: int
    truncated: bool


def _resposta(encontrado: PrintEncontrado) -> ImpressaoResposta:
    return ImpressaoResposta(
        id=encontrado.id,
        game=encontrado.game,
        name_en=encontrado.name_en,
        name_pt=encontrado.name_pt,
        set_code=encontrado.set_code,
        set_name=encontrado.set_name,
        collector_number=encontrado.collector_number,
        language=encontrado.language,
        finish=encontrado.finish,
        released_at=encontrado.released_at,
    )


@roteador.get("/games", response_model=list[JogoResposta])
async def listar_jogos(
    componentes: Componentes = Depends(obter_componentes),
) -> list[JogoResposta]:
    async with componentes.fabrica_de_sessoes() as sessao:
        linhas = await sessao.execute(select(Game).order_by(Game.code))
        return [
            JogoResposta(code=jogo.code, name=jogo.name)
            for jogo in linhas.scalars().all()
        ]


@roteador.get("/search", response_model=BuscaResposta)
async def buscar(
    q: str = Query(..., description="Nome da carta, em português ou inglês"),
    game: GameCode = Query(..., description="Código do jogo: MTG, PKM ou RFT"),
    componentes: Componentes = Depends(obter_componentes),
) -> BuscaResposta:
    """Busca cartas por nome.

    Um termo curto demais vira 422 com o nome do campo, e não 500: o usuário
    precisa saber o que corrigir.
    """
    try:
        resultado = await componentes.busca.buscar(game, q)
    except TermoMuitoCurto as erro:
        raise HTTPException(status_code=422, detail=str(erro)) from erro

    return BuscaResposta(
        items=[_resposta(item) for item in resultado.items],
        total=resultado.total,
        truncated=resultado.truncated,
    )


@roteador.get("/prints/{print_id}", response_model=ImpressaoResposta)
async def obter_impressao(
    print_id: int,
    componentes: Componentes = Depends(obter_componentes),
) -> ImpressaoResposta:
    consulta = (
        select(Print, Card, Game)
        .join(Card, Card.id == Print.card_id)
        .join(Game, Game.id == Card.game_id)
        .where(Print.id == print_id)
    )
    async with componentes.fabrica_de_sessoes() as sessao:
        linha = (await sessao.execute(consulta)).first()

    if linha is None:
        raise HTTPException(
            status_code=404, detail=f"impressão {print_id} não encontrada"
        )

    impressao, carta, jogo = linha
    return ImpressaoResposta(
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
