"""Testes do agendador e do disparo manual de coleta.

A regra que dá forma ao módulo é a R7.5: uma varredura que começasse por cima da
anterior dobraria a taxa de requisições contra um orçamento de 360 segundos por
loja. Por isso a sobreposição não é tratada como detalhe — ela é recusada, e a
recusa fica registrada com os dois identificadores para poder ser investigada.
"""

import httpx
import structlog

from app.sources.base import Capability, GameCode


class FonteDePrecoStub:
    def __init__(self, codigo, jogos, mercados):
        self.code = codigo
        self.games = frozenset(jogos)
        self.capabilities = frozenset({Capability.PRICES})
        self.markets = frozenset(mercados)
        self.min_interval_seconds = 0.1

    async def search_catalog(self, query):
        return []

    async def fetch_prices(self, ref):
        return []


def _fontes():
    return [
        FonteDePrecoStub("scryfall", {GameCode.MTG}, {"tcgplayer", "cardmarket"}),
        FonteDePrecoStub("ligamagic", {GameCode.MTG}, {"ligamagic"}),
    ]


def _agendador(fabrica_de_sessoes, fontes=None):
    from app.collector.scheduler import Agendador
    from app.config import Settings
    from app.sources.registry import RegistroDeFontes

    registro = RegistroDeFontes(Settings(), fontes if fontes is not None else _fontes())
    return Agendador(registro, fabrica_de_sessoes)


async def _acompanhar(sessao, print_id: int) -> None:
    from app.db.models import WishlistItem

    sessao.add(WishlistItem(print_id=print_id))
    await sessao.commit()


async def _cliente(fabrica_de_sessoes) -> httpx.AsyncClient:
    from app.composicao import Componentes
    from app.config import Settings
    from app.main import criar_app

    componentes = Componentes.para_testes(Settings(), fabrica_de_sessoes, _fontes())
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=criar_app(componentes)),
        base_url="http://teste",
    )


