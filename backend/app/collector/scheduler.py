"""Varredura diária e disparo manual da coleta.

Uma regra domina o módulo: **duas varreduras nunca correm juntas** (R7.5). Elas
compartilham o mesmo orçamento de ritmo, e uma sobreposta na outra dobraria a
taxa de requisições contra lojas que declaram 360 segundos entre pedidos — o
caminho curto para o bloqueio que o projeto inteiro evita.

A varredura recusada também vira linha em ``collection_run``, com estado
``skipped``. Uma recusa que só existisse no log seria invisível na tela de
execuções, e "por que não coletou ontem?" ficaria sem resposta.
"""

from dataclasses import dataclass

import structlog
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.cron import CronTrigger
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.collector.queue import (
    PRIORIDADE_DIARIA,
    PRIORIDADE_IMEDIATA,
    FalhaAoEnfileirar,
    enfileirar,
)
from app.db.consultas import referencia_da_impressao
from app.db.models import CollectionRun, WishlistItem, agora_utc
from app.services.erros import ImpressaoDesconhecida
from app.sources.base import Capability, GameCode
from app.sources.registry import RegistroDeFontes

logger = structlog.get_logger(__name__)

HORA_DA_VARREDURA = 3
GATILHO_AGENDADO = "scheduled"
GATILHO_MANUAL = "manual"


class ForaDaLista(ValueError):
    """Pediram coleta de uma impressão que não está sendo acompanhada."""


@dataclass(frozen=True, slots=True)
class ResumoDaVarredura:
    run_id: int
    enfileiradas: int
    skipped: bool = False
    # O identificador da execução que barrou esta — o segundo id do log.
    blocked_by: int | None = None


