"""Ambiente de migração do Alembic.

A URL vem do alembic.ini quando definida (é assim que os testes apontam para um
banco temporário) e, caso contrário, das configurações da aplicação. O engine é o
mesmo de app/db/engine.py, para que a migração rode com os mesmos PRAGMAs da
aplicação em vez de uma conexão com comportamento diferente.
"""

import asyncio
from logging.config import fileConfig

from sqlalchemy.engine import Connection

from alembic import context
from app.config import Settings
from app.db.engine import criar_engine
from app.db.models import Base

config = context.config

if config.config_file_name is not None:
    fileConfig(config.config_file_name)

# É daqui que o autogenerate descobre o esquema desejado.
target_metadata = Base.metadata

# Índices baseados em expressão que o SQLite não consegue refletir. O Alembic os
# vê como "mudados" em toda revisão e propõe derrubar e recriar — e, no
# downgrade, recria sem o DESC. Eles são geridos à mão na migração inicial e
# ficam fora da comparação para que nenhuma revisão futura os degrade.
INDICES_SOB_GESTAO_MANUAL = frozenset({"ix_price_quote_print_market_collected"})


def _incluir_objeto(objeto, nome, tipo, refletido, comparar_com) -> bool:
    if tipo == "index" and nome in INDICES_SOB_GESTAO_MANUAL:
        return False
    return True


def _url_do_banco() -> str:
    """URL do ini quando presente; senão, a das configurações da aplicação."""
    do_ini = config.get_main_option("sqlalchemy.url", default="")
    if do_ini:
        return do_ini
    return Settings().database_url


def _configurar_contexto(connection: Connection) -> None:
    context.configure(
        connection=connection,
        target_metadata=target_metadata,
        # Obrigatório no SQLite: ele não suporta a maior parte dos ALTER TABLE,
        # então o Alembic emula recriando a tabela e copiando os dados.
        render_as_batch=True,
        compare_type=True,
        include_object=_incluir_objeto,
    )


def run_migrations_offline() -> None:
    """Gera o SQL sem conectar — útil para revisar a migração antes de aplicá-la."""
    context.configure(
        url=_url_do_banco(),
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def do_run_migrations(connection: Connection) -> None:
    _configurar_contexto(connection)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    conectavel = criar_engine(_url_do_banco())
    try:
        async with conectavel.connect() as conexao:
            await conexao.run_sync(do_run_migrations)
    finally:
        await conectavel.dispose()


def run_migrations_online() -> None:
    asyncio.run(run_async_migrations())


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
