"""Persistência das recusas de casamento.

Guardar a recusa é o que torna visível uma quebra sistemática de parser: uma
sequência delas na mesma loja significa que o HTML mudou. Sem esse registro, o
sintoma seria apenas "a loja parou de aparecer nas comparações", sem causa.

A linha aponta para um **mercado**, não para um provedor: a recusa pertence à
vitrine cujo anúncio não casou.

Nada aqui propaga exceção. Contabilidade que falha não pode abortar a busca de
preço que a gerou — perder o registro de uma recusa custa diagnóstico; perder a
busca custa a funcionalidade.
"""

import json
from collections.abc import Callable, Sequence
from typing import Any

import structlog

from app.db.models import MatchFailure
from app.matching.matcher import Ambiguous, Matched, MatchResult, Unmatched
from app.sources.base import Listing

logger = structlog.get_logger(__name__)

MOTIVO_SEM_CORRESPONDENCIA = "unmatched"
MOTIVO_AMBIGUO = "ambiguous"


def _resumir(anuncio: Listing) -> dict[str, Any]:
    """Resumo serializável de um anúncio.

    ``amount`` vira string: JSON não tem decimal exato, e converter para float
    trairia o princípio de nunca representar dinheiro em ponto flutuante.
    """
    return {
        "name": anuncio.name,
        "set_code": anuncio.set_code,
        "set_name": anuncio.set_name,
        "collector_number": anuncio.collector_number,
        "finish": anuncio.finish,
        "amount": str(anuncio.amount),
        "currency": anuncio.currency,
        "url": anuncio.url,
    }


def _payload(detalhe: str, candidatos: Sequence[Listing]) -> str:
    """Carga da coluna ``candidates_json``.

    Guarda também o ``detail``, que separa "a loja não devolveu nada" de
    "devolveu e nada casou" — parser quebrado e casamento frouxo são problemas
    diferentes, e sem essa distinção os dois viram a mesma linha.
    """
    return json.dumps(
        {"detail": detalhe, "candidates": [_resumir(a) for a in candidatos]},
        ensure_ascii=False,
    )


async def registrar_recusa(
    fabrica_de_sessoes: Callable[[], Any],
    *,
    print_id: int,
    market_id: int,
    resultado: MatchResult,
) -> None:
    """Grava a recusa, quando houver. Um casamento bem-sucedido não gera linha."""
    if isinstance(resultado, Matched):
        return

    if isinstance(resultado, Unmatched):
        motivo = MOTIVO_SEM_CORRESPONDENCIA
        conteudo = _payload(resultado.reason, ())
    elif isinstance(resultado, Ambiguous):
        motivo = MOTIVO_AMBIGUO
        conteudo = _payload(MOTIVO_AMBIGUO, resultado.candidates)
    else:  # pragma: no cover - guarda contra um MatchResult novo sem tratamento
        raise TypeError(f"resultado de casamento inesperado: {type(resultado)!r}")

    try:
        async with fabrica_de_sessoes() as sessao:
            sessao.add(
                MatchFailure(
                    print_id=print_id,
                    market_id=market_id,
                    reason=motivo,
                    candidates_json=conteudo,
                )
            )
            await sessao.commit()
    except Exception as erro:
        # Deliberadamente engolida: ver o docstring do módulo.
        logger.error(
            "falha_ao_registrar_recusa",
            print_id=print_id,
            market_id=market_id,
            reason=motivo,
            motivo_da_falha=str(erro),
        )
        return

    logger.info(
        "recusa_de_casamento_registrada",
        print_id=print_id,
        market_id=market_id,
        reason=motivo,
    )
