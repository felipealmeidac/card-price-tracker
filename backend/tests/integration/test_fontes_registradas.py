"""Verificação de contrato entre as fontes concretas e o registro.

Os testes da task 5 usam stubs, que satisfazem o protocolo por construção. Estes
usam as fontes **de verdade** — é o que impede a classe de defeito em que o stub
passa e a implementação real não.
"""

from app.sources.base import Capability, GameCode, Source, SourceKind


def _fontes(cliente, configuracoes):
    from app.sources.pokemontcg import PokemonTcgSource
    from app.sources.riftscribe import RiftScribeSource
    from app.sources.scryfall import ScryfallSource

    return [
        ScryfallSource(cliente, configuracoes.providers["scryfall"]),
        PokemonTcgSource(cliente, configuracoes.providers["pokemontcg"]),
        RiftScribeSource(cliente, configuracoes.providers["riftscribe"]),
    ]


def test_fontes_reais_satisfazem_o_protocolo() -> None:
    from app.config import Settings

    configuracoes = Settings()
    for fonte in _fontes(cliente=None, configuracoes=configuracoes):
        assert isinstance(fonte, Source), fonte.code


def test_intervalo_vem_da_configuracao_e_nao_do_codigo() -> None:
    """A fonte não declara o próprio ritmo: ela o lê dos ajustes."""
    from app.config import Settings

    configuracoes = Settings()
    fontes = {f.code: f for f in _fontes(None, configuracoes)}

    assert fontes["scryfall"].min_interval_seconds == 0.1
    assert fontes["riftscribe"].min_interval_seconds == 1.0


def test_registro_aceita_as_tres_e_resolve_por_jogo() -> None:
    from app.config import Settings
    from app.sources.registry import RegistroDeFontes

    configuracoes = Settings()
    registro = RegistroDeFontes(configuracoes, _fontes(None, configuracoes))

    magic = registro.for_game(GameCode.MTG, Capability.PRICES)
    riftbound = registro.for_game(GameCode.RFT, Capability.CATALOG)

    assert [f.code for f in magic] == ["scryfall"]
    assert [f.code for f in riftbound] == ["riftscribe"]
    # O RiftScribe não serve preço, então não aparece filtrando por PRICES.
    assert registro.for_game(GameCode.RFT, Capability.PRICES) == []


def test_todas_as_tres_sao_classificadas_ao_vivo() -> None:
    """Nenhuma API de catálogo tem Crawl-delay que a torne só-coleta."""
    from app.config import Settings
    from app.sources.registry import RegistroDeFontes

    configuracoes = Settings()
    registro = RegistroDeFontes(configuracoes, _fontes(None, configuracoes))

    for codigo in ("scryfall", "pokemontcg", "riftscribe"):
        assert registro.kind_de(codigo) is SourceKind.LIVE


def test_mercados_declarados_batem_com_a_carga_inicial() -> None:
    """Scryfall e pokemontcg servem os dois mercados; RiftScribe, nenhum."""
    from app.config import Settings

    configuracoes = Settings()
    fontes = {f.code: f for f in _fontes(None, configuracoes)}

    assert fontes["scryfall"].markets == frozenset({"tcgplayer", "cardmarket"})
    assert fontes["pokemontcg"].markets == frozenset({"tcgplayer", "cardmarket"})
    assert fontes["riftscribe"].markets == frozenset()
