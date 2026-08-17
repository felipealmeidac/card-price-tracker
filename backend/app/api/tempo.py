"""Instantes na fronteira da API: sempre com fuso explícito.

O banco guarda UTC **sem** fuso (decisão da task 3: SQLite não preserva
``tzinfo``, e um campo half-aware seria pior que um consistentemente ingênuo).
Serializar esse valor cru produziria ``"2026-08-17T16:41:03"`` — uma hora sem
zona, que o JavaScript interpreta como **hora local**. No Brasil isso adianta
todo carimbo em três horas: o eixo do gráfico de histórico, o "coletado em" de
cada linha e a idade da taxa de câmbio, todos errados e todos plausíveis.

A ambiguidade se resolve onde ela importa — na saída. O valor continua ingênuo
no banco e vira ``"...Z"`` no JSON, que é o que RFC 3339 exige e o que qualquer
consumidor espera de um campo ``format: date-time``.
"""

from datetime import UTC, datetime
from typing import Annotated

from pydantic import PlainSerializer


def marcar_utc(valor: datetime) -> datetime:
    """Carimba UTC num instante ingênuo. Um já ciente passa intacto."""
    return valor if valor.tzinfo is not None else valor.replace(tzinfo=UTC)


# Devolve datetime, e não string, de propósito: assim o esquema publicado
# continua sendo `format: date-time` em vez de virar texto sem formato.
InstanteUtc = Annotated[
    datetime, PlainSerializer(marcar_utc, return_type=datetime)
]
