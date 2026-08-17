"""Testes da migração inicial e dos PRAGMAs de conexão.

Os testes de migração são funções **síncronas** de propósito: o env.py assíncrono
do Alembic chama asyncio.run() internamente, e isso estoura se já houver um event
loop rodando. Os testes de PRAGMA, que precisam do nosso engine, são assíncronos.
"""

from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, inspect, text

RAIZ_BACKEND = Path(__file__).resolve().parents[2]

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

INDICES_ESPERADOS = {
    "ix_card_game_normalized_en",
    "ix_card_game_normalized_pt",
    "ix_price_quote_print_market_collected",
    "ix_collection_task_pending",
}


def _config_alembic(caminho_db: Path) -> Config:
    cfg = Config(str(RAIZ_BACKEND / "alembic.ini"))
    cfg.set_main_option("script_location", str(RAIZ_BACKEND / "alembic"))
    cfg.set_main_option(
        "sqlalchemy.url", f"sqlite+aiosqlite:///{caminho_db.as_posix()}"
    )
    return cfg


def _tabelas(caminho_db: Path) -> set[str]:
    engine = create_engine(f"sqlite:///{caminho_db.as_posix()}")
    try:
        with engine.connect() as conexao:
            return set(inspect(conexao).get_table_names())
    finally:
        engine.dispose()


def test_upgrade_cria_todas_as_tabelas(tmp_path: Path) -> None:
    banco = tmp_path / "teste.db"

    command.upgrade(_config_alembic(banco), "head")

    nomes = _tabelas(banco)
    assert TABELAS_ESPERADAS <= nomes, TABELAS_ESPERADAS - nomes
    assert "alembic_version" in nomes


def test_downgrade_esvazia_o_esquema(tmp_path: Path) -> None:
    """A migração precisa ser reversível — sem isso não há como voltar atrás."""
    banco = tmp_path / "teste.db"
    cfg = _config_alembic(banco)

    command.upgrade(cfg, "head")
    command.downgrade(cfg, "base")

    restantes = _tabelas(banco) - {"alembic_version"}
    assert restantes == set(), restantes


def test_indices_do_design_existem(tmp_path: Path) -> None:
    banco = tmp_path / "teste.db"
    command.upgrade(_config_alembic(banco), "head")

    engine = create_engine(f"sqlite:///{banco.as_posix()}")
    try:
        with engine.connect() as conexao:
            inspetor = inspect(conexao)
            encontrados = {
                indice["name"]
                for tabela in TABELAS_ESPERADAS
                for indice in inspetor.get_indexes(tabela)
            }
    finally:
        engine.dispose()

    assert INDICES_ESPERADOS <= encontrados, INDICES_ESPERADOS - encontrados


async def test_wal_busy_timeout_e_chaves_estrangeiras(tmp_path: Path) -> None:
    """Os três PRAGMAs precisam valer em toda conexão nova, não só na primeira.

    WAL permite leitura concorrente com escrita; o busy_timeout de 5 s é a janela
    em que a API espera o worker soltar o lock; e sem foreign_keys=ON o SQLite
    ignora as chaves estrangeiras, deixando as restrições do modelo decorativas.
    """
    from app.db.engine import criar_engine

    banco = tmp_path / "pragmas.db"
    engine = criar_engine(f"sqlite+aiosqlite:///{banco.as_posix()}")
    try:
        async with engine.connect() as conexao:
            modo = await conexao.execute(text("PRAGMA journal_mode"))
            espera = await conexao.execute(text("PRAGMA busy_timeout"))
            fks = await conexao.execute(text("PRAGMA foreign_keys"))

            assert modo.scalar_one().lower() == "wal"
            assert espera.scalar_one() == 5000
            assert fks.scalar_one() == 1
    finally:
        await engine.dispose()
