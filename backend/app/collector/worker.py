"""Trabalhador da fila: drena as tarefas e grava pontos de preço.

**Este módulo não adquire o slot do limitador de ritmo, e isso é deliberado.**
Quem adquire é o cliente HTTP, a cada tentativa. A trava do balde é um
``asyncio.Lock`` comum, que não é reentrante: tomá-la aqui e de novo lá dentro,
na mesma task, travaria o coletor para sempre — sem erro, sem log, apenas parado
na primeira carta. O ritmo tem um dono só, e é o cliente.

Falha não aborta o laço. Uma loja fora do ar vira uma tentativa registrada e a
próxima tarefa segue (R7.3). Três tentativas encerram o assunto: insistir para
sempre contra uma loja quebrada é precisamente o que transforma um erro
temporário num bloqueio permanente.
"""

import asyncio
from collections.abc import Awaitable, Callable, Sequence

import structlog
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.collector.queue import ESTADOS_ATIVOS, TarefaPendente, proxima_pendente
from app.db.consultas import referencia_da_impressao
from app.db.models import CollectionRun, CollectionTask, Market, WishlistItem, agora_utc
from app.services.erros import ImpressaoDesconhecida
from app.services.precos import Cambio, converter, gravar
from app.sources.base import QuoteRecord
from app.sources.registry import RegistroDeFontes, UnknownSource

logger = structlog.get_logger(__name__)

TENTATIVAS_MAXIMAS = 3
INTERVALO_OCIOSO_SEGUNDOS = 5.0
# Trava de segurança do laço: uma tarefa que volte para "pending" a cada rodada
# é limitada por TENTATIVAS_MAXIMAS, mas o limite protege contra um estado
# inesperado virar laço infinito.
LIMITE_POR_DRENAGEM = 500