async def test_varredura_enfileira_toda_a_lista_de_desejos(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.1: a coleta diária cobre cada carta acompanhada, em cada fonte."""
    from sqlalchemy import select

    from app.collector.queue import PRIORIDADE_DIARIA
    from app.db.models import CollectionTask

    await _acompanhar(semeado, impressao_mtg)
    resumo = await _agendador(fabrica_de_sessoes).varrer(trigger="scheduled")

    assert resumo.run_id is not None
    assert resumo.skipped is False
    assert resumo.enfileiradas == 2

    tarefas = (await semeado.execute(select(CollectionTask))).scalars().all()
    assert len(tarefas) == 2
    assert {t.priority for t in tarefas} == {PRIORIDADE_DIARIA}
    assert {t.run_id for t in tarefas} == {resumo.run_id}


async def test_impressao_fora_da_lista_nunca_e_enfileirada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.6: existir no catálogo não basta — tem de estar na lista."""
    from sqlalchemy import func, select

    from app.db.models import CollectionTask

    resumo = await _agendador(fabrica_de_sessoes).varrer(trigger="scheduled")

    assert resumo.enfileiradas == 0
    assert await semeado.scalar(select(func.count()).select_from(CollectionTask)) == 0


async def test_varredura_sem_nada_a_fazer_fecha_a_execucao_na_hora(
    semeado, fabrica_de_sessoes
) -> None:
    """Sem esta regra, uma lista vazia deixaria a execução aberta para sempre.

    E uma execução aberta para sempre bloquearia todas as varreduras seguintes
    pela própria regra da R7.5.
    """
    from sqlalchemy import select

    from app.db.models import CollectionRun

    await _agendador(fabrica_de_sessoes).varrer(trigger="scheduled")

    execucao = (await semeado.execute(select(CollectionRun))).scalar_one()
    assert execucao.status == "done"
    assert execucao.finished_at is not None


async def test_execucao_em_andamento_faz_a_seguinte_ser_recusada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.5: a segunda varredura é recusada e o log nomeia as duas execuções."""
    from sqlalchemy import func, select

    from app.db.models import CollectionTask

    await _acompanhar(semeado, impressao_mtg)
    agendador = _agendador(fabrica_de_sessoes)
    primeira = await agendador.varrer(trigger="scheduled")

    with structlog.testing.capture_logs() as registros:
        segunda = await agendador.varrer(trigger="scheduled")

    assert segunda.skipped is True
    assert segunda.enfileiradas == 0
    assert segunda.blocked_by == primeira.run_id

    aviso = next(r for r in registros if r["event"] == "varredura_ignorada")
    assert aviso["log_level"] == "warning"
    assert aviso["run_id"] == segunda.run_id
    assert aviso["em_andamento"] == primeira.run_id

    # A recusa não pode ter criado tarefa nenhuma.
    assert await semeado.scalar(select(func.count()).select_from(CollectionTask)) == 2


async def test_a_recusa_fica_registrada_como_execucao_ignorada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """A varredura que não rodou também é história — e precisa ser visível."""
    from sqlalchemy import select

    from app.db.models import CollectionRun

    await _acompanhar(semeado, impressao_mtg)
    agendador = _agendador(fabrica_de_sessoes)
    await agendador.varrer(trigger="scheduled")
    await agendador.varrer(trigger="scheduled")

    execucoes = (
        (await semeado.execute(select(CollectionRun).order_by(CollectionRun.id)))
        .scalars()
        .all()
    )
    assert [e.status for e in execucoes] == ["running", "skipped"]
    assert execucoes[1].finished_at is not None


async def test_varredura_de_uma_impressao_so(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from sqlalchemy import select

    from app.db.models import CollectionTask

    await _acompanhar(semeado, impressao_mtg)
    resumo = await _agendador(fabrica_de_sessoes).varrer(
        trigger="manual", print_id=impressao_mtg
    )

    assert resumo.enfileiradas == 2
    tarefas = (await semeado.execute(select(CollectionTask))).scalars().all()
    assert {t.print_id for t in tarefas} == {impressao_mtg}


async def test_o_trabalho_diario_e_registrado_para_as_tres_da_manha(
    semeado, fabrica_de_sessoes
) -> None:
    """R7.1: 03:00, hora local — fora do horário de uso e das lojas."""
    agendador = _agendador(fabrica_de_sessoes)
    agendador.iniciar()
    try:
        trabalhos = agendador.trabalhos()
        assert len(trabalhos) == 1
        gatilho = str(trabalhos[0].trigger)
        assert "hour='3'" in gatilho
        assert "minute='0'" in gatilho
    finally:
        await agendador.encerrar()


async def test_disparo_manual_devolve_202_com_o_id_da_execucao(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.4."""
    await _acompanhar(semeado, impressao_mtg)
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.post("/api/collect", json={})

    assert resposta.status_code == 202
    corpo = resposta.json()
    assert isinstance(corpo["run_id"], int)
    assert corpo["enqueued"] == 2


async def test_disparo_manual_sobre_execucao_em_andamento_devolve_409(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Aceitar com 202 algo que não começou seria mentir sobre o resultado."""
    await _acompanhar(semeado, impressao_mtg)
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        await cliente.post("/api/collect", json={})
        segunda = await cliente.post("/api/collect", json={})

    assert segunda.status_code == 409
    assert "em andamento" in segunda.json()["detail"]


async def test_disparo_manual_de_carta_fora_da_lista_devolve_400(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.6 também vale para o pedido manual."""
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.post(
            "/api/collect", json={"print_id": impressao_mtg}
        )

    assert resposta.status_code == 400
    assert str(impressao_mtg) in resposta.json()["detail"]


async def test_execucoes_reportam_estado_e_contagem(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    await _acompanhar(semeado, impressao_mtg)
    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        criada = (await cliente.post("/api/collect", json={})).json()
        corpo = (await cliente.get("/api/collect/runs")).json()

    assert len(corpo["runs"]) == 1
    execucao = corpo["runs"][0]
    assert execucao["id"] == criada["run_id"]
    assert execucao["trigger"] == "manual"
    assert execucao["status"] == "running"
    assert execucao["points_recorded"] == 0
    assert execucao["finished_at"] is None


async def test_execucoes_vem_da_mais_nova_para_a_mais_velha(
    semeado, fabrica_de_sessoes
) -> None:
    from app.db.models import CollectionRun, agora_utc

    for _ in range(3):
        semeado.add(
            CollectionRun(trigger="scheduled", status="done", finished_at=agora_utc())
        )
        await semeado.flush()
    await semeado.commit()

    cliente = await _cliente(fabrica_de_sessoes)
    async with cliente:
        corpo = (await cliente.get("/api/collect/runs?limit=2")).json()

    ids = [execucao["id"] for execucao in corpo["runs"]]
    assert ids == sorted(ids, reverse=True)
    assert len(ids) == 2
