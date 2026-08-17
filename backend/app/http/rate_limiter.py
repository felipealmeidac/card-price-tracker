"""Limitador de ritmo por balde, persistido entre reinícios.

Duas metades que precisam existir juntas:

**Trava em memória** serializa as requisições concorrentes do mesmo balde dentro
deste processo.

**Carimbo no banco** faz o ritmo sobreviver a um reinício. Um limitador só de
memória volta achando que nunca pediu nada e ataca a loja no instante seguinte a
um pedido feito segundos antes — que é como um bloqueio temporário vira
permanente.

O balde é derivado do provedor, e não recebido pronto: as três lojas Liga
compartilham o balde ``liga`` por serem a mesma plataforma, então uma requisição
ao LigaMagic precisa atrasar a próxima ao Liga Pokémon. Como cada provedor tem
sua própria linha, a leitura toma o **maior** ``last_request_at`` do balde e a
escrita carimba o provedor efetivamente chamado.
"""

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Provider, agora_utc

logger = structlog.get_logger(__name__)


class LimitadorDeRitmo:
    """Garante o intervalo mínimo entre requisições de um mesmo balde."""

    def __init__(
        self,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        configuracoes: Settings,
        agora: Callable[[], datetime] = agora_utc,
        dormir: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._fabrica = fabrica_de_sessoes
        self._configuracoes = configuracoes
        self._agora = agora
        self._dormir = dormir
        self._travas: dict[str, asyncio.Lock] = {}

    def _trava_do_balde(self, balde: str) -> asyncio.Lock:
        trava = self._travas.get(balde)
        if trava is None:
            trava = asyncio.Lock()
            self._travas[balde] = trava
        return trava

    def _codigos_do_balde(self, balde: str) -> list[str]:
        return [
            codigo
            for codigo, ajustes in self._configuracoes.providers.items()
            if ajustes.rate_bucket == balde
        ]

    async def _ultimo_pedido_do_balde(self, balde: str) -> datetime | None:
        codigos = self._codigos_do_balde(balde)
        async with self._fabrica() as sessao:
            consulta = select(func.max(Provider.last_request_at)).where(
                Provider.code.in_(codigos)
            )
            return (await sessao.execute(consulta)).scalar()

    async def _carimbar(self, codigo: str, instante: datetime) -> None:
        """Grava o carimbo em transação própria.

        Própria de propósito: se vivesse na transação de quem chamou, um rollback
        o apagaria e a retentativa dispararia na hora — justo no caminho de erro.
        """
        async with self._fabrica() as sessao:
            try:
                await sessao.execute(
                    update(Provider)
                    .where(Provider.code == codigo)
                    .values(last_request_at=instante)
                )
                await sessao.commit()
            except Exception as erro:
                await sessao.rollback()
                raise RuntimeError(
                    f"falha ao carimbar o ritmo do provedor {codigo}"
                ) from erro

    @asynccontextmanager
    async def slot(self, codigo_do_provedor: str) -> AsyncIterator[None]:
        """Espera a vez do provedor, carimba, e só então devolve o controle."""
        ajustes = self._configuracoes.providers.get(codigo_do_provedor)
        if ajustes is None:
            raise KeyError(f"provedor desconhecido: {codigo_do_provedor}")

        balde = ajustes.rate_bucket
        async with self._trava_do_balde(balde):
            # A sessão de leitura fecha antes de dormir: segurar uma conexão por
            # seis minutos desperdiçaria o pool e poderia travar o coletor.
            ultimo = await self._ultimo_pedido_do_balde(balde)
            instante = self._agora()

            if ultimo is not None:
                liberacao = ultimo + timedelta(seconds=ajustes.min_interval_seconds)
                espera = (liberacao - instante).total_seconds()
                if espera > 0:
                    logger.debug(
                        "aguardando_ritmo",
                        provider=codigo_do_provedor,
                        bucket=balde,
                        seconds=espera,
                    )
                    await self._dormir(espera)
                    instante = self._agora()

            # Carimba ANTES de devolver o controle: a requisição está prestes a
            # sair, e se o trabalho do chamador falhar o ritmo continua valendo.
            await self._carimbar(codigo_do_provedor, instante)
            yield
