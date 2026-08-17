"""Casamento entre a impressão selecionada e os anúncios de uma vitrine.

O componente mais frágil do projeto, e o único cuja regra principal é uma recusa:
**nunca devolver o melhor palpite**. Empate ou dúvida produzem ``Ambiguous`` ou
``Unmatched``, e nenhum preço é associado. O custo de recusar é uma linha
faltando na tela; o de errar é o preço de outra carta apresentado como se fosse
o da sua.

São dois níveis, não três. Um anúncio que não expõe nem número de coletor nem
código de edição não casa — um terceiro nível mais frouxo compraria cobertura ao
preço de casar errado.

``finish`` participa do primeiro nível porque foil e não-foil **compartilham o
número de coletor**: sem ele, o par identificaria duas impressões cujos preços
diferem de 2 a 5 vezes.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import structlog

from app.matching.normalize import normalize
from app.sources.base import Listing, PrintRef

logger = structlog.get_logger(__name__)

ACABAMENTO_PADRAO = "normal"


@dataclass(frozen=True, slots=True)
class Matched:
    """Exatamente um anúncio satisfez um dos níveis."""

    listing: Listing


@dataclass(frozen=True, slots=True)
class Unmatched:
    """Nenhum anúncio satisfez nenhum nível."""

    reason: str


@dataclass(frozen=True, slots=True)
class Ambiguous:
    """Mais de um anúncio satisfez o mesmo nível — empate não é escolha."""

    candidates: tuple[Listing, ...]


MatchResult = Matched | Unmatched | Ambiguous

_Resolvido = tuple[Listing, str]


def _acabamento(anuncio: Listing, market_code: str | None) -> str:
    """Acabamento do anúncio, assumindo não-foil quando a loja não informa (R3.7).

    A suposição é registrada porque acerta quase sempre e erra caro: se uma loja
    nunca marcar foil, é aqui que isso fica visível antes de virar preço errado.
    """
    if anuncio.finish is not None:
        return anuncio.finish

    logger.info(
        "acabamento_assumido",
        market=market_code,
        listing=anuncio.name,
        assumido=ACABAMENTO_PADRAO,
    )
    return ACABAMENTO_PADRAO


def _nomes_da_referencia(ref: PrintRef) -> set[str]:
    """Os dois nomes normalizados: a vitrine brasileira anuncia em português."""
    nomes = {normalize(ref.name_en)}
    if ref.name_pt:
        nomes.add(normalize(ref.name_pt))
    return nomes


def _por_numero_de_coletor(
    ref: PrintRef, resolvidos: Sequence[_Resolvido]
) -> list[Listing]:
    if ref.collector_number is None:
        return []
    return [
        anuncio
        for anuncio, acabamento in resolvidos
        if anuncio.collector_number == ref.collector_number
        and anuncio.set_code == ref.set_code
        and acabamento == ref.finish
    ]


def _por_nome_e_edicao(
    ref: PrintRef, resolvidos: Sequence[_Resolvido]
) -> list[Listing]:
    nomes = _nomes_da_referencia(ref)
    return [
        anuncio
        for anuncio, acabamento in resolvidos
        if anuncio.set_code is not None
        and anuncio.set_code == ref.set_code
        and acabamento == ref.finish
        and normalize(anuncio.name) in nomes
    ]


def match(
    ref: PrintRef,
    candidates: Sequence[Listing],
    *,
    market_code: str | None = None,
) -> MatchResult:
    """Decide qual anúncio é a impressão pedida — ou recusa decidir."""
    if not candidates:
        return Unmatched("sem_candidatos")

    # O acabamento é resolvido uma vez só: chamar duas vezes duplicaria o log da
    # suposição para o mesmo anúncio.
    resolvidos: list[_Resolvido] = [
        (anuncio, _acabamento(anuncio, market_code)) for anuncio in candidates
    ]

    niveis: tuple[tuple[str, Callable[[], list[Listing]]], ...] = (
        ("numero_de_coletor", lambda: _por_numero_de_coletor(ref, resolvidos)),
        ("nome_e_edicao", lambda: _por_nome_e_edicao(ref, resolvidos)),
    )

    for nome_do_nivel, avaliar in niveis:
        sobreviventes = avaliar()
        if len(sobreviventes) == 1:
            logger.debug(
                "casamento_resolvido",
                market=market_code,
                nivel=nome_do_nivel,
                listing=sobreviventes[0].name,
            )
            return Matched(sobreviventes[0])
        if len(sobreviventes) > 1:
            logger.warning(
                "casamento_ambiguo",
                market=market_code,
                nivel=nome_do_nivel,
                candidatos=len(sobreviventes),
            )
            return Ambiguous(tuple(sobreviventes))

    return Unmatched("sem_correspondencia")
