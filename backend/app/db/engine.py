"""Engine assíncrono e fábrica de sessões.

O driver é assíncrono porque o ``busy_timeout`` abaixo é uma janela de bloqueio
real: enquanto o coletor noturno segura o lock de escrita, uma escrita da API
espera até 5 segundos. Num motor síncrono dentro de um handler ``async def``,
esses 5 segundos congelariam o event loop e, com ele, toda requisição HTTP em voo
para o Scryfall e para as lojas.
"""

from typing import Any

from sqlalchemy import event
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

# Quanto tempo uma conexão espera o lock de escrita antes de desistir.
BUSY_TIMEOUT_MS = 5000


def _aplicar_pragmas(conexao_dbapi: Any, registro_de_conexao: Any) -> None:
    """Aplica os PRAGMAs a cada conexão nova.

    São por conexão, e não por arquivo de banco: uma conexão que não os receba
    ignora chaves estrangeiras silenciosamente e desiste na hora ao encontrar o
    banco travado. Por isso ficam num listener de ``connect``, e não numa
    chamada única na inicialização.
    """
    cursor = conexao_dbapi.cursor()
    try:
        # WAL deixa leitura e escrita conviverem: a API consulta enquanto o
        # coletor grava.
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute(f"PRAGMA busy_timeout={BUSY_TIMEOUT_MS}")
        # O SQLite ignora chaves estrangeiras por padrão. Sem esta linha, as
        # restrições declaradas no modelo seriam apenas decorativas.
        cursor.execute("PRAGMA foreign_keys=ON")
    finally:
        cursor.close()


def criar_engine(database_url: str) -> AsyncEngine:
    """Cria o engine assíncrono com os PRAGMAs amarrados a cada conexão."""
    engine = create_async_engine(database_url)
    event.listen(engine.sync_engine, "connect", _aplicar_pragmas)
    return engine


def criar_fabrica_de_sessoes(
    engine: AsyncEngine,
) -> async_sessionmaker[AsyncSession]:
    """Fábrica de sessões.

    ``expire_on_commit=False`` evita que atributos já carregados disparem uma
    consulta nova depois do commit — em código assíncrono isso viraria I/O
    inesperado no meio de uma resposta.
    """
    return async_sessionmaker(engine, expire_on_commit=False)
