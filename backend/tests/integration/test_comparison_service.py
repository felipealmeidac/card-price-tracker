"""Testes do serviço de comparação.

A topologia exercitada é a real do Magic, lida do banco: quatro mercados servidos
por três provedores. As fontes são dublês — o que se verifica aqui é a
orquestração, não o mapeamento de cada API.

O truque central dos testes: registrar um dublê para ``ligamagic`` e **não**
registrar nenhum para ``mypcards``. Assim o mesmo arquivo separa as duas
ausências que se pareciam: "ainda não coletado" (existe integração, falta visita)
e "indisponível" (não existe integração).
"""

from datetime import timedelta
from decimal import Decimal

import pytest

from app.sources.base import Capability, GameCode, PrintRef, QuoteRecord


class FonteDePrecoStub:
    """Fonte de preços que devolve cotações fixas ou estoura."""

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
        market_code=mercado,
        amount=Decimal(valor),
        currency=moeda,
        listing_url=f"https://exemplo/{mercado}",
    )


async def _semear(sessao) -> None:
    """Carrega jogos, provedores, mercados e vínculos. Idempotente."""
    from app.config import Settings
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()


async def _impressao(sessao) -> int:
    """Cria uma impressão de Magic e devolve seu id."""
    from sqlalchemy import select

    from app.db.models import Card, Game, Print

    await _semear(sessao)
    jogo = (await sessao.execute(select(Game).where(Game.code == "MTG"))).scalar_one()
    carta = Card(
        game_id=jogo.id,
        name_en="Lightning Bolt",
        name_pt="Raio",
        normalized_en="lightning bolt",
        normalized_pt="raio",
    )
    sessao.add(carta)
    await sessao.flush()

    impressao = Print(
        card_id=carta.id,
        set_code="M10",
        set_name="Magic 2010",
        collector_number="146",
        language="en",
        finish="normal",
        catalog_source="scryfall",
        external_id="m10-146-normal",
    )
    sessao.add(impressao)
    await sessao.flush()
    await sessao.commit()
    return impressao.id


async def _taxa(sessao, moeda: str = "USD", valor: float = 5.0, idade_h: int = 0):
    from app.db.models import FxRate, agora_utc

    sessao.add(
        FxRate(
            base=moeda,
            quote="BRL",
            rate=valor,
            fetched_at=agora_utc() - timedelta(hours=idade_h),
        )
    )
    await sessao.commit()


class CambioSemTaxa:
    """Câmbio que nunca converte — o cenário da R4.4.

    Um dublê, e não o serviço real sem taxa: o real sairia para a API de câmbio,
    e um teste que depende da rede não prova nada de forma confiável. Que o
    serviço real devolva None quando não há taxa alguma é o que os testes da
    task 7 já verificam.
    """

    async def to_brl(self, amount, currency):
        return None


async def _servico(sessao, fabrica_de_sessoes, fontes, cambio=None):
    from app.config import Settings
    from app.http.client import ClienteHttp
    from app.http.rate_limiter import LimitadorDeRitmo
    from app.http.robots import PortaoRobots
    from app.services.comparison import ServicoDeComparacao
    from app.services.fx import ServicoDeCambio
    from app.sources.registry import RegistroDeFontes

    configuracoes = Settings()
    await _semear(sessao)

    registro = RegistroDeFontes(configuracoes, fontes)
    if cambio is None:
        cliente = ClienteHttp(
            configuracoes,
            LimitadorDeRitmo(fabrica_de_sessoes, configuracoes),
            PortaoRobots(configuracoes),
            fabrica_de_sessoes,
        )
        cambio = ServicoDeCambio(cliente, fabrica_de_sessoes, configuracoes)
    return ServicoDeComparacao(registro, fabrica_de_sessoes, cambio)


def _por_mercado(resultado):
    return {linha.market: linha for linha in resultado.rows}


async def test_quatro_mercados_de_tres_provedores(sessao, fabrica_de_sessoes) -> None:
    """R2.1: uma linha por mercado habilitado, não uma por provedor."""
    await _taxa(sessao, "USD")
    await _taxa(sessao, "EUR", 6.0)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall",
                {"tcgplayer", "cardmarket"},
                [_cotacao("tcgplayer", "2.00"), _cotacao("cardmarket", "3.00", "EUR")],
            ),
            FonteDePrecoStub("ligamagic", {"ligamagic"}),
        ],
    )
    resultado = await servico.comparar(print_id)

    assert {linha.market for linha in resultado.rows} == {
        "tcgplayer",
        "cardmarket",
        "mypcards",
        "ligamagic",
    }
    assert len({linha.provider for linha in resultado.rows}) == 3


