"""Testes da fonte pokemontcg.io.

Formas verificadas por chamada real. Dois fatos moldam esta fonte:

- O catálogo **não** informa acabamento. As variantes só existem como chaves do
  bloco de preço do TCGplayer, e a diferença entre elas é grande — no Blaine's
  Charizard, 699,99 contra 597,59 dólares.
- O bloco do Cardmarket usa ``0.0`` para "sem dado". Deixar passar colocaria um
  preço de graça na comparação.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import httpx
import respx

INICIO = datetime(2026, 8, 17, 3, 0, 0)
CARTAS = "https://api.pokemontcg.io/v2/cards"
ROBOTS_LIBERA_TUDO = "User-agent: *\nAllow: /\n"

CARTA = {
    "id": "gym2-2",
    "name": "Blaine's Charizard",
    "number": "2",
    "rarity": "Rare Holo",
    "set": {"id": "gym2", "name": "Gym Challenge"},
    "tcgplayer": {
        "url": "https://prices.pokemontcg.io/tcgplayer/gym2-2",
        "prices": {
            "1stEditionHolofoil": {"low": 2000.0, "market": 699.99},
            "unlimitedHolofoil": {"low": 459.72, "market": 597.59},
        },
    },
    "cardmarket": {
        "url": "https://prices.pokemontcg.io/cardmarket/gym2-2",
        "prices": {
            "averageSellPrice": 643.27,
            "trendPrice": 630.65,
            "lowPrice": 70.0,
            "reverseHoloTrend": 159.26,
            "germanProLow": 0.0,
        },
    },
}

CARTA_SEM_PRECO = {
    "id": "svp-1",
    "name": "Pikachu",
    "number": "1",
    "rarity": "Promo",
    "set": {"id": "svp", "name": "Scarlet & Violet Promos"},
    "tcgplayer": {"url": "https://exemplo.test", "prices": {}},
}


def _resposta(*cartas: dict) -> dict:
    return {"data": list(cartas), "page": 1, "count": len(cartas)}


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
    from app.sources.pokemontcg import PokemonTcgSource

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
    return PokemonTcgSource(cliente, configuracoes.providers["pokemontcg"]), cliente


def _consulta():
    from app.sources.base import CatalogQuery, GameCode

    return CatalogQuery(game=GameCode.PKM, term="charizard")


def _referencia(finish: str):
    from app.sources.base import GameCode, PrintRef

    return PrintRef(
        game=GameCode.PKM,
        name_en="Blaine's Charizard",
        set_code="GYM2",
        collector_number="2",
        language="en",
        finish=finish,
    )


async def test_cada_variante_de_preco_vira_um_print(
    sessao, fabrica_de_sessoes
) -> None:
    """1ª edição e ilimitada são cartas diferentes para quem coleciona."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=_resposta(CARTA)))
        prints = await fonte.search_catalog(_consulta())

    assert {p.finish for p in prints} == {"1stEditionHolofoil", "unlimitedHolofoil"}
    assert len({p.external_id for p in prints}) == 2
    assert all(p.set_code == "GYM2" for p in prints)
    assert all(p.set_name == "Gym Challenge" for p in prints)
    assert all(p.collector_number == "2" for p in prints)
    await cliente.aclose()


async def test_carta_sem_preco_ainda_entra_no_catalogo(
    sessao, fabrica_de_sessoes
) -> None:
    """O catálogo não pode depender de haver preço, ou a carta sumiria da busca."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(
            return_value=httpx.Response(200, json=_resposta(CARTA_SEM_PRECO))
        )
        prints = await fonte.search_catalog(_consulta())

    assert len(prints) == 1
    assert prints[0].finish == "normal"
    await cliente.aclose()


async def test_precos_vem_da_variante_pedida(sessao, fabrica_de_sessoes) -> None:
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=_resposta(CARTA)))
        cotacoes = await fonte.fetch_prices(_referencia("1stEditionHolofoil"))

    por_mercado = {c.market_code: c for c in cotacoes}
    assert por_mercado["tcgplayer"].amount == Decimal("699.99")
    assert por_mercado["tcgplayer"].currency == "USD"
    await cliente.aclose()


async def test_variantes_diferentes_dao_precos_diferentes(
    sessao, fabrica_de_sessoes
) -> None:
    """Se as duas dessem o mesmo número, a separação por variante seria inútil."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=_resposta(CARTA)))
        primeira = await fonte.fetch_prices(_referencia("1stEditionHolofoil"))
        segunda = await fonte.fetch_prices(_referencia("unlimitedHolofoil"))

    valor = {c.market_code: c.amount for c in primeira}["tcgplayer"]
    outro = {c.market_code: c.amount for c in segunda}["tcgplayer"]
    assert valor == Decimal("699.99")
    assert outro == Decimal("597.59")
    await cliente.aclose()


async def test_cardmarket_usa_trend_price_em_euro(
    sessao, fabrica_de_sessoes
) -> None:
    """Nenhum bloco informa moeda: Cardmarket é euro por convenção."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=_resposta(CARTA)))
        cotacoes = await fonte.fetch_prices(_referencia("unlimitedHolofoil"))

    cardmarket = {c.market_code: c for c in cotacoes}["cardmarket"]
    assert cardmarket.amount == Decimal("630.65")
    assert cardmarket.currency == "EUR"
    await cliente.aclose()


async def test_variante_reverse_usa_a_tendencia_reverse(
    sessao, fabrica_de_sessoes
) -> None:
    """O Cardmarket publica uma tendência própria para reverse holo."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=_resposta(CARTA)))
        cotacoes = await fonte.fetch_prices(_referencia("reverseHolofoil"))

    cardmarket = {c.market_code: c for c in cotacoes}["cardmarket"]
    assert cardmarket.amount == Decimal("159.26")
    await cliente.aclose()


async def test_bloco_de_preco_ausente_nao_gera_cotacao(
    sessao, fabrica_de_sessoes
) -> None:
    """A carta sem cardmarket não pode virar cotação nenhuma desse mercado."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(
            return_value=httpx.Response(200, json=_resposta(CARTA_SEM_PRECO))
        )
        cotacoes = await fonte.fetch_prices(
            _referencia("normal"),
        )

    assert [c.market_code for c in cotacoes] == []
    await cliente.aclose()
