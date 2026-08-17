"""Fixtures compartilhadas pela suíte.

O motor é o mesmo que a aplicação usa em produção — SQLite via aiosqlite — para
que os testes exercitem o driver real, e não um caminho síncrono que nunca roda.
"""

import pytest_asyncio
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from sqlalchemy.pool import StaticPool


@pytest_asyncio.fixture
async def sessao():
    """Banco em memória com o esquema criado, um por teste.

    StaticPool mantém uma única conexão viva: sem ele, cada conexão nova abriria
    um banco em memória vazio e o esquema desapareceria entre as operações.
    """
    from app.db.models import Base

    engine = create_async_engine(
        "sqlite+aiosqlite:///:memory:",
        poolclass=StaticPool,
        connect_args={"check_same_thread": False},
    )
    async with engine.begin() as conexao:
        await conexao.run_sync(Base.metadata.create_all)

    fabrica = async_sessionmaker(engine, expire_on_commit=False)
    async with fabrica() as s:
        yield s

    await engine.dispose()
