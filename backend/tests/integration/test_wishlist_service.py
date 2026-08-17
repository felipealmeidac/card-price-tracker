"""Testes do serviço de lista de desejos.

A lista de desejos é o que define o escopo da coleta diária: o coletor visita o
que está nela, e nada mais (R7.6). Por isso incluir uma carta enfileira coleta na
hora, e remover uma **não** apaga o histórico já construído.
"""

from datetime import timedelta
from decimal import Decimal

import pytest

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


class FonteDeCatalogoStub(FonteDePrecoStub):
    """Serve catálogo, não preço — o caso do riftscribe."""

    def __init__(self, codigo, jogos):
        super().__init__(codigo, jogos, set())
        self.capabilities = frozenset({Capability.CATALOG})


def _servico(fabrica_de_sessoes, fontes):
    from app.config import Settings
    from app.services.wishlist import ServicoDeListaDeDesejos
    from app.sources.registry import RegistroDeFontes

    registro = RegistroDeFontes(Settings(), fontes)
    return ServicoDeListaDeDesejos(registro, fabrica_de_sessoes)


def _scryfall():
    return FonteDePrecoStub("scryfall", {GameCode.MTG}, {"tcgplayer", "cardmarket"})


async def test_incluir_persiste_e_enfileira_uma_tarefa_por_fonte(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.1 e R6.2: confirma a inclusão e já manda buscar preço."""
    from sqlalchemy import select

    from app.db.models import CollectionTask, WishlistItem

    servico = _servico(
        fabrica_de_sessoes,
        [_scryfall(), FonteDePrecoStub("ligamagic", {GameCode.MTG}, {"ligamagic"})],
    )
    resultado = await servico.adicionar(impressao_mtg)

    assert resultado.already_tracked is False
    assert sorted(resultado.enqueued) == ["ligamagic", "scryfall"]

    itens = (await semeado.execute(select(WishlistItem))).scalars().all()
    assert [item.print_id for item in itens] == [impressao_mtg]
    tarefas = (await semeado.execute(select(CollectionTask))).scalars().all()
    assert len(tarefas) == 2
    # R6.2: prioridade imediata — não espera atrás da varredura noturna.
    assert {t.priority for t in tarefas} == {0}


async def test_incluir_duas_vezes_nao_muda_nada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.4: sem entrada nova e, principalmente, sem requisição nova."""
    from sqlalchemy import func, select

    from app.db.models import CollectionTask, WishlistItem

    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    await servico.adicionar(impressao_mtg)
    segunda = await servico.adicionar(impressao_mtg)

    assert segunda.already_tracked is True
    assert segunda.enqueued == ()
    assert await semeado.scalar(select(func.count()).select_from(WishlistItem)) == 1
    assert await semeado.scalar(select(func.count()).select_from(CollectionTask)) == 1


async def test_remover_apaga_a_entrada_e_preserva_o_historico(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.5: parar de acompanhar não pode apagar o que já foi medido."""
    from sqlalchemy import func, select

    from app.db.models import Market, PriceQuote, WishlistItem

    mercado = (
        await semeado.execute(select(Market).where(Market.code == "tcgplayer"))
    ).scalar_one()
    semeado.add(
        PriceQuote(
            print_id=impressao_mtg,
            market_id=mercado.id,
            amount_cents=200,
            currency="USD",
            amount_brl_cents=1000,
        )
    )
    await semeado.commit()

    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    await servico.adicionar(impressao_mtg)
    await servico.remover(impressao_mtg)

    assert await semeado.scalar(select(func.count()).select_from(WishlistItem)) == 0
    assert await semeado.scalar(select(func.count()).select_from(PriceQuote)) == 1


async def test_remover_o_que_nao_esta_na_lista_falha_nomeando_o_id(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from app.services.wishlist import NaoEstaNaLista

    servico = _servico(fabrica_de_sessoes, [_scryfall()])

    with pytest.raises(NaoEstaNaLista, match=str(impressao_mtg)):
        await servico.remover(impressao_mtg)


async def test_listar_traz_o_preco_mais_recente_em_real(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.6: o preço mais novo, e de qual loja ele veio."""
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote, agora_utc

    mercados = {
        m.code: m
        for m in (await semeado.execute(select(Market))).scalars().all()
    }
    semeado.add(
        PriceQuote(
            print_id=impressao_mtg,
            market_id=mercados["cardmarket"].id,
            amount_cents=300,
            currency="EUR",
            amount_brl_cents=1800,
            collected_at=agora_utc() - timedelta(hours=5),
        )
    )
    semeado.add(
        PriceQuote(
            print_id=impressao_mtg,
            market_id=mercados["tcgplayer"].id,
            amount_cents=200,
            currency="USD",
            amount_brl_cents=1000,
            collected_at=agora_utc(),
        )
    )
    await semeado.commit()

    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    await servico.adicionar(impressao_mtg)
    itens = await servico.listar()

    assert len(itens) == 1
    item = itens[0]
    assert item.print_id == impressao_mtg
    assert item.name_pt == "Raio"
    # O mais recente é o do tcgplayer, ainda que não seja o mais barato.
    assert item.amount_brl == Decimal("10.00")
    assert item.market == "tcgplayer"


async def test_listar_sem_preco_traz_a_entrada_com_valor_vazio(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """A carta acabou de entrar: aparece na lista, ainda sem preço."""
    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    await servico.adicionar(impressao_mtg)
    itens = await servico.listar()

    assert len(itens) == 1
    assert itens[0].amount_brl is None
    assert itens[0].market is None
    # R6.3: acabou de entrar, a coleta foi enfileirada — e a tela precisa poder
    # dizer "coletando" em vez de deduzir isso de "sem preço", que continuaria
    # verdadeiro depois que a coleta falhasse.
    assert itens[0].collection_pending is True


async def test_lista_vazia_devolve_lista_vazia(semeado, fabrica_de_sessoes) -> None:
    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    assert await servico.listar() == []


async def test_incluir_impressao_inexistente_falha_nomeando_o_id(
    semeado, fabrica_de_sessoes
) -> None:
    from app.services.erros import ImpressaoDesconhecida

    servico = _servico(fabrica_de_sessoes, [_scryfall()])

    with pytest.raises(ImpressaoDesconhecida, match="9999"):
        await servico.adicionar(9999)


async def test_falha_ao_enfileirar_nao_derruba_a_inclusao(
    semeado, fabrica_de_sessoes, impressao_mtg, monkeypatch
) -> None:
    """A varredura das 03:00 cobre depois — perder a entrada seria pior."""
    from sqlalchemy import func, select

    from app.collector.queue import FalhaAoEnfileirar
    from app.db.models import WishlistItem

    async def _explode(*args, **kwargs):
        raise FalhaAoEnfileirar("banco fora do ar")

    monkeypatch.setattr("app.services.wishlist.enfileirar", _explode)

    servico = _servico(fabrica_de_sessoes, [_scryfall()])
    resultado = await servico.adicionar(impressao_mtg)

    assert resultado.already_tracked is False
    assert resultado.enqueued == ()
    assert await semeado.scalar(select(func.count()).select_from(WishlistItem)) == 1


async def test_riftbound_entra_na_lista_sem_enfileirar_nada(
    semeado, fabrica_de_sessoes
) -> None:
    """Nenhuma fonte de preço serve Riftbound: a entrada existe, a fila não.

    O riftscribe declara apenas catálogo, e as duas lojas que dariam preço são as
    que a task 9 não conseguiu implementar.
    """
    from sqlalchemy import func, select

    from app.db.models import Card, CollectionTask, Game, Print

    jogo = (await semeado.execute(select(Game).where(Game.code == "RFT"))).scalar_one()
    carta = Card(
        game_id=jogo.id, name_en="Test Champion", normalized_en="test champion"
    )
    semeado.add(carta)
    await semeado.flush()
    impressao = Print(
        card_id=carta.id,
        set_code="OGN",
        set_name="Origins",
        collector_number="001",
        language="en",
        finish="normal",
        catalog_source="riftscribe",
        external_id="ogn-001-normal",
    )
    semeado.add(impressao)
    await semeado.commit()

    servico = _servico(
        fabrica_de_sessoes,
        [_scryfall(), FonteDeCatalogoStub("riftscribe", {GameCode.RFT})],
    )
    resultado = await servico.adicionar(impressao.id)

    assert resultado.enqueued == ()
    assert await semeado.scalar(select(func.count()).select_from(CollectionTask)) == 0
