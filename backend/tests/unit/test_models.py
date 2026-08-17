"""Testes do modelo de dados.

O motor usado aqui é o mesmo que a aplicação usa em produção — SQLite via
aiosqlite — para que o teste exercite o driver real, e não um caminho síncrono
que nunca roda de verdade.

Nomes de tabela e coluna seguem o design (inglês) por serem contrato.
"""

from datetime import datetime

import pytest
from sqlalchemy import Float, Integer, func, inspect, select
from sqlalchemy.exc import IntegrityError

TABELAS_ESPERADAS = {
    "game",
    "card",
    "print",
    "provider",
    "market",
    "price_quote",
    "wishlist_item",
    "match_failure",
    "fx_rate",
    "collection_run",
    "collection_task",
    "provider_market",
}


async def _jogo_e_impressao(sessao):
    """Cria um jogo, uma carta e devolve a carta — base mínima para uma impressão."""
    from app.db.models import Card, Game

    jogo = Game(code="MTG", name="Magic: The Gathering")
    sessao.add(jogo)
    await sessao.flush()

    carta = Card(
        game_id=jogo.id,
        name_en="Lightning Bolt",
        normalized_en="lightning bolt",
        name_pt="Raio",
        normalized_pt="raio",
    )
    sessao.add(carta)
    await sessao.flush()
    return carta


async def test_todas_as_tabelas_sao_criadas(sessao) -> None:
    """As onze tabelas do diagrama ER existem depois de create_all."""
    conexao = await sessao.connection()
    nomes = await conexao.run_sync(lambda c: set(inspect(c).get_table_names()))

    assert TABELAS_ESPERADAS <= nomes, TABELAS_ESPERADAS - nomes


async def test_impressao_duplicada_e_rejeitada(sessao) -> None:
    """(catalog_source, external_id) identifica uma impressão de forma única.

    Sem isso, uma segunda passada do catálogo duplicaria toda a base de cartas.
    """
    from app.db.models import Print

    carta = await _jogo_e_impressao(sessao)
    comum = dict(
        card_id=carta.id,
        set_code="LEA",
        set_name="Limited Edition Alpha",
        language="en",
        finish="normal",
        catalog_source="scryfall",
        external_id="abc-123",
    )
    sessao.add(Print(**comum))
    await sessao.flush()

    sessao.add(Print(**comum))
    with pytest.raises(IntegrityError):
        await sessao.flush()


def test_valores_monetarios_sao_inteiros_e_nunca_float() -> None:
    """Dinheiro em centavos inteiros. Float binário não representa decimal exato.

    Este teste não precisa de banco: ele lê a definição das colunas.
    """
    from app.db.models import Base, PriceQuote

    colunas = {c.name: c.type for c in PriceQuote.__table__.columns}
    assert isinstance(colunas["amount_cents"], Integer)
    assert isinstance(colunas["amount_brl_cents"], Integer)

    # A taxa de câmbio é Float de propósito: é um fator, não dinheiro.
    assert isinstance(colunas["fx_rate"], Float)

    # Nenhuma coluna monetária, em nenhuma tabela, pode ser ponto flutuante.
    for tabela in Base.metadata.tables.values():
        for coluna in tabela.columns:
            if coluna.name.endswith("_cents"):
                assert isinstance(coluna.type, Integer), f"{tabela.name}.{coluna.name}"


