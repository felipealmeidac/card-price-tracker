"""Rotas da lista de desejos.

Duas respostas de sucesso na inclusão, e a diferença entre elas é informação:
**201** significa "passou a ser acompanhada agora, e estas fontes foram
consultadas"; **200** significa "já era acompanhada, nada mudou e nenhuma
requisição foi gasta". Devolver 201 nos dois casos esconderia que a segunda
chamada não fez nada.
"""


from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from app.api.tempo import InstanteUtc
from app.composicao import Componentes, obter_componentes
from app.services.erros import ImpressaoDesconhecida
from app.services.wishlist import ItemDaLista, NaoEstaNaLista

roteador = APIRouter(tags=["wishlist"])


class ItemResposta(BaseModel):
    print_id: int
    game: str
    name_en: str
    name_pt: str | None
    set_code: str
    set_name: str
    collector_number: str | None
    language: str
    finish: str
    added_at: InstanteUtc
    # Decimal como string, igual ao resto da API: JSON não tem decimal exato.
    amount_brl: str | None
    market: str | None
    collected_at: InstanteUtc | None
    collection_pending: bool


class ListaResposta(BaseModel):
    items: list[ItemResposta]


class InclusaoPedido(BaseModel):
    print_id: int


class InclusaoResposta(BaseModel):
    already_tracked: bool
    entry: ItemResposta | None
    enqueued: list[str]


def _item(origem: ItemDaLista) -> ItemResposta:
    return ItemResposta(
        print_id=origem.print_id,
        game=origem.game,
        name_en=origem.name_en,
        name_pt=origem.name_pt,
        set_code=origem.set_code,
        set_name=origem.set_name,
        collector_number=origem.collector_number,
        language=origem.language,
        finish=origem.finish,
        added_at=origem.added_at,
        amount_brl=(
            str(origem.amount_brl) if origem.amount_brl is not None else None
        ),
        market=origem.market,
        collected_at=origem.collected_at,
        collection_pending=origem.collection_pending,
    )


@roteador.get("/wishlist", response_model=ListaResposta)
async def listar(
    componentes: Componentes = Depends(obter_componentes),
) -> ListaResposta:
    itens = await componentes.lista.listar()
    return ListaResposta(items=[_item(item) for item in itens])


@roteador.post("/wishlist", response_model=InclusaoResposta, status_code=201)
async def adicionar(
    pedido: InclusaoPedido,
    resposta: Response,
    componentes: Componentes = Depends(obter_componentes),
) -> InclusaoResposta:
    try:
        resultado = await componentes.lista.adicionar(pedido.print_id)
    except ImpressaoDesconhecida as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro

    if resultado.already_tracked:
        resposta.status_code = 200
        return InclusaoResposta(already_tracked=True, entry=None, enqueued=[])

    itens = await componentes.lista.listar()
    entrada = next(
        (item for item in itens if item.print_id == resultado.print_id), None
    )
    return InclusaoResposta(
        already_tracked=False,
        entry=_item(entrada) if entrada is not None else None,
        enqueued=list(resultado.enqueued),
    )


@roteador.delete("/wishlist/{print_id}", status_code=204)
async def remover(
    print_id: int,
    componentes: Componentes = Depends(obter_componentes),
) -> Response:
    try:
        await componentes.lista.remover(print_id)
    except NaoEstaNaLista as erro:
        raise HTTPException(status_code=404, detail=str(erro)) from erro
    return Response(status_code=204)