class Agendador:
    """Abre execuções de coleta e enfileira o que elas devem visitar."""

    def __init__(
        self,
        registro: RegistroDeFontes,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        hora: int = HORA_DA_VARREDURA,
    ) -> None:
        self._registro = registro
        self._fabrica = fabrica_de_sessoes
        self._hora = hora
        self._scheduler: AsyncIOScheduler | None = None

    async def varrer(
        self,
        *,
        trigger: str = GATILHO_AGENDADO,
        print_id: int | None = None,
    ) -> ResumoDaVarredura:
        """Abre uma execução e enfileira a lista de desejos.

        Recusa se já houver execução em andamento. A prioridade acompanha o
        gatilho: o pedido manual do usuário passa à frente da varredura noturna.
        """
        em_andamento = await self._execucao_em_andamento()

        async with self._fabrica() as sessao:
            execucao = CollectionRun(
                trigger=trigger,
                status="skipped" if em_andamento is not None else "running",
                finished_at=agora_utc() if em_andamento is not None else None,
            )
            sessao.add(execucao)
            await sessao.commit()
            id_da_execucao = execucao.id

        if em_andamento is not None:
            logger.warning(
                "varredura_ignorada",
                run_id=id_da_execucao,
                em_andamento=em_andamento,
                motivo="ha uma execucao de coleta em andamento",
            )
            return ResumoDaVarredura(
                run_id=id_da_execucao,
                enfileiradas=0,
                skipped=True,
                blocked_by=em_andamento,
            )

        alvos = await self._alvos(print_id)
        prioridade = (
            PRIORIDADE_IMEDIATA if trigger == GATILHO_MANUAL else PRIORIDADE_DIARIA
        )

        total = 0
        for alvo in alvos:
            total += len(
                await self._enfileirar_um(alvo, prioridade, id_da_execucao)
            )

        if total == 0:
            # Sem tarefa alguma, ninguém fecharia esta execução — e uma execução
            # eternamente aberta bloquearia todas as próximas.
            await self._encerrar_execucao(id_da_execucao)

        logger.info(
            "varredura_aberta",
            run_id=id_da_execucao,
            trigger=trigger,
            impressoes=len(alvos),
            tarefas=total,
        )
        return ResumoDaVarredura(run_id=id_da_execucao, enfileiradas=total)

    def iniciar(self) -> None:
        """Registra o cron das 03:00 no laço de eventos corrente."""
        if self._scheduler is not None:
            return

        self._scheduler = AsyncIOScheduler()
        self._scheduler.add_job(
            self._trabalho_diario,
            CronTrigger(hour=self._hora, minute=0),
            id="varredura_diaria",
            # A varredura perdida não se acumula: a R7.5 recusaria a segunda de
            # qualquer forma, e disparar duas seguidas só gastaria orçamento.
            coalesce=True,
            max_instances=1,
        )
        self._scheduler.start()
        logger.info("agendador_iniciado", hora=self._hora)

    def trabalhos(self) -> list:
        """Os trabalhos registrados. Vazio antes de ``iniciar``."""
        if self._scheduler is None:
            return []
        return list(self._scheduler.get_jobs())

    async def encerrar(self) -> None:
        if self._scheduler is None:
            return
        self._scheduler.shutdown(wait=False)
        self._scheduler = None
        logger.info("agendador_encerrado")

    async def _trabalho_diario(self) -> None:
        try:
            await self.varrer(trigger=GATILHO_AGENDADO)
        except Exception as erro:
            # Um erro que escapasse daqui derrubaria o trabalho no APScheduler e
            # a coleta pararia em silêncio até o próximo reinício.
            logger.error("varredura_diaria_falhou", motivo=str(erro))

    async def _execucao_em_andamento(self) -> int | None:
        async with self._fabrica() as sessao:
            consulta = (
                select(CollectionRun.id)
                .where(CollectionRun.status == "running")
                .order_by(CollectionRun.id)
                .limit(1)
            )
            return (await sessao.execute(consulta)).scalar_one_or_none()

    async def _alvos(self, print_id: int | None) -> list[int]:
        """As impressões a coletar: as da lista de desejos, e só elas (R7.6)."""
        async with self._fabrica() as sessao:
            consulta = select(WishlistItem.print_id).order_by(WishlistItem.print_id)
            if print_id is not None:
                consulta = consulta.where(WishlistItem.print_id == print_id)
            acompanhadas = list((await sessao.execute(consulta)).scalars().all())

        if print_id is not None and not acompanhadas:
            raise ForaDaLista(
                f"a impressão {print_id} não está na lista de desejos"
            )
        return acompanhadas

    async def _enfileirar_um(
        self, print_id: int, prioridade: int, run_id: int
    ) -> list[str]:
        try:
            resolvida = await referencia_da_impressao(self._fabrica, print_id)
        except ImpressaoDesconhecida as erro:
            logger.error("alvo_de_coleta_sumiu", print_id=print_id, motivo=str(erro))
            return []

        codigos = self._fontes_de_preco(resolvida.game)
        if not codigos:
            logger.warning(
                "sem_fonte_de_preco_para_o_jogo",
                print_id=print_id,
                game=resolvida.game.value,
            )
            return []

        try:
            return await enfileirar(
                self._fabrica,
                print_id=print_id,
                codigos=codigos,
                priority=prioridade,
                run_id=run_id,
            )
        except FalhaAoEnfileirar as erro:
            # Uma carta que não entrou na fila não pode levar as outras junto.
            logger.error(
                "falha_ao_enfileirar_na_varredura",
                print_id=print_id,
                run_id=run_id,
                motivo=str(erro),
            )
            return []

    def _fontes_de_preco(self, jogo: GameCode) -> list[str]:
        return [
            fonte.code for fonte in self._registro.for_game(jogo, Capability.PRICES)
        ]

    async def _encerrar_execucao(self, run_id: int) -> None:
        from sqlalchemy import update

        async with self._fabrica() as sessao:
            await sessao.execute(
                update(CollectionRun)
                .where(CollectionRun.id == run_id)
                .values(status="done", finished_at=agora_utc())
            )
            await sessao.commit()
