"""Testes da fonte Scryfall.

As fixtures espelham a forma real da API, verificada por chamada ao vivo: preços
como **string** com ``null`` para ausente, ``finishes`` como lista, ``set`` em
minúsculas e ``printed_name`` presente só em impressão não inglesa.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal

import httpx
import pytest
import respx

INICIO = datetime(2026, 8, 17, 3, 0, 0)
BUSCA = "https://api.scryfall.com/cards/search"
CARTA = "https://api.scryfall.com/cards/m10/146"
ROBOTS_LIBERA_TUDO = "User-agent: *\nAllow: /\n"

PRECOS = {
    "usd": "1.80",
    "usd_foil": "12.69",
    "usd_etched": None,
    "eur": "1.44",
    "eur_foil": "5.66",
    "tix": "0.47",
}

CARTA_EN = {
    "id": "435589bb-27c6-4a6d-9d63-394d5092b9d8",
    "oracle_id": "4457ed35-7c10-48c8-9776-456485fdf070",
    "name": "Lightning Bolt",
    "lang": "en",
    "set": "m10",
    "set_name": "Magic 2010",
    "collector_number": "146",
    "released_at": "2009-07-17",
    "finishes": ["nonfoil", "foil"],
    "prices": PRECOS,
}

CARTA_PT = {
    **CARTA_EN,
    "id": "aaaaaaaa-27c6-4a6d-9d63-394d5092b9d8",
    "lang": "pt",
    "printed_name": "Raio",
}

RESPOSTA_BUSCA = {"object": "list", "total_cards": 2, "data": [CARTA_EN, CARTA_PT]}


class RelogioFalso:
    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio

    def agora(self) -> datetime:
        return self.momento

    async def dormir(self, segundos: float) -> None:
        self.momento += timedelta(seconds=segundos)


async def _fonte(sessao, fabrica_de_sessoes):
    from app.config import Settings
    from app.db.seed import semear
    from app.http.client import ClienteHttp
    from app.http.rate_limiter import LimitadorDeRitmo
    from app.http.robots import PortaoRobots
    from app.sources.scryfall import ScryfallSource

    async def robots(url: str) -> str:
        return ROBOTS_LIBERA_TUDO

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    relogio = RelogioFalso(INICIO)
    cliente = ClienteHttp(
        configuracoes,
        LimitadorDeRitmo(
            fabrica_de_sessoes,
            configuracoes,
            agora=relogio.agora,
            dormir=relogio.dormir,
        ),
        PortaoRobots(configuracoes, buscar=robots, agora=relogio.agora),
        fabrica_de_sessoes,
        agora=relogio.agora,
        dormir=relogio.dormir,
    )
    return ScryfallSource(cliente, configuracoes.providers["scryfall"]), cliente


def _consulta():
    from app.sources.base import CatalogQuery, GameCode

    return CatalogQuery(game=GameCode.MTG, term="lightning bolt")


def _referencia(finish: str):
    from app.sources.base import GameCode, PrintRef

    return PrintRef(
        game=GameCode.MTG,
        name_en="Lightning Bolt",
        name_pt="Raio",
        set_code="M10",
        collector_number="146",
        language="en",
        finish=finish,
    )


async def test_catalogo_mapeia_edicao_numero_e_data(
    sessao, fabrica_de_sessoes
) -> None:
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(BUSCA).mock(return_value=httpx.Response(200, json=RESPOSTA_BUSCA))
        prints = await fonte.search_catalog(_consulta())

    assert prints
    primeiro = prints[0]
    # O Scryfall devolve "m10"; guardamos maiúsculo para casar com a loja.
    assert primeiro.set_code == "M10"
    assert primeiro.set_name == "Magic 2010"
    assert primeiro.collector_number == "146"
    assert primeiro.released_at == date(2009, 7, 17)
    await cliente.aclose()


async def test_impressao_em_portugues_preenche_o_nome_pt(
    sessao, fabrica_de_sessoes
) -> None:
    """É o que permite buscar por "Raio" e chegar em Lightning Bolt."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(BUSCA).mock(return_value=httpx.Response(200, json=RESPOSTA_BUSCA))
        prints = await fonte.search_catalog(_consulta())

    assert all(p.name_en == "Lightning Bolt" for p in prints)
    assert all(p.name_pt == "Raio" for p in prints)
    await cliente.aclose()


async def test_um_card_com_dois_acabamentos_vira_dois_prints(
    sessao, fabrica_de_sessoes
) -> None:
    """Foil e não-foil são impressões distintas, com preços distintos."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(BUSCA).mock(return_value=httpx.Response(200, json=RESPOSTA_BUSCA))
        prints = await fonte.search_catalog(_consulta())

    assert {p.finish for p in prints} == {"normal", "foil"}
    # external_id precisa diferenciar, ou a restrição única do banco rejeitaria.
    assert len({p.external_id for p in prints}) == 2
    await cliente.aclose()


async def test_uma_chamada_de_precos_rende_dois_mercados(
    sessao, fabrica_de_sessoes
) -> None:
    """USD vira TCGplayer e EUR vira Cardmarket, da mesma resposta."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTA).mock(return_value=httpx.Response(200, json=CARTA_EN))
        cotacoes = await fonte.fetch_prices(_referencia("normal"))

    por_mercado = {c.market_code: c for c in cotacoes}
    assert set(por_mercado) == {"tcgplayer", "cardmarket"}
    assert por_mercado["tcgplayer"].amount == Decimal("1.80")
    assert por_mercado["tcgplayer"].currency == "USD"
    assert por_mercado["cardmarket"].amount == Decimal("1.44")
    assert por_mercado["cardmarket"].currency == "EUR"
    await cliente.aclose()


async def test_acabamento_foil_usa_os_precos_foil(
    sessao, fabrica_de_sessoes
) -> None:
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTA).mock(return_value=httpx.Response(200, json=CARTA_EN))
        cotacoes = await fonte.fetch_prices(_referencia("foil"))

    por_mercado = {c.market_code: c.amount for c in cotacoes}
    assert por_mercado["tcgplayer"] == Decimal("12.69")
    assert por_mercado["cardmarket"] == Decimal("5.66")
    await cliente.aclose()


async def test_preco_nulo_nao_vira_cotacao(sessao, fabrica_de_sessoes) -> None:
    """usd_etched é null: ausência de preço não pode virar zero."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTA).mock(return_value=httpx.Response(200, json=CARTA_EN))
        cotacoes = await fonte.fetch_prices(_referencia("etched"))

    assert cotacoes == []
    await cliente.aclose()


async def test_payload_malformado_levanta_nomeando_a_fonte(
    sessao, fabrica_de_sessoes
) -> None:
    from app.sources.comum import RespostaInesperada

    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(BUSCA).mock(
            return_value=httpx.Response(200, json={"object": "list"})
        )
        with pytest.raises(RespostaInesperada, match="scryfall"):
            await fonte.search_catalog(_consulta())

    await cliente.aclose()