async def test_os_dois_mercados_do_scryfall_nomeiam_o_intermediario(
    sessao, fabrica_de_sessoes
) -> None:
    """R5.17: o mercado é a loja; o provedor é quem trouxe o preço."""
    await _taxa(sessao, "USD")
    await _taxa(sessao, "EUR", 6.0)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall",
                {"tcgplayer", "cardmarket"},
                [_cotacao("tcgplayer", "2.00"), _cotacao("cardmarket", "3.00", "EUR")],
            )
        ],
    )
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["tcgplayer"].provider == "scryfall"
    assert linhas["cardmarket"].provider == "scryfall"
    assert linhas["tcgplayer"].status == "priced"


async def test_mercado_sem_cotacao_mostra_nao_encontrado(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.9: o provedor serve o mercado mas não trouxe preço — linha explícita."""
    await _taxa(sessao)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall", {"tcgplayer", "cardmarket"}, [_cotacao("tcgplayer", "2.00")]
            )
        ],
    )
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["cardmarket"].status == "not_found"
    assert linhas["cardmarket"].amount is None


async def test_mercado_so_de_coleta_sem_cotacao_mostra_nao_coletado(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.4 e R2.5: nada é perguntado a ela agora, e a ausência tem nome."""
    print_id = await _impressao(sessao)

    liga = FonteDePrecoStub("ligamagic", {"ligamagic"})
    servico = await _servico(sessao, fabrica_de_sessoes, [liga])
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["ligamagic"].status == "not_collected_yet"
    assert linhas["ligamagic"].kind == "collection_only"
    assert liga.chamadas == 0


async def test_mercado_so_de_coleta_le_a_cotacao_armazenada(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.4: a linha vem do banco, não de uma requisição."""
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote

    await _taxa(sessao)
    print_id = await _impressao(sessao)
    mercado = (
        await sessao.execute(select(Market).where(Market.code == "ligamagic"))
    ).scalar_one()
    sessao.add(
        PriceQuote(
            print_id=print_id,
            market_id=mercado.id,
            amount_cents=1234,
            currency="BRL",
            amount_brl_cents=1234,
            fx_rate=1.0,
        )
    )
    await sessao.commit()

    liga = FonteDePrecoStub("ligamagic", {"ligamagic"})
    servico = await _servico(sessao, fabrica_de_sessoes, [liga])
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["ligamagic"].status == "priced"
    assert linhas["ligamagic"].amount == Decimal("12.34")
    assert liga.chamadas == 0


async def test_tarefa_pendente_mostra_coleta_em_andamento(
    sessao, fabrica_de_sessoes
) -> None:
    from sqlalchemy import select

    from app.db.models import CollectionTask, Provider

    print_id = await _impressao(sessao)
    provedor = (
        await sessao.execute(select(Provider).where(Provider.code == "ligamagic"))
    ).scalar_one()
    sessao.add(
        CollectionTask(print_id=print_id, provider_id=provedor.id, status="pending")
    )
    await sessao.commit()

    servico = await _servico(
        sessao, fabrica_de_sessoes, [FonteDePrecoStub("ligamagic", {"ligamagic"})]
    )
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["ligamagic"].status == "collection_in_progress"


async def test_mercado_sem_integracao_mostra_indisponivel(
    sessao, fabrica_de_sessoes
) -> None:
    """A quarta ausência: existe vínculo no banco, não existe fonte no código.

    mypcards não é registrado em nenhum teste deste arquivo. A linha precisa
    aparecer — omitir seria a mesma omissão que o projeto rejeitou — mas com um
    status que não promete coleta nem sugere erro passageiro.
    """
    print_id = await _impressao(sessao)

    servico = await _servico(sessao, fabrica_de_sessoes, [])
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["mypcards"].status == "unavailable"
    assert linhas["mypcards"].provider == "mypcards"
    assert "mypcards" in (linhas["mypcards"].failure_reason or "")


async def test_provedor_que_falha_marca_todos_os_seus_mercados(
    sessao, fabrica_de_sessoes
) -> None:
    """R5.11 e R2.10: a falha é do provedor, e atinge cada mercado que ele serve."""
    await _taxa(sessao)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall",
                {"tcgplayer", "cardmarket"},
                falha=RuntimeError("scryfall fora do ar"),
            ),
            FonteDePrecoStub("ligamagic", {"ligamagic"}),
        ],
    )
    resultado = await servico.comparar(print_id)
    linhas = _por_mercado(resultado)

    assert linhas["tcgplayer"].status == "failed"
    assert linhas["cardmarket"].status == "failed"
    assert "scryfall fora do ar" in (linhas["tcgplayer"].failure_reason or "")
    assert linhas["ligamagic"].status == "not_collected_yet"

    falha = next(f for f in resultado.failures if f.provider == "scryfall")
    assert set(falha.markets) == {"tcgplayer", "cardmarket"}
    assert "scryfall fora do ar" in falha.reason


async def test_linhas_ordenam_por_valor_em_real_crescente(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.6: com as sem preço no fim, para a mais barata ficar em primeiro."""
    await _taxa(sessao, "USD", 5.0)
    await _taxa(sessao, "EUR", 6.0)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [
            FonteDePrecoStub(
                "scryfall",
                {"tcgplayer", "cardmarket"},
                # 10 USD = 50 BRL; 2 EUR = 12 BRL. O cardmarket vem primeiro.
                [_cotacao("tcgplayer", "10.00"), _cotacao("cardmarket", "2.00", "EUR")],
            )
        ],
    )
    resultado = await servico.comparar(print_id)

    com_preco = [linha for linha in resultado.rows if linha.status == "priced"]
    assert [linha.market for linha in com_preco] == ["cardmarket", "tcgplayer"]
    assert com_preco[0].amount_brl == Decimal("12.00")
    assert resultado.rows[-1].status != "priced"


async def test_cotacao_de_25_horas_e_marcada_como_velha(
    sessao, fabrica_de_sessoes
) -> None:
    """R2.8: preço antigo continua sendo mostrado, mas não sem aviso."""
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote, agora_utc

    print_id = await _impressao(sessao)
    mercado = (
        await sessao.execute(select(Market).where(Market.code == "ligamagic"))
    ).scalar_one()
    sessao.add(
        PriceQuote(
            print_id=print_id,
            market_id=mercado.id,
            amount_cents=1000,
            currency="BRL",
            amount_brl_cents=1000,
            collected_at=agora_utc() - timedelta(hours=25),
        )
    )
    await sessao.commit()

    servico = await _servico(
        sessao, fabrica_de_sessoes, [FonteDePrecoStub("ligamagic", {"ligamagic"})]
    )
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["ligamagic"].status == "priced"
    assert linhas["ligamagic"].stale is True


async def test_sem_taxa_de_cambio_omite_o_valor_em_real(
    sessao, fabrica_de_sessoes
) -> None:
    """R4.4: sem taxa, o preço original permanece e a coluna em real some."""
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "7.00")])],
        cambio=CambioSemTaxa(),
    )
    linhas = _por_mercado(await servico.comparar(print_id))

    assert linhas["tcgplayer"].status == "priced"
    assert linhas["tcgplayer"].amount == Decimal("7.00")
    assert linhas["tcgplayer"].currency == "USD"
    assert linhas["tcgplayer"].amount_brl is None


