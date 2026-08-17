"""Fixtures compartilhadas pela suíte.

O motor é o mesmo que a aplicação usa em produção — SQLite via aiosqlite — para
que os testes exercitem o driver real, e não um caminho síncrono que nunca roda.
"""

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest_asyncio.fixture
async def engine():
    """Motor em memória com o esquema criado, um por teste.

    StaticPool mantém uma única conexão viva: sem ele, cada conexão nova abriria
    um banco em memória vazio e o esquema desapareceria entre as operações. É
    também o que permite a várias sessões deste motor enxergarem os mesmos dados.
    """
    from app.db.models import Base

    motor = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with motor.begin() as conexao:
        await conexao.run_sync(Base.metadata.create_all)

    yield motor

    await motor.dispose()


@pytest_asyncio.fixture
async def fabrica_de_sessoes(engine):
    """Fábrica ligada ao motor do teste.

    Componentes que precisam da própria transação — como o limitador de ritmo,
    cujo carimbo tem de persistir mesmo se o trabalho do chamador falhar —
    recebem a fábrica, e não uma sessão pronta.
    """
    return async_sessionmaker(engine, expire_on_commit=False)


@pytest_asyncio.fixture
async def sessao(fabrica_de_sessoes):
    """Sessão única para os testes que só precisam ler e gravar."""
    async with fabrica_de_sessoes() as s:
        yield s


@pytest_asyncio.fixture
async def semeado(sessao):
    """Base com jogos, provedores, mercados e vínculos carregados."""
    from app.config import Settings
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()
    return sessao


@pytest_asyncio.fixture
async def impressao_mtg(semeado):
    """Uma impressão de Magic pronta para receber preço. Devolve o id."""
    from sqlalchemy import select

    from app.db.models import Card, Game, Print

    jogo = (await semeado.execute(select(Game).where(Game.code == "MTG"))).scalar_one()
    carta = Card(
        game_id=jogo.id,
        name_en="Lightning Bolt",
        name_pt="Raio",
        normalized_en="lightning bolt",
        normalized_pt="raio",
    )
    semeado.add(carta)
    await semeado.flush()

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
    semeado.add(impressao)
    await semeado.flush()
    await semeado.commit()
    return impressao.id