class Trabalhador:
    """Consome a fila de coleta, uma tarefa por vez."""

    def __init__(
        self,
        registro: RegistroDeFontes,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        cambio: Cambio,
        dormir: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._registro = registro
        self._fabrica = fabrica_de_sessoes
        self._cambio = cambio
        self._dormir = dormir

    async def processar_uma(self) -> bool:
        """Executa a próxima tarefa. Devolve False quando a fila está vazia."""
        tarefa = await proxima_pendente(self._fabrica)
        if tarefa is None:
            return False

        await self._mudar_estado(tarefa.id, "running")

        if not await self._acompanhada(tarefa.print_id):
            # R7.6: removida da lista entre o enfileiramento e agora. Coletar
            # assim mesmo gastaria uma requisição contra uma carta que o usuário
            # já disse não querer acompanhar.
            await self._mudar_estado(tarefa.id, "skipped")
            logger.info(
                "coleta_dispensada_fora_da_lista",
                print_id=tarefa.print_id,
                provider=tarefa.provider_code,
            )
            await self._fechar_execucao(tarefa.run_id)
            return True

        try:
            fonte = self._registro.get(tarefa.provider_code)
        except UnknownSource as erro:
            # Sem integração no código, tentar de novo não muda nada.
            await self._desistir(tarefa, str(erro))
            await self._fechar_execucao(tarefa.run_id)
            return True

        try:
            resolvida = await referencia_da_impressao(self._fabrica, tarefa.print_id)
            cotacoes = await fonte.fetch_prices(resolvida.ref)
        except ImpressaoDesconhecida as erro:
            await self._desistir(tarefa, str(erro))
            await self._fechar_execucao(tarefa.run_id)
            return True
        except Exception as erro:
            await self._registrar_tentativa(tarefa, str(erro) or type(erro).__name__)
            await self._fechar_execucao(tarefa.run_id)
            return True

        gravadas = await self._gravar_todas(tarefa, cotacoes)
        await self._mudar_estado(tarefa.id, "done")
        await self._contabilizar(tarefa.run_id, gravadas)
        await self._fechar_execucao(tarefa.run_id)

        logger.info(
            "coleta_concluida",
            print_id=tarefa.print_id,
            provider=tarefa.provider_code,
            pontos=gravadas,
            run_id=tarefa.run_id,
        )
        return True

    async def drenar(self, limite: int = LIMITE_POR_DRENAGEM) -> int:
        """Processa até a fila esvaziar. Devolve quantas tarefas foram tocadas."""
        processadas = 0
        while processadas < limite:
            if not await self.processar_uma():
                return processadas
            processadas += 1

        logger.warning("limite_de_drenagem_atingido", limite=limite)
        return processadas

    async def executar_para_sempre(self) -> None:
        """Laço de vida do coletor: drena, dorme, repete."""
        logger.info("trabalhador_iniciado", ocioso_s=INTERVALO_OCIOSO_SEGUNDOS)
        try:
            while True:
                try:
                    await self.drenar()
                except Exception as erro:
                    # O laço é o coletor inteiro: derrubá-lo por uma falha
                    # inesperada pararia toda a coleta até o próximo reinício.
                    logger.error("drenagem_falhou", motivo=str(erro))
                await self._dormir(INTERVALO_OCIOSO_SEGUNDOS)
        except asyncio.CancelledError:
            logger.info("trabalhador_encerrado")
            raise

    async def _acompanhada(self, print_id: int) -> bool:
        async with self._fabrica() as sessao:
            linha = (
                await sessao.execute(
                    select(WishlistItem.id).where(WishlistItem.print_id == print_id)
                )
            ).first()
        return linha is not None

    async def _mudar_estado(self, tarefa_id: int, estado: str) -> None:
        async with self._fabrica() as sessao:
            await sessao.execute(
                update(CollectionTask)
                .where(CollectionTask.id == tarefa_id)
                .values(status=estado)
            )
            await sessao.commit()

    async def _desistir(self, tarefa: TarefaPendente, motivo: str) -> None:
        """Encerra a tarefa sem retentativa — o erro não é transitório."""
        async with self._fabrica() as sessao:
            await sessao.execute(
                update(CollectionTask)
                .where(CollectionTask.id == tarefa.id)
                .values(
                    status="failed",
                    attempts=TENTATIVAS_MAXIMAS,
                    last_error=motivo,
                )
            )
            await sessao.commit()

        logger.warning(
            "coleta_abandonada",
            print_id=tarefa.print_id,
            provider=tarefa.provider_code,
            motivo=motivo,
        )

    async def _registrar_tentativa(self, tarefa: TarefaPendente, motivo: str) -> None:
        """Conta a tentativa e devolve a tarefa à fila, ou desiste na terceira."""
        tentativas = tarefa.attempts + 1
        esgotou = tentativas >= TENTATIVAS_MAXIMAS

        async with self._fabrica() as sessao:
            await sessao.execute(
                update(CollectionTask)
                .where(CollectionTask.id == tarefa.id)
                .values(
                    status="failed" if esgotou else "pending",
                    attempts=tentativas,
                    last_error=motivo,
                    # Vai para o fim da sua faixa de prioridade. Sem isto, a
                    # tarefa que acabou de falhar seria escolhida outra vez
                    # imediatamente e mataria a fila de fome.
                    requested_at=agora_utc(),
                )
            )
            await sessao.commit()

        logger.warning(
            "coleta_falhou",
            print_id=tarefa.print_id,
            provider=tarefa.provider_code,
            tentativa=tentativas,
            motivo=motivo,
            desistiu=esgotou,
        )

    async def _gravar_todas(
        self, tarefa: TarefaPendente, cotacoes: Sequence[QuoteRecord]
    ) -> int:
        if not cotacoes:
            return 0

        codigos = {c.market_code for c in cotacoes}
        async with self._fabrica() as sessao:
            linhas = (
                await sessao.execute(
                    select(Market.code, Market.id).where(Market.code.in_(codigos))
                )
            ).all()
        por_codigo = {codigo: id_ for codigo, id_ in linhas}

        instante = agora_utc()
        gravadas = 0
        for cotacao in cotacoes:
            market_id = por_codigo.get(cotacao.market_code)
            if market_id is None:
                # Uma cotação sem mercado cadastrado viraria um ponto órfão que
                # nenhuma tela consegue mostrar.
                logger.warning(
                    "mercado_desconhecido_na_cotacao",
                    provider=tarefa.provider_code,
                    market=cotacao.market_code,
                )
                continue

            convertida = await converter(
                self._cambio, cotacao, market_id=market_id, instante=instante
            )
            if await gravar(self._fabrica, tarefa.print_id, convertida):
                gravadas += 1

        return gravadas

    async def _contabilizar(self, run_id: int | None, pontos: int) -> None:
        if run_id is None or pontos == 0:
            return
        async with self._fabrica() as sessao:
            await sessao.execute(
                update(CollectionRun)
                .where(CollectionRun.id == run_id)
                .values(points_recorded=CollectionRun.points_recorded + pontos)
            )
            await sessao.commit()

    async def _fechar_execucao(self, run_id: int | None) -> None:
        """Fecha a execução quando ela não tem mais tarefa ativa.

        É o que permite à varredura seguinte rodar: uma execução que ficasse
        eternamente "running" bloquearia todas as próximas pela regra da R7.5.
        """
        if run_id is None:
            return

        async with self._fabrica() as sessao:
            restantes = await sessao.scalar(
                select(func.count())
                .select_from(CollectionTask)
                .where(
                    CollectionTask.run_id == run_id,
                    CollectionTask.status.in_(ESTADOS_ATIVOS),
                )
            )
            if restantes:
                return

            await sessao.execute(
                update(CollectionRun)
                .where(CollectionRun.id == run_id, CollectionRun.status == "running")
                .values(status="done", finished_at=agora_utc())
            )
            await sessao.commit()

        logger.info("execucao_de_coleta_encerrada", run_id=run_id)
