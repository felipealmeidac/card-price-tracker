"""Fila de coleta persistida.

Persistir a **intenção** de coletar, e não só o resultado, é o que faz o ritmo
sobreviver a um reinício. Um coletor que guardasse a fila em memória voltaria
sem saber o que já pediu e dispararia tudo de uma vez — contra lojas que
declaram Crawl-delay de 360 segundos, isso é o caminho curto para o bloqueio.

``priority`` menor roda antes: uma carta recém-incluída na lista de desejos não
espera atrás da varredura noturna inteira (R6.2).
"""

from collections.abc import Callable, Iterable
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select

from app.db.models import CollectionTask, Provider

logger = structlog.get_logger(__name__)

PRIORIDADE_IMEDIATA = 0
PRIORIDADE_DIARIA = 10

# Uma tarefa nesses estados já cobre a coleta: enfileirar outra igual só
# gastaria uma requisição a mais contra o mesmo orçamento de ritmo.
ESTADOS_ATIVOS = ("pending", "running")


class FalhaAoEnfileirar(RuntimeError):
    """Não foi possível registrar a intenção de coleta."""


@dataclass(frozen=True, slots=True)
class TarefaPendente:
    """Uma tarefa pronta para executar.

    É um retrato, e não a linha do ORM: a sessão que a leu já fechou, e um
    objeto desligado estouraria ao ter um atributo lido depois.
    """

    id: int
    print_id: int
    provider_id: int
    provider_code: str
    run_id: int | None
    attempts: int


async def enfileirar(
    fabrica_de_sessoes: Callable[[], Any],
    *,
    print_id: int,
    codigos: Iterable[str],
    priority: int = PRIORIDADE_DIARIA,
    run_id: int | None = None,
) -> list[str]:
    """Cria uma tarefa por fonte. Devolve os códigos realmente enfileirados."""
    solicitados = list(dict.fromkeys(codigos))
    if not solicitados:
        return []

    try:
        async with fabrica_de_sessoes() as sessao:
            consulta = select(Provider.id, Provider.code).where(
                Provider.code.in_(solicitados)
            )
            por_codigo = {
                codigo: id_ for id_, codigo in (await sessao.execute(consulta)).all()
            }

            ausentes = sorted(c for c in solicitados if c not in por_codigo)
            if ausentes:
                # Enfileirar em silêncio para um provedor que não existe criaria
                # uma coleta que nunca acontece, sem nada indicando por quê.
                raise FalhaAoEnfileirar(
                    f"provedor sem linha na base: {', '.join(ausentes)}"
                )

            ja_ativos = set(
                (
                    await sessao.execute(
                        select(CollectionTask.provider_id).where(
                            CollectionTask.print_id == print_id,
                            CollectionTask.status.in_(ESTADOS_ATIVOS),
                        )
                    )
                )
                .scalars()
                .all()
            )

            criados: list[str] = []
            for codigo in solicitados:
                id_do_provedor = por_codigo[codigo]
                if id_do_provedor in ja_ativos:
                    continue
                sessao.add(
                    CollectionTask(
                        run_id=run_id,
                        print_id=print_id,
                        provider_id=id_do_provedor,
                        priority=priority,
                        status="pending",
                    )
                )
                criados.append(codigo)

            await sessao.commit()
    except FalhaAoEnfileirar:
        raise
    except Exception as erro:
        logger.error(
            "falha_ao_enfileirar",
            print_id=print_id,
            provedores=solicitados,
            motivo=str(erro),
        )
        raise FalhaAoEnfileirar(
            f"não foi possível enfileirar a coleta da impressão {print_id}"
        ) from erro

    if criados:
        logger.info(
            "coleta_enfileirada",
            print_id=print_id,
            provedores=criados,
            priority=priority,
            run_id=run_id,
        )
    return criados


async def proxima_pendente(
    fabrica_de_sessoes: Callable[[], Any],
) -> TarefaPendente | None:
    """A próxima tarefa a executar: prioridade, depois idade, depois ordem."""
    consulta = (
        select(CollectionTask, Provider.code)
        .join(Provider, Provider.id == CollectionTask.provider_id)
        .where(CollectionTask.status == "pending")
        # O id no fim desempata quando dois pedidos caem no mesmo instante — o
        # relógio do Windows tem resolução grossa o bastante para isso ocorrer.
        .order_by(
            CollectionTask.priority,
            CollectionTask.requested_at,
            CollectionTask.id,
        )
        .limit(1)
    )
    async with fabrica_de_sessoes() as sessao:
        linha = (await sessao.execute(consulta)).first()

    if linha is None:
        return None

    tarefa, codigo_do_provedor = linha
    return TarefaPendente(
        id=tarefa.id,
        print_id=tarefa.print_id,
        provider_id=tarefa.provider_id,
        provider_code=codigo_do_provedor,
        run_id=tarefa.run_id,
        attempts=tarefa.attempts,
    )
