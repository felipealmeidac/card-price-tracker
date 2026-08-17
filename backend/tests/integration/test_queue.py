"""Testes da fila de coleta.

A fila é o que faz o ritmo sobreviver a um reinício: sem ela, um processo novo
não saberia o que já pediu nem o que ainda deve pedir, e dispararia tudo de uma
vez contra lojas que declaram Crawl-delay de 360 segundos.
"""

import pytest


async def test_enfileira_uma_tarefa_por_fonte(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    enfileirados = await enfileirar(
        fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall", "ligamagic"]
    )

    assert sorted(enfileirados) == ["ligamagic", "scryfall"]
    tarefas = (await semeado.execute(select(CollectionTask))).scalars().all()
    assert len(tarefas) == 2
    assert {t.status for t in tarefas} == {"pending"}


async def test_nao_duplica_tarefa_ja_pendente(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Duas inclusões seguidas não viram duas requisições à mesma loja."""
    from sqlalchemy import func, select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])
    segunda = await enfileirar(
        fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"]
    )

    assert segunda == []
    total = await semeado.scalar(select(func.count()).select_from(CollectionTask))
    assert total == 1


async def test_tarefa_em_execucao_tambem_bloqueia_duplicata(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Já estar sendo coletada conta tanto quanto estar na fila."""
    from sqlalchemy import select, update

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])
    await semeado.execute(update(CollectionTask).values(status="running"))
    await semeado.commit()

    assert (
        await enfileirar(
            fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"]
        )
        == []
    )
    tarefas = (await semeado.execute(select(CollectionTask))).scalars().all()
    assert len(tarefas) == 1


async def test_tarefa_concluida_nao_bloqueia_nova(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """A coleta de ontem não pode impedir a de hoje."""
    from sqlalchemy import func, select, update

    from app.collector.queue import enfileirar
    from app.db.models import CollectionTask

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])
    await semeado.execute(update(CollectionTask).values(status="done"))
    await semeado.commit()

    assert await enfileirar(
        fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"]
    ) == ["scryfall"]
    total = await semeado.scalar(select(func.count()).select_from(CollectionTask))
    assert total == 2


async def test_prioridade_vem_antes_da_idade(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """R6.2: uma carta recém-incluída não espera atrás da varredura noturna."""
    from app.collector.queue import (
        PRIORIDADE_DIARIA,
        PRIORIDADE_IMEDIATA,
        enfileirar,
        proxima_pendente,
    )

    await enfileirar(
        fabrica_de_sessoes,
        print_id=impressao_mtg,
        codigos=["ligamagic"],
        priority=PRIORIDADE_DIARIA,
    )
    await enfileirar(
        fabrica_de_sessoes,
        print_id=impressao_mtg,
        codigos=["scryfall"],
        priority=PRIORIDADE_IMEDIATA,
    )

    proxima = await proxima_pendente(fabrica_de_sessoes)
    assert proxima is not None
    assert proxima.provider_code == "scryfall"


async def test_mesma_prioridade_respeita_a_ordem_de_chegada(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from app.collector.queue import enfileirar, proxima_pendente

    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["ligamagic"])
    await enfileirar(fabrica_de_sessoes, print_id=impressao_mtg, codigos=["scryfall"])

    proxima = await proxima_pendente(fabrica_de_sessoes)
    assert proxima is not None
    assert proxima.provider_code == "ligamagic"


async def test_fila_vazia_devolve_none(semeado, fabrica_de_sessoes) -> None:
    from app.collector.queue import proxima_pendente

    assert await proxima_pendente(fabrica_de_sessoes) is None


async def test_provedor_desconhecido_e_recusado(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    """Enfileirar silenciosamente para um provedor inexistente esconderia o erro."""
    from app.collector.queue import FalhaAoEnfileirar, enfileirar

    with pytest.raises(FalhaAoEnfileirar, match="inexistente"):
        await enfileirar(
            fabrica_de_sessoes, print_id=impressao_mtg, codigos=["inexistente"]
        )


async def test_falha_de_escrita_sobe_embrulhada(semeado, impressao_mtg) -> None:
    """R12.3: a falha sobe com contexto, não como um erro cru do driver."""
    from app.collector.queue import FalhaAoEnfileirar, enfileirar

    class _FabricaQuebrada:
        def __call__(self):
            return self

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def execute(self, *args, **kwargs):
            raise RuntimeError("banco fora do ar")

    with pytest.raises(FalhaAoEnfileirar) as capturado:
        await enfileirar(
            _FabricaQuebrada(), print_id=impressao_mtg, codigos=["scryfall"]
        )

    assert capturado.value.__cause__ is not None
    assert "banco fora do ar" in str(capturado.value.__cause__)


async def test_a_tarefa_guarda_o_run_que_a_originou(
    semeado, fabrica_de_sessoes, impressao_mtg
) -> None:
    from sqlalchemy import select

    from app.collector.queue import enfileirar
    from app.db.models import CollectionRun, CollectionTask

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

    tarefa = (await semeado.execute(select(CollectionTask))).scalar_one()
    assert tarefa.run_id == execucao.id
