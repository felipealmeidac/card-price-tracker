"""Testes das rotas de busca e de impressão.

Exercitam a aplicação real por ASGI — sem servidor, mas com o roteamento, a
validação e a serialização de verdade.
"""

import httpx

from app.sources.base import Capability, CatalogQuery, GameCode, PrintRecord, PrintRef

CAMPOS_DA_R1_6 = {
    "game",
    "name_en",
    "set_name",
    "set_code",
    "collector_number",
    "language",
    "finish",
}


class FonteStub:
    code = "scryfall"
    games = frozenset({GameCode.MTG})
    capabilities = frozenset({Capability.CATALOG})
    markets: frozenset[str] = frozenset()
    min_interval_seconds = 0.1

    def __init__(self, prints):
        self._prints = prints

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        return list(self._prints)

    async def fetch_prices(self, ref: PrintRef) -> list:
        return []


def _print(nome: str, numero: str, nome_pt: str | None = None) -> PrintRecord:
    return PrintRecord(
        game=GameCode.MTG,
        name_en=nome,
        name_pt=nome_pt,
        set_code="M10",
        set_name="Magic 2010",
        collector_number=numero,
        language="en",
        finish="normal",
        external_id=f"m10-{numero}-normal",
    )


async def _cliente(sessao, fabrica_de_sessoes, prints):
    from app.config import Settings
    from app.db.seed import semear
    from app.main import Componentes, criar_app

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    componentes = Componentes.para_testes(
        configuracoes, fabrica_de_sessoes, fontes=[FonteStub(prints)]
    )
    app = criar_app(componentes)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://teste"
    )


async def test_busca_devolve_200_com_todos_os_campos(
    sessao, fabrica_de_sessoes
) -> None:
    """R1.6: cada resultado precisa carregar o conjunto completo."""
    cliente = await _cliente(
        sessao, fabrica_de_sessoes, [_print("Lightning Bolt", "146", "Raio")]
    )
    async with cliente:
        resposta = await cliente.get(
            "/api/search", params={"q": "lightning bolt", "game": "MTG"}
        )

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["total"] == 1
    item = corpo["items"][0]
    assert set(item) >= CAMPOS_DA_R1_6
    assert item["name_en"] == "Lightning Bolt"
    assert item["name_pt"] == "Raio"
    assert item["set_code"] == "M10"
    assert "id" in item


async def test_termo_de_dois_caracteres_devolve_422(
    sessao, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes, [])
    async with cliente:
        resposta = await cliente.get("/api/search", params={"q": "ra", "game": "MTG"})

    assert resposta.status_code == 422
    # A mensagem precisa nomear o campo, ou o usuário não sabe o que corrigir.
    assert "term" in resposta.text


async def test_flag_de_truncamento_aparece_no_corpo(
    sessao, fabrica_de_sessoes
) -> None:
    muitos = [_print(f"Carta {n:03d}", str(n)) for n in range(51)]
    cliente = await _cliente(sessao, fabrica_de_sessoes, muitos)
    async with cliente:
        resposta = await cliente.get(
            "/api/search", params={"q": "carta", "game": "MTG"}
        )

    corpo = resposta.json()
    assert corpo["truncated"] is True
    assert len(corpo["items"]) == 50
    assert corpo["total"] == 51


async def test_impressao_desconhecida_devolve_404_nomeando_o_id(
    sessao, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes, [])
    async with cliente:
        resposta = await cliente.get("/api/prints/9999")

    assert resposta.status_code == 404
    assert "9999" in resposta.text


async def test_impressao_existente_devolve_os_mesmos_campos(
    sessao, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(
        sessao, fabrica_de_sessoes, [_print("Lightning Bolt", "146")]
    )
    async with cliente:
        busca = await cliente.get(
            "/api/search", params={"q": "lightning bolt", "game": "MTG"}
        )
        identificador = busca.json()["items"][0]["id"]
        resposta = await cliente.get(f"/api/prints/{identificador}")

    assert resposta.status_code == 200
    assert set(resposta.json()) >= CAMPOS_DA_R1_6


async def test_rota_de_jogos_lista_os_tres(sessao, fabrica_de_sessoes) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes, [])
    async with cliente:
        resposta = await cliente.get("/api/games")

    assert resposta.status_code == 200
    assert {j["code"] for j in resposta.json()} == {"MTG", "PKM", "RFT"}


async def test_jogo_invalido_devolve_422(sessao, fabrica_de_sessoes) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes, [])
    async with cliente:
        resposta = await cliente.get(
            "/api/search", params={"q": "lightning", "game": "XYZ"}
        )

    assert resposta.status_code == 422
