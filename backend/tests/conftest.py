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
