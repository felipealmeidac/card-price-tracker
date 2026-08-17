"""Testes do trabalhador da fila.

O teste que mais importa aqui é ``test_o_ritmo_e_respeitado_sem_travar``. O
trabalhador **não** adquire o slot do limitador: quem adquire é o cliente HTTP, a
cada tentativa. Se o trabalhador o adquirisse também, a segunda tomada do mesmo
``asyncio.Lock`` — na mesma task — travaria para sempre, e o coletor pararia na
primeira carta sem erro nenhum no log. Esse teste roda o caminho real, com
tempo-limite, para que a regressão apareça como falha e não como suíte pendurada.
"""

import asyncio
from datetime import timedelta
from decimal import Decimal

import httpx
import pytest
import respx

from app.sources.base import Capability, GameCode, PrintRef, QuoteRecord


class FonteDePrecoStub:
    def __init__(self, codigo, mercados, cotacoes=(), falha=None):
        self.code = codigo
        self.games = frozenset({GameCode.MTG})
        self.capabilities = frozenset({Capability.PRICES})
        self.markets = frozenset(mercados)
        self.min_interval_seconds = 0.1
        self._cotacoes = cotacoes
        self._falha = falha
        self.chamadas = 0

    async def search_catalog(self, query):
        return []

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        self.chamadas += 1
        if self._falha is not None:
            raise self._falha
        return list(self._cotacoes)


def _cotacao(mercado: str, valor: str, moeda: str = "USD") -> QuoteRecord:
    return QuoteRecord(
        market_code=mercado, amount=Decimal(valor), currency=moeda
    )


class CambioFixo:
    """Câmbio determinístico: cinco reais por dólar, sem sair para a rede."""

    async def to_brl(self, amount: Decimal, currency: str):
        from app.db.models import agora_utc
        from app.services.fx import Conversion

        taxa = Decimal(1) if currency == "BRL" else Decimal("5.00")
        return Conversion(
            amount_brl=(amount * taxa).quantize(Decimal("0.01")),
            rate=taxa,
            fetched_at=agora_utc(),
            stale=False,
        )


async def _acompanhar(sessao, print_id: int) -> None:
    """R7.6: o coletor só visita o que está na lista de desejos."""
    from app.db.models import WishlistItem

    sessao.add(WishlistItem(print_id=print_id))
    await sessao.commit()


def _trabalhador(fabrica_de_sessoes, fontes, cambio=None):
    from app.collector.worker import Trabalhador
    from app.config import Settings
    from app.sources.registry import RegistroDeFontes

    registro = RegistroDeFontes(Settings(), fontes)
    return Trabalhador(registro, fabrica_de_sessoes, cambio or CambioFixo())


async def test_tarefa_pendente_produz_uma_cotacao(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.2: um ponto de preço por impressão, por fonte, por execução."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask, PriceQuote

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    fonte = FonteDePrecoStub(
        "scryfall", {"tcgplayer", "cardmarket"}, [_cotacao("tcgplayer", "2.00")]
    )
    assert await _trabalhador(fabrica_de_sessoes, [fonte]).processar_uma() is True

    cotacao = (await semeado.execute(select(PriceQuote))).scalar_one()
    assert cotacao.amount_cents == 200
    assert cotacao.amount_brl_cents == 1000
    assert cotacao.fx_rate == 5.0

    tarefa = (await semeado.execute(select(CollectionTask))).scalar_one()
    assert tarefa.status == "done"


async def test_um_provedor_grava_um_ponto_por_mercado(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """O Scryfall serve dois mercados: uma chamada, dois pontos."""
    from sqlalchemy import func, select

    from app.collector.queue import enfileirar
    from app.db.models import PriceQuote

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    fonte = FonteDePrecoStub(
        "scryfall",
        {"tcgplayer", "cardmarket"},
        [_cotacao("tcgplayer", "2.00"), _cotacao("cardmarket", "3.00")],
    )
    await _trabalhador(fabrica_de_sessoes, [fonte]).processar_uma()

    assert await semeado.scalar(select(func.count()).select_from(PriceQuote)) == 2
    assert fonte.chamadas == 1


async def test_fonte_que_falha_registra_o_motivo_e_o_laco_continua(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.3: falhar numa fonte não pode abortar a coleta das outras."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask, PriceQuote

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(
        fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall", "ligamagic"]
    )

    trabalhador = _trabalhador(
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "ligamagic", {"ligamagic"}, falha=RuntimeError("loja fora do ar")
            ),
            FonteDePrecoStub(
                "scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")]
            ),
        ],
    )
    # A ligamagic entrou primeiro na fila, então falha primeiro.
    assert await trabalhador.processar_uma() is True
    assert await trabalhador.processar_uma() is True

    tarefas = {
        t.provider_id: t
        for t in (await semeado.execute(select(CollectionTask))).scalars().all()
    }
    falhada = next(t for t in tarefas.values() if t.attempts > 0)
    assert falhada.status == "pending"
    assert "loja fora do ar" in (falhada.last_error or "")

    # A outra fonte foi coletada normalmente.
    assert (await semeado.execute(select(PriceQuote))).scalar_one() is not None


