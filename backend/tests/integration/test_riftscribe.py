"""Testes da fonte RiftScribe.

Forma verificada por chamada real: a resposta é um **array puro**,
``collector_number`` vem como **inteiro**, ``variant`` vem vazio na versão base,
e **não existe campo de nome de edição** — só ``set_id``.

É fonte de catálogo apenas. O preço de Riftbound em real vem da Liga Riftbound,
na task 9.
"""

from datetime import datetime, timedelta

import httpx
import pytest
import respx

INICIO = datetime(2026, 8, 17, 3, 0, 0)
CARTAS = "https://riftscribe.gg/api/cards"
ROBOTS_LIBERA_TUDO = "User-agent: *\nAllow: /\n"

CARTA = {
    "id": "ogn-001-298",
    "name": "Blazing Scorcher",
    "set_id": "OGN",
    "collector_number": 1,
    "variant": "",
    "rarity": "common",
    "faction": "fury",
    "domains": ["Fury"],
    "type": "Unit",
    "is_banned": False,
}

CARTA_VARIANTE = {
    **CARTA,
    "id": "ogn-100a-311",
    "collector_number": 100,
    "variant": "a",
}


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
    from app.sources.riftscribe import RiftScribeSource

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
    return RiftScribeSource(cliente, configuracoes.providers["riftscribe"]), cliente


def _consulta():
    from app.sources.base import CatalogQuery, GameCode

    return CatalogQuery(game=GameCode.RFT, term="blazing")


async def test_mapeia_edicao_e_numero_de_coletor(
    sessao, fabrica_de_sessoes
) -> None:
    """O número vem inteiro na API e precisa virar texto para o banco."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=[CARTA]))
        prints = await fonte.search_catalog(_consulta())

    assert len(prints) == 1
    assert prints[0].set_code == "OGN"
    assert prints[0].collector_number == "1"
    assert prints[0].name_en == "Blazing Scorcher"
    assert prints[0].external_id == "ogn-001-298"
    await cliente.aclose()


async def test_resposta_e_array_puro_sem_envelope(
    sessao, fabrica_de_sessoes
) -> None:
    """Diferente das outras duas APIs, não há chave "data" envolvendo a lista."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(
            return_value=httpx.Response(200, json=[CARTA, CARTA_VARIANTE])
        )
        prints = await fonte.search_catalog(_consulta())

    assert len(prints) == 2
    await cliente.aclose()


async def test_idioma_e_ingles_e_nome_pt_fica_nulo(
    sessao, fabrica_de_sessoes
) -> None:
    """A API não expõe idioma — daí a busca de Riftbound ser só em inglês (R9.4)."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=[CARTA]))
        prints = await fonte.search_catalog(_consulta())

    assert prints[0].language == "en"
    assert prints[0].name_pt is None
    await cliente.aclose()


async def test_variante_vazia_vira_acabamento_normal(
    sessao, fabrica_de_sessoes
) -> None:
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(
            return_value=httpx.Response(200, json=[CARTA, CARTA_VARIANTE])
        )
        prints = await fonte.search_catalog(_consulta())

    por_numero = {p.collector_number: p.finish for p in prints}
    assert por_numero["1"] == "normal"
    assert por_numero["100"] == "a"
    await cliente.aclose()


async def test_nome_da_edicao_cai_no_codigo(sessao, fabrica_de_sessoes) -> None:
    """A API não publica nome de edição; usar o código é melhor que vazio."""
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(CARTAS).mock(return_value=httpx.Response(200, json=[CARTA]))
        prints = await fonte.search_catalog(_consulta())

    assert prints[0].set_name == "OGN"
    await cliente.aclose()


async def test_buscar_precos_levanta_capacidade_nao_suportada(
    sessao, fabrica_de_sessoes
) -> None:
    """Ele serve catálogo. Preço de Riftbound em real vem da loja Liga."""
    from app.sources.base import GameCode, PrintRef, UnsupportedCapability

    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    referencia = PrintRef(
        game=GameCode.RFT,
        name_en="Blazing Scorcher",
        set_code="OGN",
        collector_number="1",
        language="en",
        finish="normal",
    )

    with pytest.raises(UnsupportedCapability, match="riftscribe"):
        await fonte.fetch_prices(referencia)

    await cliente.aclose()


async def test_nao_declara_mercado_algum(sessao, fabrica_de_sessoes) -> None:
    fonte, cliente = await _fonte(sessao, fabrica_de_sessoes)

    assert fonte.markets == frozenset()
    await cliente.aclose()
