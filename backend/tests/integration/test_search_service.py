"""Testes do serviço de busca.

As fontes aqui são stubs: o que se verifica é a orquestração — validação, cache
local, tolerância a fonte que falha e truncamento — e não o mapeamento de cada
API, que já tem seus próprios testes na task 8.
"""

import pytest

from app.sources.base import Capability, CatalogQuery, GameCode, PrintRecord, PrintRef


class FonteStub:
    """Fonte de catálogo que devolve um conjunto fixo e conta as chamadas."""

    def __init__(self, codigo: str, jogos, prints, falha: Exception | None = None):
        self.code = codigo
        self.games = frozenset(jogos)
        self.capabilities = frozenset({Capability.CATALOG})
        self.markets: frozenset[str] = frozenset()
        self.min_interval_seconds = 0.1
        self._prints = prints
        self._falha = falha
        self.chamadas = 0

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        self.chamadas += 1
        if self._falha is not None:
            raise self._falha
        return list(self._prints)

    async def fetch_prices(self, ref: PrintRef) -> list:
        return []


def _print(nome_en: str, numero: str, nome_pt: str | None = None) -> PrintRecord:
    return PrintRecord(
        game=GameCode.MTG,
        name_en=nome_en,
        name_pt=nome_pt,
        set_code="M10",
        set_name="Magic 2010",
        collector_number=numero,
        language="en",
        finish="normal",
        external_id=f"m10-{numero}-normal",
    )


async def _servico(sessao, fabrica_de_sessoes, fontes):
    from app.config import Settings
    from app.db.seed import semear
    from app.services.search import ServicoDeBusca
    from app.sources.registry import RegistroDeFontes

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    registro = RegistroDeFontes(configuracoes, fontes)
    return ServicoDeBusca(registro, fabrica_de_sessoes)


async def test_termo_curto_falha_antes_de_qualquer_requisicao(
    sessao, fabrica_de_sessoes
) -> None:
    """R1.5: validar antes de sair para a rede, não depois."""
    from app.services.search import TermoMuitoCurto

    fonte = FonteStub("scryfall", {GameCode.MTG}, [_print("Lightning Bolt", "146")])
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    with pytest.raises(TermoMuitoCurto, match="term"):
        await servico.buscar(GameCode.MTG, "ra")

    assert fonte.chamadas == 0


async def test_primeira_busca_consulta_a_fonte_e_persiste(
    sessao, fabrica_de_sessoes
) -> None:
    from sqlalchemy import func, select

    from app.db.models import Card, Print

    fonte = FonteStub(
        "scryfall", {GameCode.MTG}, [_print("Lightning Bolt", "146", "Raio")]
    )
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    resultado = await servico.buscar(GameCode.MTG, "lightning bolt")

    assert fonte.chamadas == 1
    assert len(resultado.items) == 1
    assert resultado.items[0].name_en == "Lightning Bolt"
    assert resultado.items[0].set_code == "M10"

    await sessao.rollback()
    cartas = await sessao.execute(select(func.count()).select_from(Card))
    impressoes = await sessao.execute(select(func.count()).select_from(Print))
    assert cartas.scalar_one() == 1
    assert impressoes.scalar_one() == 1


async def test_termo_em_portugues_encontra_carta_de_nome_ingles(
    sessao, fabrica_de_sessoes
) -> None:
    """R1.2: buscar "Raio" precisa chegar em Lightning Bolt."""
    fonte = FonteStub(
        "scryfall", {GameCode.MTG}, [_print("Lightning Bolt", "146", "Raio")]
    )
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    # A primeira busca popula o catálogo local a partir da fonte.
    await servico.buscar(GameCode.MTG, "lightning bolt")
    # A segunda usa o nome em português já gravado.
    resultado = await servico.buscar(GameCode.MTG, "raio")

    assert [i.name_en for i in resultado.items] == ["Lightning Bolt"]
    assert resultado.items[0].name_pt == "Raio"


async def test_segunda_busca_identica_nao_sai_para_a_rede(
    sessao, fabrica_de_sessoes
) -> None:
    """O cache local é o que torna a segunda busca instantânea."""
    fonte = FonteStub("scryfall", {GameCode.MTG}, [_print("Lightning Bolt", "146")])
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    await servico.buscar(GameCode.MTG, "lightning bolt")
    await servico.buscar(GameCode.MTG, "lightning bolt")

    assert fonte.chamadas == 1


async def test_fonte_que_falha_nao_derruba_as_outras(
    sessao, fabrica_de_sessoes
) -> None:
    """R5.11: uma fonte fora do ar não pode zerar a busca inteira."""
    quebrada = FonteStub(
        "scryfall", {GameCode.MTG}, [], falha=RuntimeError("fonte fora do ar")
    )
    boa = FonteStub("pokemontcg", {GameCode.MTG}, [_print("Lightning Bolt", "146")])
    servico = await _servico(sessao, fabrica_de_sessoes, [quebrada, boa])

    resultado = await servico.buscar(GameCode.MTG, "lightning bolt")

    assert quebrada.chamadas == 1
    assert boa.chamadas == 1
    assert len(resultado.items) == 1


async def test_cinquenta_e_um_resultados_truncam_em_cinquenta(
    sessao, fabrica_de_sessoes
) -> None:
    """R1.3: devolve 50 e avisa que há mais."""
    muitos = [_print(f"Carta {n:03d}", str(n)) for n in range(51)]
    fonte = FonteStub("scryfall", {GameCode.MTG}, muitos)
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    resultado = await servico.buscar(GameCode.MTG, "carta")

    assert len(resultado.items) == 50
    assert resultado.truncated is True
    assert resultado.total == 51


async def test_sem_correspondencia_devolve_vazio_sem_erro(
    sessao, fabrica_de_sessoes
) -> None:
    """R1.4: nenhuma carta encontrada é resultado, não falha."""
    fonte = FonteStub("scryfall", {GameCode.MTG}, [])
    servico = await _servico(sessao, fabrica_de_sessoes, [fonte])

    resultado = await servico.buscar(GameCode.MTG, "carta inexistente")

    assert resultado.items == []
    assert resultado.truncated is False