async def test_cotacao_ao_vivo_e_persistida(sessao, fabrica_de_sessoes) -> None:
    """A linha da comparação de hoje é o ponto do histórico de amanhã (R8)."""
    from sqlalchemy import func, select

    from app.db.models import PriceQuote

    await _taxa(sessao)
    print_id = await _impressao(sessao)

    servico = await _servico(
        sessao,
        fabrica_de_sessoes,
        [FonteDePrecoStub("scryfall", {"tcgplayer"}, [_cotacao("tcgplayer", "2.00")])],
    )
    await servico.comparar(print_id)

    total = await sessao.scalar(select(func.count()).select_from(PriceQuote))
    assert total == 1
    gravada = (await sessao.execute(select(PriceQuote))).scalar_one()
    assert gravada.amount_cents == 200
    assert gravada.amount_brl_cents == 1000


async def test_riftbound_recebe_o_mesmo_tratamento(sessao, fabrica_de_sessoes) -> None:
    """R9.3: a comparação não ramifica por jogo — ela lê os vínculos do banco.

    Hoje o Riftbound não tem nenhuma fonte de preço: o riftscribe serve catálogo,
    e as duas lojas que serviriam preço são as que a task 9 não conseguiu
    implementar. O resultado correto é duas linhas indisponíveis, e não uma
    tabela vazia — a mesma regra que vale para os outros dois jogos.
    """
    from sqlalchemy import select

    from app.db.models import Card, Game, Print

    await _semear(sessao)
    jogo = (await sessao.execute(select(Game).where(Game.code == "RFT"))).scalar_one()
    carta = Card(
        game_id=jogo.id,
        name_en="Test Champion",
        normalized_en="test champion",
    )
    sessao.add(carta)
    await sessao.flush()
    impressao = Print(
        card_id=carta.id,
        set_code="OGN",
        set_name="Origins",
        collector_number="001",
        language="en",
        finish="normal",
        catalog_source="riftscribe",
        external_id="ogn-001-normal",
    )
    sessao.add(impressao)
    await sessao.commit()

    servico = await _servico(sessao, fabrica_de_sessoes, [])
    resultado = await servico.comparar(impressao.id)

    assert {linha.market for linha in resultado.rows} == {"mypcards", "ligariftbound"}
    assert all(linha.status == "unavailable" for linha in resultado.rows)


async def test_impressao_desconhecida_falha_nomeando_o_id(
    sessao, fabrica_de_sessoes
) -> None:
    from app.services.comparison import ImpressaoDesconhecida

    servico = await _servico(sessao, fabrica_de_sessoes, [])

    with pytest.raises(ImpressaoDesconhecida, match="9999"):
        await servico.comparar(9999)
