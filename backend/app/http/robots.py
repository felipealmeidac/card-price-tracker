"""Portão de robots.txt: a política do host aplicada em código, não por convenção.

Deixar isso como acordo entre humanos significa que, um dia, alguém adiciona uma
chamada nova e ninguém lembra da regra. Aqui a checagem está no caminho de toda
requisição, então esquecer é impossível.

Usa o ``urllib.robotparser`` da biblioteca padrão. Foi verificado empiricamente
que ele interpreta o curinga ``*`` — ``Disallow: /*?view=cards/pricehistory``
bloqueia de fato o histórico da plataforma Liga —, então nenhuma dependência
externa se justifica.
"""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import httpx
import structlog

from app.config import Settings
from app.db.models import agora_utc
from app.http import USER_AGENT

logger = structlog.get_logger(__name__)

TTL_CACHE_SEGUNDOS = 24 * 60 * 60
TIMEOUT_SEGUNDOS = 15.0


@dataclass(frozen=True)
class _EntradaDeCache:
    """``parser`` nulo significa que a política não pôde ser lida."""

    parser: RobotFileParser | None
    obtido_em: datetime


async def _buscar_com_httpx(url: str) -> str | None:
    """Busca o robots.txt. Devolve ``None`` quando a política é desconhecida.

    Ausência de arquivo (404/410) não é desconhecimento: pela própria norma
    significa "sem restrições", e devolvemos um corpo vazio. Já erro de rede, 403
    ou 5xx deixam a política de fato ignorada.
    """
    try:
        async with httpx.AsyncClient(
            timeout=TIMEOUT_SEGUNDOS,
            headers={"User-Agent": USER_AGENT},
            follow_redirects=True,
        ) as cliente:
            resposta = await cliente.get(url)
    except httpx.HTTPError as erro:
        logger.warning("robots_falha_de_rede", url=url, motivo=str(erro))
        return None

    if resposta.status_code in (404, 410):
        return ""
    if resposta.status_code >= 400:
        logger.warning("robots_resposta_de_erro", url=url, status=resposta.status_code)
        return None
    return resposta.text


class PortaoRobots:
    """Responde se uma URL pode ser buscada, segundo o robots.txt do host."""

    def __init__(
        self,
        configuracoes: Settings,
        buscar: Callable[[str], Awaitable[str | None]] | None = None,
        agora: Callable[[], datetime] = agora_utc,
    ) -> None:
        self._configuracoes = configuracoes
        self._buscar = buscar or _buscar_com_httpx
        self._agora = agora
        self._cache: dict[str, _EntradaDeCache] = {}

    @staticmethod
    def _endereco_do_robots(url: str) -> tuple[str, str]:
        partes = urlsplit(url)
        return partes.netloc, f"{partes.scheme}://{partes.netloc}/robots.txt"

    async def _entrada_do_host(self, url: str) -> _EntradaDeCache:
        host, endereco = self._endereco_do_robots(url)
        agora = self._agora()

        cacheada = self._cache.get(host)
        if cacheada is not None:
            idade = (agora - cacheada.obtido_em).total_seconds()
            if idade < TTL_CACHE_SEGUNDOS:
                return cacheada

        corpo = await self._buscar(endereco)
        if corpo is None:
            entrada = _EntradaDeCache(parser=None, obtido_em=agora)
        else:
            parser = RobotFileParser()
            parser.parse(corpo.splitlines())
            entrada = _EntradaDeCache(parser=parser, obtido_em=agora)

        self._cache[host] = entrada
        return entrada

    async def is_allowed(self, url: str, codigo_do_provedor: str) -> bool:
        """Permite a URL? Política ilegível fecha para raspagem, abre para API.

        A assimetria é deliberada. Numa vitrine que raspamos, política
        desconhecida é tratada como proibição — respeitar uma regra que não
        conseguimos ler custa pouco. Já numa API pública e documentada, o
        robots.txt não é o canal de autorização, e barrar a chamada porque ele
        não respondeu confundiria falha de rede com recusa.
        """
        entrada = await self._entrada_do_host(url)
        if entrada.parser is not None:
            return entrada.parser.can_fetch(USER_AGENT, url)

        ajustes = self._configuracoes.providers.get(codigo_do_provedor)
        permitido = bool(ajustes and ajustes.official_api)
        logger.warning(
            "politica_de_robots_desconhecida",
            provider=codigo_do_provedor,
            url=url,
            permitido=permitido,
        )
        return permitido

    async def crawl_delay(self, url: str) -> float | None:
        """Crawl-delay declarado pelo host, para conferir contra a configuração.

        Uma divergência aqui significa que a loja mudou de política e o nosso
        intervalo ficou desatualizado.
        """
        entrada = await self._entrada_do_host(url)
        if entrada.parser is None:
            return None
        declarado = entrada.parser.crawl_delay(USER_AGENT)
        return float(declarado) if declarado is not None else None
