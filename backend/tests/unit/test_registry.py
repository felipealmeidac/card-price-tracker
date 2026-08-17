"""Testes do registro de fontes.

As fontes concretas só chegam nas tasks 8 e 9, então o registro recebe as suas
por injeção e aqui usamos stubs que satisfazem o protocolo. É o que permite
verificar a resolução isoladamente, antes de existir qualquer integração real.
"""

import pytest


def _stub(codigo, jogos, capacidades, mercados=frozenset(), intervalo=1.0):
    from app.sources.base import PrintRecord, PrintRef, QuoteRecord

    class Stub:
        code = codigo
        games = frozenset(jogos)
        capabilities = frozenset(capacidades)
        markets = frozenset(mercados)
        min_interval_seconds = intervalo

        async def search_catalog(self, query) -> list[PrintRecord]:
            return []

        async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
            return []

    return Stub()


def _fontes_padrao():
    from app.sources.base import Capability, GameCode

    return [
        _stub(
            "scryfall",
            {GameCode.MTG},
            {Capability.CATALOG, Capability.PRICES},
            {"tcgplayer", "cardmarket"},
            0.1,
        ),
        _stub("riftscribe", {GameCode.RFT}, {Capability.CATALOG}, frozenset(), 1.0),
        _stub(
            "mypcards",
            {GameCode.MTG, GameCode.PKM, GameCode.RFT},
            {Capability.PRICES},
            {"mypcards"},
            2.0,
        ),
        _stub("ligamagic", {GameCode.MTG}, {Capability.PRICES}, {"ligamagic"}, 360.0),
    ]


def _registro(configuracoes=None, fontes=None):
    from app.config import Settings
    from app.sources.registry import RegistroDeFontes

    return RegistroDeFontes(
        configuracoes or Settings(), fontes if fontes is not None else _fontes_padrao()
    )


def test_intervalo_de_360s_deriva_somente_coleta() -> None:
    from app.sources.base import SourceKind

    registro = _registro()

    assert registro.kind_de("ligamagic") is SourceKind.COLLECTION_ONLY


def test_intervalo_curto_deriva_ao_vivo() -> None:
    from app.sources.base import SourceKind

    registro = _registro()

    assert registro.kind_de("mypcards") is SourceKind.LIVE
    assert registro.kind_de("scryfall") is SourceKind.LIVE


def test_fonte_nao_pode_contradizer_o_proprio_limite() -> None:
    """O ponto central: quem decide o tipo é a configuração, não a fonte.

    Este stub do LigaMagic mente, declarando 0,1 s. O registro ignora e continua
    classificando como só-coleta, porque a configuração diz 360 s.
    """
    from app.sources.base import Capability, GameCode, SourceKind

    mentiroso = _stub(
        "ligamagic", {GameCode.MTG}, {Capability.PRICES}, {"ligamagic"}, 0.1
    )
    registro = _registro(fontes=[mentiroso])

    assert registro.kind_de("ligamagic") is SourceKind.COLLECTION_ONLY


def test_filtro_por_jogo_exclui_os_demais() -> None:
    from app.sources.base import Capability, GameCode

    registro = _registro()

    codigos = {f.code for f in registro.for_game(GameCode.RFT, Capability.PRICES)}

    assert codigos == {"mypcards"}


def test_filtro_por_capacidade_exclui_fonte_so_de_catalogo() -> None:
    from app.sources.base import Capability, GameCode

    registro = _registro()

    precos = {f.code for f in registro.for_game(GameCode.RFT, Capability.PRICES)}
    catalogo = {f.code for f in registro.for_game(GameCode.RFT, Capability.CATALOG)}

    assert "riftscribe" not in precos
    assert catalogo == {"riftscribe"}


def test_filtro_por_tipo_separa_ao_vivo_de_somente_coleta() -> None:
    from app.sources.base import Capability, GameCode, SourceKind

    registro = _registro()

    ao_vivo = {
        f.code
        for f in registro.for_game(GameCode.MTG, Capability.PRICES, SourceKind.LIVE)
    }
    coleta = {
        f.code
        for f in registro.for_game(
            GameCode.MTG, Capability.PRICES, SourceKind.COLLECTION_ONLY
        )
    }

    assert ao_vivo == {"scryfall", "mypcards"}
    assert coleta == {"ligamagic"}


def test_fonte_desabilitada_fica_de_fora() -> None:
    from app.config import Settings
    from app.sources.base import Capability, GameCode

    configuracoes = Settings()
    configuracoes.providers["mypcards"].enabled = False
    registro = _registro(configuracoes)

    codigos = {f.code for f in registro.for_game(GameCode.MTG, Capability.PRICES)}

    assert "mypcards" not in codigos
    assert "mypcards" not in registro.enabled_codes()


def test_codigo_desconhecido_levanta_nomeando_o_codigo() -> None:
    from app.sources.registry import UnknownSource

    registro = _registro()

    with pytest.raises(UnknownSource, match="inexistente"):
        registro.get("inexistente")


def test_fonte_ausente_da_configuracao_e_rejeitada_na_construcao() -> None:
    """Uma fonte sem configuração não tem intervalo — e sem intervalo não há ritmo."""
    from app.sources.base import Capability, GameCode
    from app.sources.registry import UnknownSource

    orfa = _stub("loja_fantasma", {GameCode.MTG}, {Capability.PRICES})

    with pytest.raises(UnknownSource, match="loja_fantasma"):
        _registro(fontes=[orfa])


def test_enabled_codes_lista_apenas_as_registradas() -> None:
    registro = _registro()

    assert set(registro.enabled_codes()) == {
        "scryfall",
        "riftscribe",
        "mypcards",
        "ligamagic",
    }


def test_get_devolve_a_fonte_registrada() -> None:
    registro = _registro()

    assert registro.get("scryfall").code == "scryfall"
