"""Testes da rota de comparação.

O que se verifica aqui é o envelope e os códigos de status HTTP — a lógica das
linhas tem os seus próprios testes em ``test_comparison_service.py``.

A regra mais importante está no teste de todas as fontes falhando: a resposta é
**200**, não 500. Conhecimento parcial ainda é resposta; devolver erro apagaria
as linhas que o usuário poderia ler e o motivo de cada ausência (R2.10).
"""

from decimal import Decimal

import httpx

from app.sources.base import Capability, GameCode, PrintRef, QuoteRecord


class FonteDePrecoStub:
    def __init__(self, codigo, mercados, cotacoes=(), falha=None):
        self.code = codigo
        self.games = frozenset({GameCode.MTG})
        self.capabilities = frozenset({Capability.PRICES})
        self.markets = frozenset(mercados)
        self.min_interval_seconds = 0.1
        self._cotacoes = cotacoes
        self._falha = falha

    async def search_catalog(self, query):
        return []

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        if self._falha is not None:
            raise self._falha
        return list(self._cotacoes)


def _cotacao(mercado: str, valor: str, moeda: str = "USD") -> QuoteRecord:
    return QuoteRecord(
        market_code=mercado,
        amount=Decimal(valor),
        currency=moeda,
        listing_url=f"https://exemplo/{mercado}",
    )


async def _preparar(sessao) -> int:
    """Semeia a base, cria uma impressão de Magic e uma taxa fresca."""
    from sqlalchemy import select

    from app.config import Settings
    from app.db.models import Card, FxRate, Game, Print
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    jogo = (await sessao.execute(select(Game).where(Game.code == "MTG"))).scalar_one()
    carta = Card(
        game_id=jogo.id,
        name_en="Lightning Bolt",
        name_pt="Raio",
        normalized_en="lightning bolt",
        normalized_pt="raio",
    )
    sessao.add(carta)
    await sessao.flush()

    impressao = Print(
        card_id=carta.id,
        set_code="M10",
        set_name="Magic 2010",
        collector_number="146",
        language="en",
        finish="normal",
        catalog_source="scryfall",
        external_id="m10-146-normal",
    )
    sessao.add(impressao)
    sessao.add(FxRate(base="USD", quote="BRL", rate=5.0))
    await sessao.flush()
    await sessao.commit()
    return impressao.id


async def _cliente(sessao, fabrica_de_sessoes, fontes) -> httpx.AsyncClient:
    from app.composicao import Componentes
    from app.config import Settings
    from app.main import criar_app

    componentes = Componentes.para_testes(Settings(), fabrica_de_sessoes, fontes)
    app = criar_app(componentes)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://teste"
    )


CAMPOS_DA_LINHA = {
    "market",
    "provider",
    "kind",
    "status",
    "amount",
    "currency",
    "amount_brl",
    "fx_rate",
    "fx_stale",
    "collected_at",
    "stale",
    "listing_url",
    "failure_reason",
}


async def test_devolve_linhas_com_status_variados(sessao, fabrica_de_sessoes) -> None:
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall", {"tcgplayer", "cardmarket"}, [_cotacao("tcgplayer", "2.00")]
            ),
            FonteDePrecoStub("ligamagic", {"ligamagic"}),
        ],
    )
    async with cliente:
        resposta = await cliente.get(f"/api/prints/{print_id}/quotes")

    assert resposta.status_code == 200
    corpo = resposta.json()
    por_mercado = {linha["market"]: linha for linha in corpo["rows"]}
    assert set(por_mercado) == {"tcgplayer", "cardmarket", "mypcards", "ligamagic"}
    assert por_mercado["tcgplayer"]["status"] == "priced"
    assert por_mercado["cardmarket"]["status"] == "not_found"
    assert por_mercado["ligamagic"]["status"] == "not_collected_yet"
    assert por_mercado["mypcards"]["status"] == "unavailable"


async def test_a_linha_carrega_o_contrato_inteiro(sessao, fabrica_de_sessoes) -> None:
    """O contrato QuoteRow do design.md, campo a campo."""
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao,
        fabrica_de_sessoes,
        [FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])],
    )
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{print_id}/quotes")).json()

    linha = {item["market"]: item for item in corpo["rows"]}["tcgplayer"]
    assert set(linha) == CAMPOS_DA_LINHA
    # O carimbo sai com fuso: sem ele o navegador leria hora local.
    assert linha["collected_at"].endswith("Z")
    # Dinheiro trafega como string: JSON não tem decimal exato.
    assert linha["amount"] == "2.00"
    assert linha["amount_brl"] == "10.00"
    assert linha["currency"] == "USD"


async def test_todas_as_fontes_falhando_ainda_devolve_200(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.10: conhecimento parcial é resposta; 500 apagaria os motivos."""
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall",
                {"tcgplayer", "cardmarket"},
                falha=RuntimeError("scryfall fora do ar"),
            )
        ],
    )
    async with cliente:
        resposta = await cliente.get(f"/api/prints/{print_id}/quotes")

    assert resposta.status_code == 200
    corpo = resposta.json()
    por_mercado = {linha["market"]: linha for linha in corpo["rows"]}
    assert por_mercado["tcgplayer"]["status"] == "failed"
    assert por_mercado["cardmarket"]["status"] == "failed"

    assert len(corpo["failures"]) == 1
    falha = corpo["failures"][0]
    assert falha["provider"] == "scryfall"
    assert set(falha["markets"]) == {"tcgplayer", "cardmarket"}
    assert "scryfall fora do ar" in falha["reason"]


async def test_sem_falha_o_array_de_falhas_vem_vazio(
    sessao, fabrica_de_sessoes
) -> None:
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao,
        fabrica_de_sessoes,
        [FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])],
    )
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{print_id}/quotes")).json()

    assert corpo["failures"] == []


async def test_expoe_a_taxa_aplicada(sessao, fabrica_de_sessoes) -> None:
    """R4.6: a taxa que produziu o valor em real precisa ser visível."""
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao,
        fabrica_de_sessoes,
        [FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])],
    )
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{print_id}/quotes")).json()

    taxas = {taxa["base"]: taxa for taxa in corpo["fx"]["rates"]}
    assert taxas["USD"]["rate"] == "5.0"
    assert taxas["USD"]["quote"] == "BRL"
    assert taxas["USD"]["stale"] is False


async def test_sem_conversao_nao_lista_taxa_nenhuma(
    sessao, fabrica_de_sessoes
) -> None:
    """Só entra em fx a taxa realmente aplicada — nenhum preço, nenhuma taxa."""
    print_id = await _preparar(sessao)
    cliente = await _cliente(
        sessao, fabrica_de_sessoes, [FonteDePrecoStub("ligamagic", {"ligamagic"})]
    )
    async with cliente:
        corpo = (await cliente.get(f"/api/prints/{print_id}/quotes")).json()

    assert corpo["fx"]["rates"] == []


async def test_impressao_desconhecida_devolve_404(sessao, fabrica_de_sessoes) -> None:
    await _preparar(sessao)
    cliente = await _cliente(sessao, fabrica_de_sessoes, [])
    async with cliente:
        resposta = await cliente.get("/api/prints/9999/quotes")

    assert resposta.status_code == 404
    assert "9999" in resposta.json()["detail"]
