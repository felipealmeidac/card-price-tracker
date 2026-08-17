"""Testes da rota de histórico."""

from datetime import timedelta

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


async def _cotacao(
    sessao, print_id: int, mercado: str, centavos_brl: int, dias_atras: float
) -> None:
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote, agora_utc

    linha = (
        await sessao.execute(select(Market).where(Market.code == mercado))
    ).scalar_one()
    sessao.add(
        PriceQuote(
            print_id=print_id,
            market_id=linha.id,
            amount_cents=200,
            currency="USD",
            amount_brl_cents=centavos_brl,
            collected_at=agora_utc() - timedelta(days=dias_atras),
        )
    )
    await sessao.commit()


async def _cliente(fabrica_de_sessoes) -> httpx.AsyncClient:
    from app.composicao import Componentes
    from app.config import Settings
    from app.main import criar_app

    fontes = [
        FonteDePrecoStub("scryfall", {GameCode.MTG}, {"tcgplayer", "cardmarket"})
    ]
    componentes = Componentes.para_testes(Settings(), fabrica_de_sessoes, fontes)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=criar_app(componentes)),
        base_url="http://teste",
    )


async def test_periodo_padrao_e_noventa_dias(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.2: sem parâmetro, a janela é de 90 dias."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=200)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1100, dias_atras=10)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1200, dias_atras=5)

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{impressao_mtg}/history")).json()

    assert corpo["days"] == 90
    assert len(corpo["series"][0]["points"]) == 2


async def test_periodo_de_365_dias_e_aceito(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=200)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1200, dias_atras=5)

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(
            f"/api/prints/{impressao_mtg}/history?days=365"
        )

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["days"] == 365
    assert len(corpo["series"][0]["points"]) == 2


async def test_periodo_nao_oferecido_devolve_422_nomeando_os_validos(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(
            f"/api/prints/{impressao_mtg}/history?days=45"
        )

    assert resposta.status_code == 422
    detalhe = resposta.json()["detail"]
    for permitido in ("30", "90", "365"):
        assert permitido in detalhe


async def test_impressao_desconhecida_devolve_404(
    semeado, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/prints/9999/history")

    assert resposta.status_code == 404
    assert "9999" in resposta.json()["detail"]


async def test_historico_curto_devolve_a_marca_em_vez_de_grafico_vazio(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.3: a tela precisa poder dizer "ainda não há histórico suficiente"."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=2)

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get(f"/api/prints/{impressao_mtg}/history")

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["insufficient"] is True
    assert corpo["series"] == []
    assert corpo["stats"] is None


async def test_a_resposta_traz_series_e_estatisticas_como_string(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Dinheiro como string decimal, igual ao resto da API."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=10)
    await _cotacao(semeado, impressao_mtg, "cardmarket", 2500, dias_atras=5)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1400, dias_atras=1)

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{impressao_mtg}/history")).json()

    assert corpo["insufficient"] is False
    assert [s["market"] for s in corpo["series"]] == ["cardmarket", "tcgplayer"]
    assert corpo["stats"] == {"min": "10.00", "max": "25.00", "latest": "14.00"}

    ponto = corpo["series"][0]["points"][0]
    assert ponto["amount_brl"] == "25.00"
    assert "collected_at" in ponto
