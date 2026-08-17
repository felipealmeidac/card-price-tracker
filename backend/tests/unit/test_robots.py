"""Testes do portão de robots.txt.

O robots.txt usado aqui é o real da plataforma Liga, reduzido às linhas que
importam. Foi lido do site durante o desenho e é o motivo de as três lojas serem
classificadas como só-coleta.
"""

from datetime import datetime, timedelta

import pytest

INICIO = datetime(2026, 8, 17, 3, 0, 0)

ROBOTS_LIGA = """User-agent: CloudflareBrowserRenderingCrawler
Disallow: /

User-agent: *
Crawl-delay: 360
Disallow: /index.php
Disallow: /*?view=cards/pricehistory
Disallow: /*?view=prod/pricehistory
"""

URL_HISTORICO = "https://www.ligamagic.com.br/?view=cards/pricehistory&card=Bolt"
URL_CARTA = "https://www.ligamagic.com.br/?view=cards/card&card=Bolt"


class BuscadorFalso:
    """Devolve sempre o mesmo corpo — ou None, simulando falha de rede."""

    def __init__(self, corpo: str | None) -> None:
        self.corpo = corpo
        self.chamadas: list[str] = []

    async def __call__(self, url: str) -> str | None:
        self.chamadas.append(url)
        return self.corpo


class RelogioFalso:
    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio

    def __call__(self) -> datetime:
        return self.momento


def _portao(corpo: str | None, relogio: RelogioFalso | None = None):
    from app.config import Settings
    from app.http.robots import PortaoRobots

    buscador = BuscadorFalso(corpo)
    portao = PortaoRobots(
        Settings(),
        buscar=buscador,
        agora=relogio or RelogioFalso(INICIO),
    )
    return portao, buscador


async def test_caminho_proibido_e_negado() -> None:
    """A Liga proíbe o histórico de preços dela. Nós construímos o nosso."""
    portao, _ = _portao(ROBOTS_LIGA)

    assert await portao.is_allowed(URL_HISTORICO, "ligamagic") is False


async def test_caminho_permitido_e_liberado() -> None:
    """A página da carta em si não é proibida — só o histórico é."""
    portao, _ = _portao(ROBOTS_LIGA)

    assert await portao.is_allowed(URL_CARTA, "ligamagic") is True


async def test_segunda_consulta_ao_mesmo_host_usa_o_cache() -> None:
    portao, buscador = _portao(ROBOTS_LIGA)

    await portao.is_allowed(URL_CARTA, "ligamagic")
    await portao.is_allowed(URL_HISTORICO, "ligamagic")

    assert len(buscador.chamadas) == 1


async def test_cache_expira_depois_de_24_horas() -> None:
    relogio = RelogioFalso(INICIO)
    portao, buscador = _portao(ROBOTS_LIGA, relogio)

    await portao.is_allowed(URL_CARTA, "ligamagic")
    relogio.momento = INICIO + timedelta(hours=24, seconds=1)
    await portao.is_allowed(URL_CARTA, "ligamagic")

    assert len(buscador.chamadas) == 2


async def test_falha_ao_buscar_nega_fonte_raspada() -> None:
    """Política desconhecida é tratada como proibição.

    Falhar fechado aqui é a diferença entre respeitar uma regra que não pudemos
    ler e atropelá-la alegando ignorância.
    """
    portao, _ = _portao(None)

    assert await portao.is_allowed(URL_CARTA, "ligamagic") is False


async def test_falha_ao_buscar_permite_api_documentada() -> None:
    """O Scryfall é API pública feita para uso programático.

    Bloquear a chamada porque o robots.txt não respondeu confundiria uma falha de
    rede com uma recusa.
    """
    portao, _ = _portao(None)

    permitido = await portao.is_allowed(
        "https://api.scryfall.com/cards/search?q=bolt", "scryfall"
    )
    assert permitido is True


async def test_crawl_delay_declarado_e_exposto() -> None:
    """Exposto para que divergência com a configuração possa ser detectada."""
    portao, _ = _portao(ROBOTS_LIGA)

    assert await portao.crawl_delay(URL_CARTA) == pytest.approx(360.0)


async def test_crawl_delay_ausente_retorna_none() -> None:
    portao, _ = _portao("User-agent: *\nAllow: /\n")

    assert await portao.crawl_delay("https://mypcards.com/produto/x") is None


async def test_robots_e_buscado_na_raiz_do_host() -> None:
    portao, buscador = _portao(ROBOTS_LIGA)

    await portao.is_allowed(URL_CARTA, "ligamagic")

    assert buscador.chamadas == ["https://www.ligamagic.com.br/robots.txt"]
