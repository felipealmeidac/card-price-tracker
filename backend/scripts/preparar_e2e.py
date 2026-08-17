"""Prepara um banco determinístico para a suíte ponta a ponta.

Três razões para este arquivo existir:

**A aplicação não prepara o próprio banco.** O ciclo de vida monta os componentes
e assume que o esquema já está lá. Aqui as migrações rodam de verdade
(``alembic upgrade head``), o que faz o E2E provar de quebra que elas produzem um
esquema em que a aplicação sobe — coisa que nenhum teste cobria.

**A suíte não pode depender da rede.** Os provedores ao vivo entram em quarentena
já na carga: o cliente HTTP checa a quarentena **antes** de tudo e recusa na
hora, sem requisição e sem retentativa. Assim a comparação é rápida e idêntica
com ou sem internet, e cada mercado ainda recebe um status — que é justamente o
que o E2E existe para vigiar.

**A busca precisa achar algo localmente.** Uma carta semeada evita que a busca
saia para o Scryfall no primeiro caractere.

Uso, a partir de ``backend/``::

    python -m scripts.preparar_e2e caminho/para/e2e.db
"""

import asyncio
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

RAIZ = Path(__file__).resolve().parents[1]
# Longa de propósito: a quarentena precisa durar mais que a suíte inteira.
DURACAO_DA_QUARENTENA = timedelta(days=3650)
PROVEDORES_SILENCIADOS = ("scryfall", "pokemontcg", "riftscribe", "fx")


def _url(caminho: Path) -> str:
    return f"sqlite+aiosqlite:///{caminho.as_posix()}"


async def _semear(caminho: Path) -> int:
    from sqlalchemy import select, update

    from app.config import Settings
    from app.db.engine import criar_engine, criar_fabrica_de_sessoes
    from app.db.models import Card, Game, Print, Provider, agora_utc
    from app.db.seed import semear
    from app.logging import configurar_logs

    # Só erros: a saída deste script é lida por quem chamou, e o log da carga
    # se misturaria ao id da impressão que ele imprime.
    configurar_logs("ERROR")
    engine = criar_engine(_url(caminho))
    fabrica = criar_fabrica_de_sessoes(engine)
    configuracoes = Settings()

    try:
        async with fabrica() as sessao:
            await semear(sessao, configuracoes)

            jogo = (
                await sessao.execute(select(Game).where(Game.code == "MTG"))
            ).scalar_one()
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

            # Quarentena: o cliente recusa antes de qualquer byte sair.
            await sessao.execute(
                update(Provider)
                .where(Provider.code.in_(PROVEDORES_SILENCIADOS))
                .values(disabled_until=agora_utc() + DURACAO_DA_QUARENTENA)
            )

            await sessao.commit()
            return int(impressao.id)
    finally:
        await engine.dispose()


def _apagar(caminho: Path, tentativas: int = 25, intervalo: float = 0.2) -> None:
    """Apaga o banco e os arquivos WAL, esperando um handle que ainda solta.

    No Windows o processo anterior segura o arquivo por um instante depois de
    encerrar, e apagar nesse instante levanta WinError 32. É transitório: quem
    espera um pouco consegue. Falhar de primeira tornaria a suíte dependente do
    tempo que o uvicorn leva para morrer.
    """
    alvos = [caminho, *(caminho.with_name(caminho.name + s) for s in ("-wal", "-shm"))]

    for restantes in range(tentativas, 0, -1):
        presos = []
        for alvo in alvos:
            try:
                alvo.unlink(missing_ok=True)
            except PermissionError:
                presos.append(alvo)
        if not presos:
            return
        if restantes == 1:
            nomes = ", ".join(a.name for a in presos)
            raise RuntimeError(
                f"não foi possível apagar {nomes}: outro processo ainda os "
                "mantém abertos. Encerre o coletor e tente de novo."
            )
        time.sleep(intervalo)


def preparar(caminho: Path) -> int:
    """Cria, migra e semeia o banco. Devolve o id da impressão de teste."""
    caminho.parent.mkdir(parents=True, exist_ok=True)
    _apagar(caminho)

    # As migrações rodam pelo caminho real, e não por create_all: um esquema
    # gerado de outro jeito não provaria que as migrações funcionam.
    resultado = subprocess.run(
        [sys.executable, "-m", "alembic", "upgrade", "head"],
        cwd=RAIZ,
        env={**_ambiente(caminho)},
        capture_output=True,
        text=True,
    )
    if resultado.returncode != 0:
        raise RuntimeError(
            f"alembic upgrade head falhou:\n{resultado.stdout}\n{resultado.stderr}"
        )

    return asyncio.run(_semear(caminho))


def _ambiente(caminho: Path) -> dict[str, str]:
    import os

    return {**os.environ, "CPT_DATABASE_URL": _url(caminho)}


if __name__ == "__main__":
    destino = Path(sys.argv[1] if len(sys.argv) > 1 else RAIZ / "e2e.db").resolve()
    import os

    os.environ["CPT_DATABASE_URL"] = _url(destino)
    print(preparar(destino))
