"""Cliente HTTP compartilhado: identidade, ritmo, política e retentativa.

Todo tráfego de saída passa por aqui, e é isso que torna as regras confiáveis.
Se cada fonte montasse o próprio cliente, bastaria uma esquecer o portão de
robots ou o limitador para a política do projeto virar ficção.

Ordem dos portões, e o porquê dela:

1. **Quarentena** — se a fonte respondeu 403/429 recentemente, nem chegamos a
   consultar a política: ela já disse não.
2. **robots.txt** — barra antes de qualquer byte sair.
3. **Ritmo** — a cada tentativa, inclusive nas retentativas. Retentar por fora do
   limitador transformaria um erro transitório numa loja Liga em quatro
   requisições em segundos contra um Crawl-delay declarado de 360.
"""

import asyncio
import time
from collections.abc import Awaitable, Callable
from datetime import datetime, timedelta
from typing import Any

import httpx
import structlog
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import Provider, agora_utc
from app.http import USER_AGENT
from app.http.rate_limiter import LimitadorDeRitmo
from app.http.robots import PortaoRobots

logger = structlog.get_logger(__name__)

TIMEOUT_SEGUNDOS = 15.0
# Requisição inicial mais três retentativas (R5.9).
TENTATIVAS_MAXIMAS = 4
BACKOFF_INICIAL_SEGUNDOS = 1.0
DURACAO_DO_BLOQUEIO = timedelta(hours=24)
STATUS_DE_BLOQUEIO = frozenset({403, 429})


class ErroDeCliente(Exception):
    """Base das falhas deste módulo."""


class RobotsDisallowed(ErroDeCliente):
    """A política declarada pelo host proíbe este caminho."""


class FonteBloqueada(ErroDeCliente):
    """A fonte recusou o acesso e está em quarentena."""


class FalhaDeRequisicao(ErroDeCliente):
    """As tentativas se esgotaram sem resposta utilizável."""


class ClienteHttp:
    """Único ponto de saída HTTP da aplicação."""

    def __init__(
        self,
        configuracoes: Settings,
        limitador: LimitadorDeRitmo,
        portao: PortaoRobots,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        cliente: httpx.AsyncClient | None = None,
        agora: Callable[[], datetime] = agora_utc,
        dormir: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._configuracoes = configuracoes
        self._limitador = limitador
        self._portao = portao
        self._fabrica = fabrica_de_sessoes
        self._agora = agora
        self._dormir = dormir
        self._cliente = cliente or httpx.AsyncClient(
            timeout=httpx.Timeout(TIMEOUT_SEGUNDOS),
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        )

    @property
    def timeout(self) -> httpx.Timeout:
        return self._cliente.timeout

    async def aclose(self) -> None:
        await self._cliente.aclose()

    async def _quarentena_ate(self, codigo: str) -> datetime | None:
        async with self._fabrica() as sessao:
            consulta = select(Provider.disabled_until).where(Provider.code == codigo)
            return (await sessao.execute(consulta)).scalar_one_or_none()

    async def _colocar_em_quarentena(self, codigo: str, status: int) -> None:
        ate = self._agora() + DURACAO_DO_BLOQUEIO
        async with self._fabrica() as sessao:
            try:
                await sessao.execute(
                    update(Provider)
                    .where(Provider.code == codigo)
                    .values(disabled_until=ate)
                )
                await sessao.commit()
            except Exception as erro:
                await sessao.rollback()
                raise RuntimeError(
                    f"falha ao registrar a quarentena de {codigo}"
                ) from erro

        logger.warning(
            "fonte_colocada_em_quarentena",
            provider=codigo,
            status=status,
            ate=ate.isoformat(),
        )

    async def get(
        self, codigo_do_provedor: str, url: str, **kwargs: Any
    ) -> httpx.Response:
        """Executa um GET aplicando os três portões e a política de retentativa."""
        ate = await self._quarentena_ate(codigo_do_provedor)
        if ate is not None and ate > self._agora():
            raise FonteBloqueada(
                f"{codigo_do_provedor} em quarentena até {ate.isoformat()}"
            )

        if not await self._portao.is_allowed(url, codigo_do_provedor):
            raise RobotsDisallowed(
                f"robots.txt de {httpx.URL(url).host} proíbe {url}"
            )

        host = httpx.URL(url).host
        ultima_causa: Exception | None = None
        ultimo_status: int | None = None

        for tentativa in range(1, TENTATIVAS_MAXIMAS + 1):
            if tentativa > 1:
                await self._dormir(
                    BACKOFF_INICIAL_SEGUNDOS * 2 ** (tentativa - 2)
                )

            # O slot é adquirido por tentativa, não por chamada: a retentativa
            # também é uma requisição e também precisa respeitar o ritmo.
            async with self._limitador.slot(codigo_do_provedor):
                logger.info(
                    "requisicao_iniciada",
                    provider=codigo_do_provedor,
                    host=host,
                    tentativa=tentativa,
                )
                inicio = time.perf_counter()
                try:
                    resposta = await self._cliente.get(url, **kwargs)
                except httpx.TransportError as erro:
                    ultima_causa = erro
                    logger.warning(
                        "requisicao_falhou",
                        provider=codigo_do_provedor,
                        host=host,
                        tentativa=tentativa,
                        elapsed_ms=round((time.perf_counter() - inicio) * 1000, 1),
                        motivo=str(erro),
                    )
                    continue

                logger.info(
                    "requisicao_concluida",
                    provider=codigo_do_provedor,
                    host=host,
                    tentativa=tentativa,
                    status=resposta.status_code,
                    elapsed_ms=round((time.perf_counter() - inicio) * 1000, 1),
                )

                if resposta.status_code in STATUS_DE_BLOQUEIO:
                    # Sem retentativa e sem trocar de identidade: insistir é o
                    # que transforma bloqueio temporário em permanente.
                    await self._colocar_em_quarentena(
                        codigo_do_provedor, resposta.status_code
                    )
                    raise FonteBloqueada(
                        f"{codigo_do_provedor} respondeu {resposta.status_code}"
                    )

                if resposta.status_code >= 500:
                    ultimo_status = resposta.status_code
                    continue

                return resposta

        mensagem = (
            f"{TENTATIVAS_MAXIMAS} tentativas falharam para {url}"
            f" (provedor {codigo_do_provedor})"
        )
        if ultimo_status is not None:
            mensagem += f", último status {ultimo_status}"
        if ultima_causa is not None:
            raise FalhaDeRequisicao(mensagem) from ultima_causa
        raise FalhaDeRequisicao(mensagem)
