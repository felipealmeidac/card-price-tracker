"""Testes do casamento de impressão contra anúncios de vitrine.

Este é o componente mais frágil do projeto, e o teste reflete a prioridade
declarada: é melhor recusar e mostrar "não encontrado" do que casar errado e
exibir o preço de outra carta.
"""

from decimal import Decimal

from structlog.testing import capture_logs


def _referencia(finish="normal", collector_number="161"):
    from app.sources.base import GameCode, PrintRef

    return PrintRef(
        game=GameCode.MTG,
        name_en="Angel of Redemption",
        name_pt="Anjo da Redenção",
        set_code="CON",
        collector_number=collector_number,
        language="pt",
        finish=finish,
    )


def _anuncio(**ajustes):
    from app.sources.base import Listing

    base = dict(
        name="Angel of Redemption",
        amount=Decimal("12.50"),
        currency="BRL",
        set_code="CON",
        set_name="Conflux",
        collector_number="161",
        finish="normal",
    )
    base.update(ajustes)
    return Listing(**base)


def test_numero_de_coletor_vence_candidato_so_por_nome() -> None:
    from app.matching.matcher import Matched, match

    exato = _anuncio()
    so_nome = _anuncio(collector_number=None, amount=Decimal("99.00"))

    resultado = match(_referencia(), [so_nome, exato])

    assert isinstance(resultado, Matched)
    assert resultado.listing.amount == Decimal("12.50")


def test_nome_em_portugues_casa_no_segundo_nivel() -> None:
    """A loja brasileira anuncia em português; o catálogo guarda os dois nomes."""
    from app.matching.matcher import Matched, match

    anuncio = _anuncio(name="anjo da redencao", collector_number=None)

    resultado = match(_referencia(), [anuncio])

    assert isinstance(resultado, Matched)


def test_foil_e_nao_foil_nao_se_cruzam() -> None:
    """Compartilham o número de coletor e diferem de 2 a 5 vezes no preço."""
    from app.matching.matcher import Unmatched, match

    anuncio_normal = _anuncio(finish="normal")

    resultado = match(_referencia(finish="foil"), [anuncio_normal])

    assert isinstance(resultado, Unmatched)


def test_anuncio_sem_acabamento_e_lido_como_nao_foil() -> None:
    from app.matching.matcher import Matched, Unmatched, match

    sem_acabamento = _anuncio(finish=None)

    assert isinstance(match(_referencia(finish="normal"), [sem_acabamento]), Matched)
    assert isinstance(match(_referencia(finish="foil"), [sem_acabamento]), Unmatched)


def test_suposicao_de_acabamento_e_registrada_no_log() -> None:
    """R3.7: a suposição precisa aparecer no diagnóstico, não sumir."""
    from app.matching.matcher import match

    with capture_logs() as eventos:
        match(_referencia(), [_anuncio(finish=None)])

    assert any(e.get("event") == "acabamento_assumido" for e in eventos), eventos


def test_anuncio_sem_codigo_de_edicao_nao_casa() -> None:
    """Não há terceiro nível: sem edição, recusamos em vez de chutar."""
    from app.matching.matcher import Unmatched, match

    vago = _anuncio(collector_number=None, set_code=None)

    resultado = match(_referencia(), [vago])

    assert isinstance(resultado, Unmatched)


def test_lista_vazia_de_candidatos_nao_casa() -> None:
    from app.matching.matcher import Unmatched, match

    resultado = match(_referencia(), [])

    assert isinstance(resultado, Unmatched)
    assert resultado.reason == "sem_candidatos"


def test_dois_candidatos_identicos_sao_ambiguos() -> None:
    """Empate não é escolha: nenhum preço é associado."""
    from app.matching.matcher import Ambiguous, match

    resultado = match(_referencia(), [_anuncio(), _anuncio(amount=Decimal("9.00"))])

    assert isinstance(resultado, Ambiguous)
    assert len(resultado.candidates) == 2


def test_ambiguidade_tambem_ocorre_no_segundo_nivel() -> None:
    from app.matching.matcher import Ambiguous, match

    a = _anuncio(collector_number=None)
    b = _anuncio(collector_number=None, amount=Decimal("7.00"))

    resultado = match(_referencia(), [a, b])

    assert isinstance(resultado, Ambiguous)


def test_nome_diferente_na_mesma_edicao_nao_casa() -> None:
    from app.matching.matcher import Unmatched, match

    outra_carta = _anuncio(name="Lightning Bolt", collector_number=None)

    resultado = match(_referencia(), [outra_carta])

    assert isinstance(resultado, Unmatched)
