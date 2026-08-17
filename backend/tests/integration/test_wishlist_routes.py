"""Testes das rotas da lista de desejos."""

import httpx

from app.sources.base import Capability, GameCode


class FonteDePrecoStub:
    def __init__(self, codigo, jogos, mercados):
        self.code = codigo
        self.games = frozenset(jogos)
        self.capabilities = frozenset({Capability.PRICES})
        self.markets = frozenset(mercados)
        self.min_interval_seconds = 0.1

    async def search_catalog(self, query):
        return []

    async def fetch_prices(self, ref):
        return []


async def _cliente(fabrica_de_sessoes) -> httpx.AsyncClient:
    from app.composicao import Componentes
    from app.config import Settings
    from app.main import criar_app

    fontes = [
        FonteDePrecoStub("scryfall", {GameCode.MTG}, {"tcgplayer", "cardmarket"}),
        FonteDePrecoStub("ligamagic", {GameCode.MTG}, {"ligamagic"}),
    ]
    componentes = Componentes.para_testes(Settings(), fabrica_de_sessoes, fontes)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=criar_app(componentes)),
        base_url="http://teste",
    )


async def test_incluir_devolve_201_e_grava_entrada_e_tarefas(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from sqlalchemy import func, select

    from app.db.models import CollectionTask, WishlistItem

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.post("/api/wishlist", json={"print_id": impressao_mtg})

    assert resposta.status_code == 201
    corpo = resposta.json()
    assert corpo["already_tracked"] is False
    assert sorted(corpo["enqueued"]) == ["ligamagic", "scryfall"]
    assert corpo["entry"]["name_pt"] == "Raio"

    assert await semeado.scalar(select(func.count()).select_from(WishlistItem)) == 1
    assert await semeado.scalar(select(func.count()).select_from(CollectionTask)) == 2


async def test_incluir_duas_vezes_devolve_200_ja_acompanhada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        await cliente.post("/api/wishlist", json={"print_id": impressao_mtg})
        segunda = await cliente.post(
            "/api/wishlist", json={"print_id": impressao_mtg}
        )

    assert segunda.status_code == 200
    assert segunda.json()["already_tracked"] is True
    assert segunda.json()["enqueued"] == []


async def test_remover_devolve_204_e_o_historico_sobrevive(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.5: a série de preços não é apagada junto com a entrada."""
    from sqlalchemy import func, select

    from app.db.models import Market, PriceQuote

    mercado = (
        await semeado.execute(select(Market).where(Market.code == "tcgplayer"))
    ).scalar_one()
    semeado.add(
        PriceQuote(
            print_id=impressao_mtg,
            market_id=mercado.id,
            amount_cents=200,
            currency="USD",
            amount_brl_cents=1000,
        )
    )
    await semeado.commit()

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        await cliente.post("/api/wishlist", json={"print_id": impressao_mtg})
        resposta = await cliente.delete(f"/api/wishlist/{impressao_mtg}")

    assert resposta.status_code == 204
    assert await semeado.scalar(select(func.count()).select_from(PriceQuote)) == 1


async def test_remover_o_que_nao_esta_na_lista_devolve_404(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.delete(f"/api/wishlist/{impressao_mtg}")

    assert resposta.status_code == 404
    assert str(impressao_mtg) in resposta.json()["detail"]


async def test_listar_traz_a_carta_com_o_preco_mais_recente(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote

    mercado = (
        await semeado.execute(select(Market).where(Market.code == "tcgplayer"))
    ).scalar_one()
    semeado.add(
        PriceQuote(
            print_id=impressao_mtg,
            market_id=mercado.id,
            amount_cents=200,
            currency="USD",
            amount_brl_cents=1000,
        )
    )
    await semeado.commit()

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        await cliente.post("/api/wishlist", json={"print_id": impressao_mtg})
        corpo = (await cliente.get("/api/wishlist")).json()

    assert len(corpo["items"]) == 1
    item = corpo["items"][0]
    assert item["print_id"] == impressao_mtg
    # Dinheiro como string decimal, igual ao resto da API.
    assert item["amount_brl"] == "10.00"
    assert item["market"] == "tcgplayer"


async def test_lista_vazia_devolve_items_vazio(semeado, fabrica_de_sessoes) -> None:
    """R6.7: a tela precisa poder explicar o vazio, então ele é um estado."""
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/wishlist")

    assert resposta.status_code == 200
    assert resposta.json()["items"] == []


async def test_incluir_impressao_inexistente_devolve_404(
    semeado, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.post("/api/wishlist", json={"print_id": 9999})

    assert resposta.status_code == 404
    assert "9999" in resposta.json()["detail"]