async def test_o_mesmo_mercado_muda_de_provedor_conforme_o_jogo(sessao) -> None:
    """TCGplayer chega pelo Scryfall no Magic e pela pokemontcg.io no Pokémon.

    É por isso que o vínculo é um trio (jogo, mercado, provedor) e não um campo
    único em market: o mesmo mercado tem provedores diferentes por jogo.
    """
    from app.db.models import Game, Market, Provider, ProviderMarket

    magic = Game(code="MTG", name="Magic: The Gathering")
    pokemon = Game(code="PKM", name="Pokémon TCG")
    scryfall = Provider(
        code="scryfall",
        kind="live",
        min_interval_seconds=0.1,
        rate_bucket="scryfall",
        enabled=True,
    )
    pokemontcg = Provider(
        code="pokemontcg",
        kind="live",
        min_interval_seconds=0.1,
        rate_bucket="pokemontcg",
        enabled=True,
    )
    tcgplayer = Market(code="tcgplayer", display_name="TCGplayer", enabled=True)
    cardmarket = Market(code="cardmarket", display_name="Cardmarket", enabled=True)
    sessao.add_all([magic, pokemon, scryfall, pokemontcg, tcgplayer, cardmarket])
    await sessao.flush()

    sessao.add_all(
        [
            ProviderMarket(
                game_id=magic.id, market_id=tcgplayer.id, provider_id=scryfall.id
            ),
            ProviderMarket(
                game_id=magic.id, market_id=cardmarket.id, provider_id=scryfall.id
            ),
            ProviderMarket(
                game_id=pokemon.id,
                market_id=tcgplayer.id,
                provider_id=pokemontcg.id,
            ),
            ProviderMarket(
                game_id=pokemon.id,
                market_id=cardmarket.id,
                provider_id=pokemontcg.id,
            ),
        ]
    )
    await sessao.flush()

    # O Scryfall alimenta dois mercados.
    do_scryfall = await sessao.execute(
        select(func.count())
        .select_from(ProviderMarket)
        .where(ProviderMarket.provider_id == scryfall.id)
    )
    assert do_scryfall.scalar_one() == 2

    # E o mesmo mercado tcgplayer é servido por dois provedores distintos.
    provedores_do_tcgplayer = await sessao.execute(
        select(func.count(func.distinct(ProviderMarket.provider_id))).where(
            ProviderMarket.market_id == tcgplayer.id
        )
    )
    assert provedores_do_tcgplayer.scalar_one() == 2


async def test_um_mercado_tem_um_unico_provedor_por_jogo(sessao) -> None:
    """Dentro de um jogo o vínculo precisa ser único, ou a busca ficaria ambígua."""
    from app.db.models import Game, Market, Provider, ProviderMarket

    magic = Game(code="MTG", name="Magic: The Gathering")
    scryfall = Provider(
        code="scryfall",
        kind="live",
        min_interval_seconds=0.1,
        rate_bucket="scryfall",
        enabled=True,
    )
    mypcards = Provider(
        code="mypcards",
        kind="live",
        min_interval_seconds=2.0,
        rate_bucket="mypcards",
        enabled=True,
    )
    tcgplayer = Market(code="tcgplayer", display_name="TCGplayer", enabled=True)
    sessao.add_all([magic, scryfall, mypcards, tcgplayer])
    await sessao.flush()

    sessao.add(
        ProviderMarket(
            game_id=magic.id, market_id=tcgplayer.id, provider_id=scryfall.id
        )
    )
    await sessao.flush()

    sessao.add(
        ProviderMarket(
            game_id=magic.id, market_id=tcgplayer.id, provider_id=mypcards.id
        )
    )
    with pytest.raises(IntegrityError):
        await sessao.flush()


async def test_cotacao_exige_mercado(sessao) -> None:
    """Uma cotação sem mercado não diz de onde veio o preço — é dado inútil."""
    from app.db.models import PriceQuote

    carta = await _jogo_e_impressao(sessao)
    from app.db.models import Print

    impressao = Print(
        card_id=carta.id,
        set_code="LEA",
        set_name="Limited Edition Alpha",
        language="en",
        finish="normal",
        catalog_source="scryfall",
        external_id="sem-mercado",
    )
    sessao.add(impressao)
    await sessao.flush()

    sessao.add(
        PriceQuote(
            print_id=impressao.id,
            market_id=None,
            amount_cents=1250,
            currency="BRL",
            fx_stale=False,
            collected_at=datetime(2026, 8, 17, 3, 0, 0),
        )
    )
    with pytest.raises(IntegrityError):
        await sessao.flush()


async def test_tarefa_de_coleta_exige_provedor(sessao) -> None:
    """O ritmo pertence ao provedor, então a tarefa precisa saber qual host chamar."""
    from app.db.models import CollectionTask, Print

    carta = await _jogo_e_impressao(sessao)
    impressao = Print(
        card_id=carta.id,
        set_code="LEA",
        set_name="Limited Edition Alpha",
        language="en",
        finish="normal",
        catalog_source="scryfall",
        external_id="sem-provedor",
    )
    sessao.add(impressao)
    await sessao.flush()

    sessao.add(
        CollectionTask(
            print_id=impressao.id,
            provider_id=None,
            status="pending",
            priority=0,
            attempts=0,
            requested_at=datetime(2026, 8, 17, 3, 0, 0),
        )
    )
    with pytest.raises(IntegrityError):
        await sessao.flush()
