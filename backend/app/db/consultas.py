"""Consultas de leitura usadas por mais de um serviço.

Montar a ``PrintRef`` é a que mais importa aqui: comparação e coletor precisam
exatamente da mesma referência, e um campo novo em ``PrintRef`` acrescentado em
só um dos dois faria as duas metades do sistema pedirem preços de coisas
sutilmente diferentes.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select

from app.db.models import Card, Game, Print
from app.services.erros import ImpressaoDesconhecida
from app.sources.base import GameCode, PrintRef


@dataclass(frozen=True, slots=True)
class ImpressaoResolvida:
    ref: PrintRef
    game_id: int
    game: GameCode


async def referencia_da_impressao(
    fabrica_de_sessoes: Callable[[], Any], print_id: int
) -> ImpressaoResolvida:
    """A referência da impressão. Levanta nomeando o id quando ela não existe."""
    consulta = (
        select(Print, Card, Game)
        .join(Card, Card.id == Print.card_id)
        .join(Game, Game.id == Card.game_id)
        .where(Print.id == print_id)
    )
    async with fabrica_de_sessoes() as sessao:
        linha = (await sessao.execute(consulta)).first()

    if linha is None:
        raise ImpressaoDesconhecida(f"impressão {print_id} não encontrada")

    impressao, carta, jogo = linha
    return ImpressaoResolvida(
        ref=PrintRef(
            game=GameCode(jogo.code),
            name_en=carta.name_en,
            name_pt=carta.name_pt,
            set_code=impressao.set_code,
            collector_number=impressao.collector_number,
            language=impressao.language,
            finish=impressao.finish,
        ),
        game_id=jogo.id,
        game=GameCode(jogo.code),
    )
