"""Testes do cliente HTTP compartilhado.

Cobrem os dois portões (robots e ritmo), a política de retentativa e o
tratamento de bloqueio. O relógio e o sono são injetados para que nenhum teste
espere de verdade — inclusive o de timeout, que verifica a configuração em vez
de gastar 15 segundos provando que 15 segundos passam.
"""

from datetime import datetime, timedelta

import httpx
import pytest
import respx
from sqlalchemy import select

INICIO = datetime(2026, 8, 17, 3, 0, 0)
URL_SCRYFALL = "https://api.scryfall.com/cards/search"
ROBOTS_LIBERA_TUDO = "User-agent: *\nAllow: /\n"
ROBOTS_PROIBE_TUDO = "User-agent: *\nDisallow: /\n"


class RelogioFalso:
    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio
        self.esperas: list[float] = []

    def agora(self) -> datetime:
        return self.momento

    async def dormir(self, segundos: float) -> None:
        self.esperas.append(segundos)
        self.momento += timedelta(seconds=segundos)


async def _buscador(corpo: str):
    async def buscar(url: str) -> str:
        return corpo

    return buscar


async def _montar(sessao, fabrica_de_sessoes, corpo_robots=ROBOTS_LIBERA_TUDO):
    from app.config import Settings
    from app.db.seed import semear
    from app.http.client import ClienteHttp
    from app.http.rate_limiter import LimitadorDeRitmo
    from app.http.robots import PortaoRobots

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    relogio = RelogioFalso(INICIO)
    limitador = LimitadorDeRitmo(
        fabrica_de_sessoes, configuracoes, agora=relogio.agora, dormir=relogio.dormir
    )
    portao = PortaoRobots(
        configuracoes, buscar=await _buscador(corpo_robots), agora=relogio.agora
    )
    cliente = ClienteHttp(
        configuracoes,
        limitador,
        portao,
        fabrica_de_sessoes,
        agora=relogio.agora,
        dormir=relogio.dormir,
    )
    return cliente, relogio


async def test_sucesso_devolve_a_resposta(sessao, fabrica_de_sessoes) -> None:
    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(URL_SCRYFALL).mock(
            return_value=httpx.Response(200, json={"data": []})
        )
        resposta = await cliente.get("scryfall", URL_SCRYFALL)

    assert resposta.status_code == 200
    await cliente.aclose()


async def test_erro_5xx_tenta_quatro_vezes_e_falha(
    sessao, fabrica_de_sessoes
) -> None:
    """R5.9: a requisição inicial mais três retentativas."""
    from app.http.client import FalhaDeRequisicao

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(503))
        with pytest.raises(FalhaDeRequisicao):
            await cliente.get("scryfall", URL_SCRYFALL)
        assert rota.call_count == 4

    await cliente.aclose()


async def test_timeout_e_retentado_como_falha_transitoria(
    sessao, fabrica_de_sessoes
) -> None:
    from app.http.client import FalhaDeRequisicao

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(side_effect=httpx.ReadTimeout("estourou"))
        with pytest.raises(FalhaDeRequisicao):
            await cliente.get("scryfall", URL_SCRYFALL)
        assert rota.call_count == 4

    await cliente.aclose()


async def test_backoff_cresce_exponencialmente(sessao, fabrica_de_sessoes) -> None:
    from app.http.client import FalhaDeRequisicao

    cliente, relogio = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(500))
        with pytest.raises(FalhaDeRequisicao):
            await cliente.get("scryfall", URL_SCRYFALL)

    # Três esperas de backoff entre as quatro tentativas.
    esperas_de_backoff = [e for e in relogio.esperas if e in (1.0, 2.0, 4.0)]
    assert esperas_de_backoff == [1.0, 2.0, 4.0]
    await cliente.aclose()


