"""Testes do serviço de histórico.

Uma série por **mercado**, e não por provedor: o design fixa que ``price_quote``
aponta para o mercado "porque é o que o usuário compara". A legenda do gráfico
diz TCGplayer, não Scryfall.

Só entra ponto que tem valor em real. Um gráfico de reais não consegue plotar uma
cotação que nunca foi convertida, e contá-la para o mínimo de dois pontos faria a
tela prometer uma linha que não existe.
"""

from datetime import timedelta
from decimal import Decimal

import pytest


async def _cotacao(
    sessao,
    print_id: int,
    mercado: str,
    centavos_brl: int | None,
    dias_atras: float = 0,
    centavos: int = 100,
) -> None:
    from sqlalchemy import select

    from app.db.models import Market, PriceQuote, agora_utc

    linha = (
        await sessao.execute(select(Market).where(Market.code == mercado))
    ).scalar_one()
    sessao.add(
        PriceQuote(
            print_id=print_id,
            market_id=linha.id,
            amount_cents=centavos,
            currency="USD",
            amount_brl_cents=centavos_brl,
            collected_at=agora_utc() - timedelta(days=dias_atras),
        )
    )
    await sessao.commit()


def _servico(fabrica_de_sessoes):
    from app.services.history import ServicoDeHistorico

    return ServicoDeHistorico(fabrica_de_sessoes)


async def test_dois_mercados_geram_duas_series(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.1: uma linha por mercado no gráfico."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=10)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1200, dias_atras=5)
    await _cotacao(semeado, impressao_mtg, "cardmarket", 1800, dias_atras=7)
    await _cotacao(semeado, impressao_mtg, "cardmarket", 1700, dias_atras=2)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    assert historico.insufficient is False
    assert [s.market for s in historico.series] == ["cardmarket", "tcgplayer"]
    assert len(historico.series[0].points) == 2
    assert len(historico.series[1].points) == 2


async def test_pontos_vem_do_mais_antigo_para_o_mais_novo(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Um gráfico desenhado fora de ordem vira rabisco."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1200, dias_atras=1)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=20)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1100, dias_atras=10)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)
    pontos = historico.series[0].points

    assert [p.amount_brl for p in pontos] == [
        Decimal("10.00"),
        Decimal("11.00"),
        Decimal("12.00"),
    ]
    assert pontos[0].collected_at < pontos[-1].collected_at


async def test_estatisticas_batem_com_os_pontos_do_periodo(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.4: mínimo, máximo e o mais recente — este último por tempo, não por valor."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=20)
    await _cotacao(semeado, impressao_mtg, "cardmarket", 2500, dias_atras=15)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1400, dias_atras=1)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    assert historico.stats is not None
    assert historico.stats.minimum == Decimal("10.00")
    assert historico.stats.maximum == Decimal("25.00")
    # O mais recente é o de 1 dia atrás, ainda que não seja o maior.
    assert historico.stats.latest == Decimal("14.00")


async def test_pontos_fora_da_janela_sao_excluidos(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.2: o período escolhido recorta os dados, e as estatísticas junto."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 500, dias_atras=200)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=10)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1200, dias_atras=5)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg, days=90)

    assert len(historico.series[0].points) == 2
    assert historico.stats is not None
    # O ponto de 5 reais ficou fora, então o mínimo é 10.
    assert historico.stats.minimum == Decimal("10.00")

    anual = await _servico(fabrica_de_sessoes).serie(impressao_mtg, days=365)
    assert len(anual.series[0].points) == 3
    assert anual.stats is not None
    assert anual.stats.minimum == Decimal("5.00")


async def test_um_unico_ponto_marca_historico_insuficiente(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.3: um ponto não é uma tendência — a tela diz isso em vez de fingir."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=3)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    assert historico.insufficient is True
    assert historico.series == ()
    # Estatísticas de um ponto só seriam três vezes o mesmo número exibido como
    # se fossem uma faixa.
    assert historico.stats is None


async def test_sem_nenhum_ponto_tambem_e_insuficiente(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    assert historico.insufficient is True
    assert historico.series == ()


async def test_dois_pontos_em_mercados_diferentes_ja_bastam(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """A R8.3 conta os pontos da impressão, não os de cada série.

    Duas séries de um ponto cada são um gráfico legítimo: dois pontos plotados.
    """
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=3)
    await _cotacao(semeado, impressao_mtg, "cardmarket", 1800, dias_atras=2)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    assert historico.insufficient is False
    assert len(historico.series) == 2
    assert all(len(s.points) == 1 for s in historico.series)


async def test_cotacao_sem_valor_em_real_fica_de_fora(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Sem conversão não há o que plotar num gráfico de reais (R4.4)."""
    await _cotacao(semeado, impressao_mtg, "tcgplayer", None, dias_atras=5)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", None, dias_atras=3)
    await _cotacao(semeado, impressao_mtg, "tcgplayer", 1000, dias_atras=1)

    historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg)

    # Sobrou um ponto plotável — logo, insuficiente.
    assert historico.insufficient is True


async def test_periodo_invalido_falha_nomeando_os_permitidos(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from app.services.history import PeriodoInvalido

    with pytest.raises(PeriodoInvalido, match="30"):
        await _servico(fabrica_de_sessoes).serie(impressao_mtg, days=45)


async def test_periodo_e_validado_antes_de_tocar_no_banco(semeado) -> None:
    """Validar depois da consulta gastaria I/O para recusar uma entrada óbvia."""
    from app.services.history import PeriodoInvalido, ServicoDeHistorico

    class _FabricaQuebrada:
        def __call__(self):
            raise AssertionError("o banco não devia ter sido tocado")

    with pytest.raises(PeriodoInvalido):
        await ServicoDeHistorico(_FabricaQuebrada()).serie(1, days=7)


async def test_impressao_inexistente_falha_nomeando_o_id(
    semeado, fabrica_de_sessoes
) -> None:
    """Distingue "essa carta não existe" de "essa carta ainda não tem histórico"."""
    from app.services.erros import ImpressaoDesconhecida

    with pytest.raises(ImpressaoDesconhecida, match="9999"):
        await _servico(fabrica_de_sessoes).serie(9999)


async def test_os_tres_periodos_permitidos_sao_aceitos(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R8.2."""
    for dias in (30, 90, 365):
        historico = await _servico(fabrica_de_sessoes).serie(impressao_mtg, days=dias)
        assert historico.days == dias
