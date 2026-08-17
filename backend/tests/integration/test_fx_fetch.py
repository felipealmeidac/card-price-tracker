"""Testes da busca e do cache de taxas de câmbio.

Uma requisição traz os dois pares, e o resultado vale por 24 h. A regra que mais
importa aqui é a do fracasso: quando a fonte não responde, a linha antiga
permanece. Uma taxa velha marcada como velha vale mais que nenhuma taxa.
"""

from datetime import datetime, timedelta
from decimal import Decimal

import httpx
import respx
from sqlalchemy import select

INICIO = datetime(2026, 8, 17, 3, 0, 0)
URL_COTACOES = "https://economia.awesomeapi.com.br/last/USD-BRL,EUR-BRL"
ROBOTS_LIBERA_TUDO = "User-agent: *\nAllow: /\n"

RESPOSTA = {
    "USDBRL": {
        "code": "USD",
        "codein": "BRL",
        "bid": "5.2131",
        "ask": "5.2149",
        "create_date": "2026-08-17 10:00:25",
    },
    "EURBRL": {
        "code": "EUR",
        "codein": "BRL",
        "bid": "6.0429",
        "ask": "6.0449",
        "create_date": "2026-08-17 10:00:00",
    },
}


class RelogioFalso:
    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio

    def agora(self) -> datetime:
        return self.momento

    async def dormir(self, segundos: float) -> None:
        self.momento += timedelta(seconds=segundos)


async def _montar(sessao, fabrica_de_sessoes):
    from app.config import Settings
    from app.db.seed import semear
    from app.http.client import ClienteHttp
    from app.http.rate_limiter import LimitadorDeRitmo
    from app.http.robots import PortaoRobots
    from app.services.fx import ServicoDeCambio

    async def buscar_robots(url: str) -> str:
        return ROBOTS_LIBERA_TUDO

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    relogio = RelogioFalso(INICIO)
    cliente = ClienteHttp(
        configuracoes,
        LimitadorDeRitmo(
            fabrica_de_sessoes,
            configuracoes,
            agora=relogio.agora,
            dormir=relogio.dormir,
        ),
        PortaoRobots(configuracoes, buscar=buscar_robots, agora=relogio.agora),
        fabrica_de_sessoes,
        agora=relogio.agora,
        dormir=relogio.dormir,
    )
    servico = ServicoDeCambio(
        cliente, fabrica_de_sessoes, configuracoes, agora=relogio.agora
    )
    return servico, cliente, relogio


async def test_primeira_chamada_busca_e_persiste_os_dois_pares(
    sessao, fabrica_de_sessoes
) -> None:
    from app.db.models import FxRate

    servico, cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_COTACOES).mock(
            return_value=httpx.Response(200, json=RESPOSTA)
        )
        taxa = await servico.taxa_para_brl("USD")

        assert rota.call_count == 1

    assert taxa is not None
    assert taxa.rate == Decimal("5.2131")
    assert taxa.stale is False

    await sessao.rollback()
    linhas = (await sessao.execute(select(FxRate))).scalars().all()
    # Uma requisição, dois pares gravados.
    assert {linha.base for linha in linhas} == {"USD", "EUR"}
    await cliente.aclose()


async def test_segunda_chamada_dentro_de_24h_nao_faz_requisicao(
    sessao, fabrica_de_sessoes
) -> None:
    servico, cliente, relogio = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_COTACOES).mock(
            return_value=httpx.Response(200, json=RESPOSTA)
        )
        await servico.taxa_para_brl("USD")
        relogio.momento = INICIO + timedelta(hours=23, minutes=59)
        await servico.taxa_para_brl("EUR")

        assert rota.call_count == 1

    await cliente.aclose()


async def test_expiracao_dispara_nova_busca(sessao, fabrica_de_sessoes) -> None:
    servico, cliente, relogio = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_COTACOES).mock(
            return_value=httpx.Response(200, json=RESPOSTA)
        )
        await servico.taxa_para_brl("USD")
        relogio.momento = INICIO + timedelta(hours=24, seconds=1)
        await servico.taxa_para_brl("USD")

        assert rota.call_count == 2

    await cliente.aclose()


async def test_falha_na_busca_preserva_a_linha_e_marca_como_velha(
    sessao, fabrica_de_sessoes
) -> None:
    """R4.5: taxa velha marcada como velha vale mais que nenhuma taxa."""
    from app.db.models import FxRate

    servico, cliente, relogio = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(URL_COTACOES).mock(return_value=httpx.Response(200, json=RESPOSTA))
        await servico.taxa_para_brl("USD")

    relogio.momento = INICIO + timedelta(hours=30)

    with respx.mock:
        respx.get(URL_COTACOES).mock(return_value=httpx.Response(503))
        taxa = await servico.taxa_para_brl("USD")

    assert taxa is not None
    assert taxa.rate == Decimal("5.2131")
    assert taxa.stale is True

    await sessao.rollback()
    linhas = (await sessao.execute(select(FxRate))).scalars().all()
    assert len(linhas) == 2, "a linha antiga não pode ser apagada"
    await cliente.aclose()


async def test_sem_cache_e_com_falha_devolve_none(
    sessao, fabrica_de_sessoes
) -> None:
    """R4.4: sem taxa alguma, o chamador precisa saber para omitir a coluna."""
    servico, cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(URL_COTACOES).mock(return_value=httpx.Response(503))
        taxa = await servico.taxa_para_brl("USD")

    assert taxa is None
    await cliente.aclose()