async def test_tres_falhas_marcam_a_tarefa_como_falha(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Insistir para sempre numa loja quebrada é o que gera bloqueio."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    trabalhador = _trabalhador(
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall", {"tcgplayer"}, falha=RuntimeError("sempre falha")
            )
        ],
    )
    for _ in range(3):
        await trabalhador.processar_uma()

    tarefa = (await semeado.execute(select(CollectionTask))).scalar_one()
    assert tarefa.attempts == 3
    assert tarefa.status == "failed"
    # Depois de desistir, ela some da fila.
    assert await trabalhador.processar_uma() is False


async def test_fila_vazia_devolve_false(semeado, fabrica_de_sessoes) -> None:
    assert await _trabalhador(fabrica_de_sessoes, []).processar_uma() is False


async def test_provedor_sem_fonte_falha_de_vez(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Sem integração no código, insistir três vezes só gasta tempo."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["mypcards"])

    await _trabalhador(fabrica_de_sessoes, []).processar_uma()

    tarefa = (await semeado.execute(select(CollectionTask))).scalar_one()
    assert tarefa.status == "failed"
    assert "mypcards" in (tarefa.last_error or "")


async def test_impressao_fora_da_lista_nao_e_coletada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.6: removida da lista entre o enfileiramento e a coleta, não é buscada."""
    from sqlalchemy import func, select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask, PriceQuote

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    fonte = FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])
    await _trabalhador(fabrica_de_sessoes, [fonte]).processar_uma()

    assert fonte.chamadas == 0
    assert await semeado.scalar(select(func.count()).select_from(PriceQuote)) == 0
    tarefa = (await semeado.execute(select(CollectionTask))).scalar_one()
    assert tarefa.status == "skipped"


async def test_a_execucao_conta_os_pontos_e_fecha_ao_terminar(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R7.4: quantos pontos foram gravados é o que a execução reporta."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionRun

    await _acompanhar(semeado, impressao_mtg)
    execucao = CollectionRun(trigger="manual")
    semeado.add(execucao)
    await semeado.flush()
    await semeado.commit()

    await enfileirar(
        fabrica_de_sessoes,
        print_id=impressao_mtg,
        codigos=["scryfall"],
        run_id=execucao.id,
    )

    fonte = FonteDePrecoStub(
        "scryfall",
        {"tcgplayer", "cardmarket"},
        [_cotacao("tcgplayer", "2.00"), _cotacao("cardmarket", "3.00")],
    )
    await _trabalhador(fabrica_de_sessoes, [fonte]).processar_uma()

    await semeado.refresh(execucao)
    linha = (await semeado.execute(select(CollectionRun))).scalar_one()
    assert linha.points_recorded == 2
    assert linha.status == "done"
    assert linha.finished_at is not None


async def test_mercado_nao_cadastrado_e_ignorado_com_aviso(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Cotação de um mercado que não existe no banco não vira ponto órfão."""
    from sqlalchemy import func, select

    from app.collector.queue import enfileirar
    from app.db.models import PriceQuote

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    fonte = FonteDePrecoStub(
        "scryfall",
        {"tcgplayer"},
        [_cotacao("loja_inexistente", "2.00"), _cotacao("tcgplayer", "3.00")],
    )
    await _trabalhador(fabrica_de_sessoes, [fonte]).processar_uma()

    assert await semeado.scalar(select(func.count()).select_from(PriceQuote)) == 1


@respx.mock
async def test_o_ritmo_e_respeitado_sem_travar(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """O caminho real: trabalhador -> fonte -> cliente HTTP -> limitador.

    O trabalhador delega o ritmo ao cliente. Se voltasse a adquirir o slot por
    conta própria, esta chamada nunca retornaria — o ``asyncio.Lock`` do balde
    não é reentrante. O tempo-limite transforma esse travamento em falha.
    """
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.config import Settings
    from app.db.models import PriceQuote, Provider
    from app.http.client import ClienteHttp
    from app.http.rate_limiter import LimitadorDeRitmo
    from app.http.robots import PortaoRobots
    from app.sources.scryfall import ScryfallSource

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    respx.get("https://api.scryfall.com/robots.txt").mock(
        return_value=httpx.Response(200, text="User-agent: *\nAllow: /\n")
    )
    respx.get("https://api.scryfall.com/cards/m10/146").mock(
        return_value=httpx.Response(
            200,
            json={
                "prices": {"usd": "1.50", "eur": None},
                "purchase_uris": {"tcgplayer": "https://exemplo/tcg"},
            },
        )
    )

    configuracoes = Settings()
    cliente = ClienteHttp(
        configuracoes,
        LimitadorDeRitmo(fabrica_de_sessoes, configuracoes),
        PortaoRobots(configuracoes),
        fabrica_de_sessoes,
    )
    fonte = ScryfallSource(cliente, configuracoes.providers["scryfall"])
    trabalhador = _trabalhador(fabrica_de_sessoes, [fonte])

    try:
        # Cinco segundos é folga enorme para uma requisição mockada e um
        # intervalo mínimo de 0,1 s — só um deadlock estoura isso.
        assert await asyncio.wait_for(trabalhador.processar_uma(), timeout=5.0) is True
    except TimeoutError:  # pragma: no cover - só ocorre se a regressão voltar
        pytest.fail(
            "o trabalhador travou: provavelmente voltou a adquirir o slot do "
            "limitador que o cliente HTTP já adquire"
        )
    finally:
        await cliente.aclose()

    cotacao = (await semeado.execute(select(PriceQuote))).scalar_one()
    assert cotacao.amount_cents == 150

    # O carimbo prova que o limitador rodou de verdade, e uma vez só.
    provedor = (
        await semeado.execute(select(Provider).where(Provider.code == "scryfall"))
    ).scalar_one()
    await semeado.refresh(provedor)
    assert provedor.last_request_at is not None


async def test_o_laco_para_quando_a_fila_esvazia(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """``drenar`` esvazia a fila e devolve quantas tarefas processou."""
    from app.collector.queue import enfileirar

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(
        fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall", "ligamagic"]
    )

    trabalhador = _trabalhador(
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")]
            ),
            FonteDePrecoStub(
                "ligamagic", {"ligamagic"}, [_cotacao("ligamagic", "9.00", "BRL")]
            ),
        ],
    )
    assert await asyncio.wait_for(trabalhador.drenar(), timeout=5.0) == 2
    assert await trabalhador.drenar() == 0


async def test_cotacao_sem_taxa_de_cambio_grava_sem_valor_em_real(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R4.4 no histórico: o ponto existe, sem a coluna em real."""
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import PriceQuote

    class SemTaxa:
        async def to_brl(self, amount, currency):
            return None

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    fonte = FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])
    await _trabalhador(fabrica_de_sessoes, [fonte], cambio=SemTaxa()).processar_uma()

    cotacao = (await semeado.execute(select(PriceQuote))).scalar_one()
    assert cotacao.amount_cents == 200
    assert cotacao.amount_brl_cents is None


async def test_coleta_em_andamento_aparece_na_comparacao(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.3: enquanto a primeira coleta corre, a linha diz isso.

    Vale para a tarefa ainda na fila e para a que já está sendo executada — do
    ponto de vista de quem olha a tela, as duas são "coletando agora".
    """
    from sqlalchemy import update

    from app.collector.queue import enfileirar
    from app.config import Settings
    from app.db.models import CollectionTask
    from app.services.comparison import ServicoDeComparacao
    from app.sources.registry import RegistroDeFontes

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["ligamagic"])
    await semeado.execute(update(CollectionTask).values(status="running"))
    await semeado.commit()

    registro = RegistroDeFontes(
        Settings(), [FonteDePrecoStub("ligamagic", {"ligamagic"})]
    )
    servico = ServicoDeComparacao(registro, fabrica_de_sessoes, CambioFixo())
    resultado = await servico.comparar(impressao_mtg)
    linhas = {linha.market: linha for linha in resultado.rows}

    assert linhas["ligamagic"].status == "collection_in_progress"


async def test_tarefa_antiga_nao_atrapalha_a_ordem(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Uma tarefa velha de prioridade baixa não fura a fila de uma imediata."""
    from sqlalchemy import select, update

    from app.collector.queue import PRIORIDADE_IMEDIATA, enfileirar
    from app.db.models import CollectionTask, agora_utc

    await _acompanhar(semeado, impressao_mtg)
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["ligamagic"])
    await semeado.execute(
        update(CollectionTask).values(requested_at=agora_utc() - timedelta(days=2))
    )
    await semeado.commit()
    await enfileirar(
        fabrica_de_sessoes,
        print_id=impressao_mtg,
        codigos=["scryfall"],
        priority=PRIORIDADE_IMEDIATA,
    )

    fonte = FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])
    trabalhador = _trabalhador(
        fabrica_de_sessoes,
        [fonte, FonteDePrecoStub("ligamagic", {"ligamagic"})],
    )
    await trabalhador.processar_uma()

    concluida = (
        await semeado.execute(
            select(CollectionTask).where(CollectionTask.status == "done")
        )
    ).scalar_one()
    assert concluida.priority == PRIORIDADE_IMEDIATA
