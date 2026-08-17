"""Aplicação FastAPI.

A montagem dos componentes vive em ``app.composicao``; aqui só se cria a
aplicação e se penduram as rotas.

Quando ``componentes`` é passado — o caso dos testes — a aplicação já nasce
pronta, sem depender do ciclo de vida ASGI. Isso importa porque o transporte
ASGI do httpx **não executa lifespan**, e um teste ficaria com o estado vazio.
Sem argumento, o ciclo de vida monta tudo a partir da configuração e desfaz no
encerramento.
"""

import asyncio
import contextlib
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.routes import cards, collect, ops, prices, wishlist
from app.composicao import Componentes
from app.config import Settings
from app.db.engine import criar_engine, criar_fabrica_de_sessoes
from app.logging import configurar_logs

PREFIXO = "/api"


def criar_app(componentes: Componentes | None = None) -> FastAPI:
    """Cria a aplicação. Passe ``componentes`` para injetar um grafo próprio."""
    # Precisa existir antes do ciclo de vida: o CORS é middleware, e middleware
    # se registra na construção da aplicação, não na partida dela.
    configuracoes = (
        componentes.configuracoes if componentes is not None else Settings()
    )

    @asynccontextmanager
    async def ciclo_de_vida(app: FastAPI) -> AsyncIterator[None]:
        if componentes is not None:
            # Já pendurado abaixo; o dono dos recursos é quem os injetou.
            yield
            return

        configurar_logs()
        engine = criar_engine(configuracoes.database_url)
        montados = Componentes.montar(
            configuracoes,
            criar_fabrica_de_sessoes(engine),
            engine=engine,
        )
        app.state.componentes = montados

        # O coletor vive dentro deste processo, por decisão de design: cron
        # em processo evita depender do Agendador de Tarefas do Windows e
        # mantém a aplicação portátil.
        montados.agendador.iniciar()
        laco = asyncio.create_task(montados.trabalhador.executar_para_sempre())
        try:
            yield
        finally:
            laco.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await laco
            await montados.encerrar()

    app = FastAPI(
        title="Card Price Tracker",
        summary="Comparação de preços de cartas de TCG",
        lifespan=ciclo_de_vida,
    )

    app.add_middleware(
        CORSMiddleware,
        allow_origins=configuracoes.cors_origins,
        # Nenhum cookie, nenhuma sessão: liberar credenciais só ampliaria a
        # superfície sem servir a nada que exista.
        allow_credentials=False,
        allow_methods=["GET", "POST", "DELETE"],
        allow_headers=["accept", "content-type"],
    )

    if componentes is not None:
        app.state.componentes = componentes

    app.include_router(cards.roteador, prefix=PREFIXO)
    app.include_router(ops.roteador, prefix=PREFIXO)
    app.include_router(prices.roteador, prefix=PREFIXO)
    app.include_router(wishlist.roteador, prefix=PREFIXO)
    app.include_router(collect.roteador, prefix=PREFIXO)
    return app