@pytest.mark.parametrize("status", [403, 429])
async def test_bloqueio_desabilita_a_fonte_sem_retentar(
    sessao, fabrica_de_sessoes, status: int
) -> None:
    """Um bloqueio é recusa declarada. Insistir é o que o torna permanente."""
    from app.db.models import Provider
    from app.http.client import FonteBloqueada

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(status))
        with pytest.raises(FonteBloqueada):
            await cliente.get("scryfall", URL_SCRYFALL)
        assert rota.call_count == 1

    await sessao.rollback()
    linha = (
        await sessao.execute(select(Provider).where(Provider.code == "scryfall"))
    ).scalar_one()
    assert linha.disabled_until == INICIO + timedelta(hours=24)
    await cliente.aclose()


async def test_fonte_bloqueada_nao_e_consultada_de_novo(
    sessao, fabrica_de_sessoes
) -> None:
    """O bloqueio precisa valer nas chamadas seguintes, não só na que o causou."""
    from app.http.client import FonteBloqueada

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(403))
        with pytest.raises(FonteBloqueada):
            await cliente.get("scryfall", URL_SCRYFALL)
        with pytest.raises(FonteBloqueada):
            await cliente.get("scryfall", URL_SCRYFALL)
        # A segunda chamada nem chega a sair.
        assert rota.call_count == 1

    await cliente.aclose()


async def test_caminho_proibido_nao_dispara_requisicao(
    sessao, fabrica_de_sessoes
) -> None:
    """O portão de robots barra antes de qualquer byte sair."""
    from app.http.client import RobotsDisallowed

    cliente, _ = await _montar(
        sessao, fabrica_de_sessoes, corpo_robots=ROBOTS_PROIBE_TUDO
    )

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(200))
        with pytest.raises(RobotsDisallowed):
            await cliente.get("scryfall", URL_SCRYFALL)
        assert rota.call_count == 0

    await cliente.aclose()


async def test_user_agent_presente_e_constante_entre_tentativas(
    sessao, fabrica_de_sessoes
) -> None:
    """R5.12: nunca alteramos a identidade, nem quando as coisas dão errado."""
    from app.http import USER_AGENT
    from app.http.client import FalhaDeRequisicao

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    with respx.mock:
        rota = respx.get(URL_SCRYFALL).mock(return_value=httpx.Response(500))
        with pytest.raises(FalhaDeRequisicao):
            await cliente.get("scryfall", URL_SCRYFALL)

        agentes = {chamada.request.headers["user-agent"] for chamada in rota.calls}

    assert agentes == {USER_AGENT}
    await cliente.aclose()


async def test_timeout_configurado_em_quinze_segundos(
    sessao, fabrica_de_sessoes
) -> None:
    """Verifica a configuração — provar 15 s passando levaria 15 s."""
    from app.http.client import TIMEOUT_SEGUNDOS

    cliente, _ = await _montar(sessao, fabrica_de_sessoes)

    limites = cliente.timeout
    assert limites.connect == TIMEOUT_SEGUNDOS
    assert limites.read == TIMEOUT_SEGUNDOS
    assert limites.write == TIMEOUT_SEGUNDOS
    assert limites.pool == TIMEOUT_SEGUNDOS
    assert TIMEOUT_SEGUNDOS == 15.0
    await cliente.aclose()


async def test_ritmo_e_respeitado_a_cada_tentativa(
    sessao, fabrica_de_sessoes
) -> None:
    """Retentar não pode furar a fila: cada tentativa passa pelo limitador.

    Sem isso, um erro transitório numa loja Liga viraria quatro requisições em
    poucos segundos contra um Crawl-delay declarado de 360.
    """
    from app.http.client import FalhaDeRequisicao

    cliente, relogio = await _montar(sessao, fabrica_de_sessoes)
    url_liga = "https://www.ligamagic.com.br/?view=cards/card&card=Bolt"

    with respx.mock:
        respx.get(url_liga).mock(return_value=httpx.Response(500))
        with pytest.raises(FalhaDeRequisicao):
            await cliente.get("ligamagic", url_liga)

    esperas_de_ritmo = [e for e in relogio.esperas if e > 100]
    assert len(esperas_de_ritmo) == 3
    await cliente.aclose()
