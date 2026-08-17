"""Testes do limitador de ritmo.

O relógio e o sono são injetados. Assim os testes verificam **quanto** o
limitador decide esperar, em vez de cronometrar de verdade — determinístico,
instantâneo, e capaz de exercitar os 360 s reais das lojas Liga.
"""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import select

INICIO = datetime(2026, 8, 17, 3, 0, 0)
INTERVALO_LIGA = 360.0


class RelogioFalso:
    """Relógio controlado que também registra cada espera pedida."""

    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio
        self.esperas: list[float] = []

    def agora(self) -> datetime:
        return self.momento

    async def dormir(self, segundos: float) -> None:
        self.esperas.append(segundos)
        self.momento += timedelta(seconds=segundos)


async def _preparar(sessao, fabrica_de_sessoes, relogio):
    from app.config import Settings
    from app.db.seed import semear
    from app.http.rate_limiter import LimitadorDeRitmo

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    return LimitadorDeRitmo(
        fabrica_de_sessoes,
        configuracoes,
        agora=relogio.agora,
        dormir=relogio.dormir,
    )


async def test_primeira_aquisicao_nao_espera(sessao, fabrica_de_sessoes) -> None:
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    async with limitador.slot("ligamagic"):
        pass

    assert relogio.esperas == []


async def test_segunda_aquisicao_espera_o_intervalo(
    sessao, fabrica_de_sessoes
) -> None:
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    async with limitador.slot("ligamagic"):
        pass
    async with limitador.slot("ligamagic"):
        pass

    assert relogio.esperas == [pytest.approx(INTERVALO_LIGA)]


async def test_reinicio_respeita_o_carimbo_persistido(
    sessao, fabrica_de_sessoes
) -> None:
    """O risco central da task: memória vazia não pode significar "pode disparar".

    Um processo que reinicia e só consulta a memória atacaria a loja no instante
    seguinte a um pedido feito segundos antes.
    """
    from app.db.models import Provider

    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    linha = (
        await sessao.execute(select(Provider).where(Provider.code == "ligamagic"))
    ).scalar_one()
    linha.last_request_at = INICIO - timedelta(seconds=100)
    await sessao.commit()

    # O limitador acima nunca chamou ligamagic: sua memória está vazia, como a de
    # um processo recém-iniciado.
    async with limitador.slot("ligamagic"):
        pass

    assert relogio.esperas == [pytest.approx(INTERVALO_LIGA - 100)]


async def test_lojas_liga_dividem_um_unico_balde(
    sessao, fabrica_de_sessoes
) -> None:
    """São a mesma plataforma sob hosts diferentes, com um Crawl-delay em comum."""
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    async with limitador.slot("ligamagic"):
        pass
    async with limitador.slot("ligapokemon"):
        pass
    async with limitador.slot("ligariftbound"):
        pass

    assert relogio.esperas == [
        pytest.approx(INTERVALO_LIGA),
        pytest.approx(INTERVALO_LIGA),
    ]


async def test_baldes_diferentes_nao_se_bloqueiam(
    sessao, fabrica_de_sessoes
) -> None:
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    async with limitador.slot("scryfall"):
        pass
    async with limitador.slot("mypcards"):
        pass
    async with limitador.slot("riftscribe"):
        pass

    assert relogio.esperas == []


async def test_carimbo_persiste_mesmo_se_o_trabalho_do_chamador_falhar(
    sessao, fabrica_de_sessoes
) -> None:
    """A requisição foi feita; o ritmo vale mesmo que o processamento estoure.

    Se o carimbo vivesse na transação do chamador, um rollback o apagaria e a
    retentativa dispararia na hora — justo no caminho de erro, o pior momento.
    """
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    with pytest.raises(RuntimeError):
        async with limitador.slot("ligamagic"):
            raise RuntimeError("falha do chamador")

    async with limitador.slot("ligamagic"):
        pass

    assert relogio.esperas == [pytest.approx(INTERVALO_LIGA)]


async def test_provedor_desconhecido_falha_nomeando_o_codigo(
    sessao, fabrica_de_sessoes
) -> None:
    relogio = RelogioFalso(INICIO)
    limitador = await _preparar(sessao, fabrica_de_sessoes, relogio)

    with pytest.raises(KeyError, match="inexistente"):
        async with limitador.slot("inexistente"):
            pass
