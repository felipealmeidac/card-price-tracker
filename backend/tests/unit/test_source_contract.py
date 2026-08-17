"""Testes do contrato único de fonte.

O valor deste contrato é negativo, no bom sentido: enquanto ele se sustentar,
nenhuma lógica de comparação precisa saber que o LigaMagic é HTML e o Scryfall é
JSON. O dia em que precisar, o contrato vazou.
"""

from decimal import Decimal

import pytest

REFERENCIA = None  # preenchida em _referencia()


def _referencia():
    from app.sources.base import GameCode, PrintRef

    return PrintRef(
        game=GameCode.MTG,
        name_en="Lightning Bolt",
        name_pt="Raio",
        set_code="LEA",
        collector_number="161",
        language="en",
        finish="normal",
    )


def _fonte_de_catalogo():
    """Fonte que só serve catálogo — como o RiftScribe, que não tem preço."""
    from app.sources.base import (
        Capability,
        GameCode,
        PrintRecord,
        PrintRef,
        QuoteRecord,
        capacidade_nao_suportada,
    )

    class FonteSomenteCatalogo:
        code = "riftscribe"
        games = frozenset({GameCode.RFT})
        capabilities = frozenset({Capability.CATALOG})
        markets: frozenset[str] = frozenset()
        min_interval_seconds = 1.0

        async def search_catalog(self, query) -> list[PrintRecord]:
            return []

        async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
            capacidade_nao_suportada(self.code, Capability.PRICES)

    return FonteSomenteCatalogo()


def _fonte_de_dois_mercados():
    """Um provedor que alimenta dois mercados — o caso do Scryfall."""
    from app.sources.base import (
        Capability,
        GameCode,
        PrintRecord,
        PrintRef,
        QuoteRecord,
    )

    class FonteScryfall:
        code = "scryfall"
        games = frozenset({GameCode.MTG})
        capabilities = frozenset({Capability.CATALOG, Capability.PRICES})
        markets = frozenset({"tcgplayer", "cardmarket"})
        min_interval_seconds = 0.1

        async def search_catalog(self, query) -> list[PrintRecord]:
            return []

        async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
            return [
                QuoteRecord(
                    market_code="tcgplayer",
                    amount=Decimal("1.25"),
                    currency="USD",
                ),
                QuoteRecord(
                    market_code="cardmarket",
                    amount=Decimal("1.10"),
                    currency="EUR",
                ),
            ]

    return FonteScryfall()


def test_stub_conforme_satisfaz_o_protocolo() -> None:
    from app.sources.base import Source

    assert isinstance(_fonte_de_dois_mercados(), Source)
    assert isinstance(_fonte_de_catalogo(), Source)


async def test_capacidade_ausente_levanta_erro_nomeando_a_fonte() -> None:
    from app.sources.base import UnsupportedCapability

    fonte = _fonte_de_catalogo()

    with pytest.raises(UnsupportedCapability, match="riftscribe"):
        await fonte.fetch_prices(_referencia())


async def test_uma_chamada_pode_devolver_dois_mercados() -> None:
    """É esta capacidade que torna TCGplayer e Cardmarket linhas distintas."""
    fonte = _fonte_de_dois_mercados()

    cotacoes = await fonte.fetch_prices(_referencia())

    assert {c.market_code for c in cotacoes} == {"tcgplayer", "cardmarket"}
    assert {c.currency for c in cotacoes} == {"USD", "EUR"}


def test_cotacao_rejeita_valor_em_ponto_flutuante() -> None:
    """Dinheiro é Decimal em todo o caminho, do provedor ao banco."""
    from app.sources.base import QuoteRecord

    with pytest.raises(TypeError, match="Decimal"):
        QuoteRecord(market_code="tcgplayer", amount=12.50, currency="USD")


def test_listagem_rejeita_valor_em_ponto_flutuante() -> None:
    from app.sources.base import Listing

    with pytest.raises(TypeError, match="Decimal"):
        Listing(name="Lightning Bolt", amount=9.99, currency="BRL")


def test_cotacao_exige_market_code() -> None:
    """Sem o mercado, a cotação não diz de quem é o preço."""
    from app.sources.base import QuoteRecord

    with pytest.raises(TypeError):
        QuoteRecord(amount=Decimal("12.50"), currency="USD")


def test_registros_sao_imutaveis() -> None:
    """Congelados para que nada os altere entre a fonte e a comparação."""
    from dataclasses import FrozenInstanceError

    from app.sources.base import QuoteRecord

    cotacao = QuoteRecord(
        market_code="tcgplayer", amount=Decimal("1.25"), currency="USD"
    )

    with pytest.raises(FrozenInstanceError):
        cotacao.amount = Decimal("0.01")  # type: ignore[misc]


def test_kind_nao_faz_parte_do_protocolo() -> None:
    """O tipo é derivado pelo registro, não declarado pela fonte.

    Se a fonte pudesse declará-lo, voltaria a ser possível uma fonte de 360 s
    afirmar que responde ao vivo — exatamente a discordância que a regra existe
    para impedir.

    A asserção positiva vem antes de propósito: sem ela, uma versão do Python sem
    ``__protocol_attrs__`` faria este teste passar sem verificar nada.
    """
    from app.sources.base import Source

    atributos = getattr(Source, "__protocol_attrs__", None)
    assert atributos is not None, "esta versão do Python não expõe os atributos"
    assert "min_interval_seconds" in atributos
    assert "markets" in atributos
    assert "kind" not in atributos
