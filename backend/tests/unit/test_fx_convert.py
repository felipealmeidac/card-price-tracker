"""Testes da conversão para real.

Nenhum destes testes vai à rede: a taxa é gravada direto no banco. O cliente HTTP
usado é um dublê que **estoura se for chamado**, o que transforma "não deveria
buscar" de comentário em asserção.
"""

from datetime import datetime, timedelta
from decimal import Decimal

INICIO = datetime(2026, 8, 17, 3, 0, 0)


class _ClienteQueNaoDeveSerChamado:
    async def get(self, *args: object, **kwargs: object) -> object:
        raise AssertionError("não deveria buscar: há taxa fresca em cache")


class _ClienteQueFalha:
    async def get(self, *args: object, **kwargs: object) -> object:
        from app.http.client import FalhaDeRequisicao

        raise FalhaDeRequisicao("fonte de câmbio fora do ar")


class RelogioFalso:
    def __init__(self, inicio: datetime) -> None:
        self.momento = inicio

    def __call__(self) -> datetime:
        return self.momento


async def _servico(sessao, fabrica_de_sessoes, cliente, relogio):
    from app.config import Settings
    from app.services.fx import ServicoDeCambio

    return ServicoDeCambio(cliente, fabrica_de_sessoes, Settings(), agora=relogio)


async def _gravar_taxa(sessao, moeda: str, valor: float, quando: datetime) -> None:
    from app.db.models import FxRate

    sessao.add(FxRate(base=moeda, quote="BRL", rate=valor, fetched_at=quando))
    await sessao.commit()


async def test_dolar_converte_pela_taxa_gravada(
    sessao, fabrica_de_sessoes
) -> None:
    relogio = RelogioFalso(INICIO)
    await _gravar_taxa(sessao, "USD", 5.2131, INICIO)
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueNaoDeveSerChamado(), relogio
    )

    conversao = await servico.to_brl(Decimal("10.00"), "USD")

    assert conversao is not None
    assert conversao.amount_brl == Decimal("52.13")
    assert conversao.rate == Decimal("5.2131")
    assert conversao.stale is False
    assert conversao.fetched_at == INICIO


async def test_taxa_com_mais_de_24h_marca_como_velha(
    sessao, fabrica_de_sessoes
) -> None:
    """R4.5: converte mesmo assim, mas o valor sai marcado."""
    relogio = RelogioFalso(INICIO)
    await _gravar_taxa(sessao, "USD", 5.2131, INICIO - timedelta(hours=30))
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueFalha(), relogio
    )

    conversao = await servico.to_brl(Decimal("10.00"), "USD")

    assert conversao is not None
    assert conversao.stale is True
    assert conversao.amount_brl == Decimal("52.13")


async def test_sem_taxa_alguma_devolve_none(sessao, fabrica_de_sessoes) -> None:
    """R4.4: o chamador precisa saber para omitir a coluna em reais."""
    relogio = RelogioFalso(INICIO)
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueFalha(), relogio
    )

    assert await servico.to_brl(Decimal("10.00"), "USD") is None


async def test_real_passa_direto_sem_consultar_taxa(
    sessao, fabrica_de_sessoes
) -> None:
    """Converter real para real não precisa de taxa nenhuma."""
    relogio = RelogioFalso(INICIO)
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueNaoDeveSerChamado(), relogio
    )

    conversao = await servico.to_brl(Decimal("12.50"), "BRL")

    assert conversao is not None
    assert conversao.amount_brl == Decimal("12.50")
    assert conversao.rate == Decimal(1)
    assert conversao.stale is False


async def test_arredondamento_e_meio_para_cima(
    sessao, fabrica_de_sessoes
) -> None:
    """Meio para cima, não meio para par.

    1,01 x 2,5 = 2,525 exatamente. Meio-para-cima dá 2,53; o arredondamento
    bancário do Python daria 2,52. O teste distingue os dois.
    """
    relogio = RelogioFalso(INICIO)
    await _gravar_taxa(sessao, "USD", 2.5, INICIO)
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueNaoDeveSerChamado(), relogio
    )

    conversao = await servico.to_brl(Decimal("1.01"), "USD")

    assert conversao is not None
    assert conversao.amount_brl == Decimal("2.53")


async def test_euro_usa_a_propria_taxa(sessao, fabrica_de_sessoes) -> None:
    """Cada moeda tem sua linha: trocar as duas seria um erro invisível."""
    relogio = RelogioFalso(INICIO)
    await _gravar_taxa(sessao, "USD", 5.2131, INICIO)
    await _gravar_taxa(sessao, "EUR", 6.0429, INICIO)
    servico = await _servico(
        sessao, fabrica_de_sessoes, _ClienteQueNaoDeveSerChamado(), relogio
    )

    conversao = await servico.to_brl(Decimal("10.00"), "EUR")

    assert conversao is not None
    assert conversao.rate == Decimal("6.0429")
    assert conversao.amount_brl == Decimal("60.43")
