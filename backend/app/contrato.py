"""Exportação do contrato da API para ``backend/openapi.json``.

O arquivo gerado é a **entrada da interface**: a task 15 espelha nele os esquemas
zod que validam toda resposta antes de ela chegar a um componente. Por isso ele é
commitado — e por isso um teste cobra que o arquivo commitado seja idêntico ao
que a aplicação serve. Um contrato defasado é pior que contrato nenhum: ele
convence quem lê.

Uso, a partir de ``backend/``::

    python -m app.contrato
"""

import json
import sys
from pathlib import Path
from typing import Any

CAMINHO_PADRAO = Path(__file__).resolve().parents[1] / "openapi.json"


def gerar() -> dict[str, Any]:
    """O esquema OpenAPI que a aplicação serve neste momento."""
    from app.main import criar_app

    esquema: dict[str, Any] = criar_app().openapi()
    return esquema


def escrever(caminho: Path = CAMINHO_PADRAO) -> Path:
    """Grava o esquema formatado e estável entre execuções.

    ``sort_keys`` e a indentação fixa existem para que o diff de um commit
    mostre a mudança de contrato, e não um embaralhamento de chaves.
    """
    # newline="\n" explícito: no Windows o padrão traduziria para CRLF e o
    # arquivo mudaria de conteúdo conforme a máquina que o gerou, contra a regra
    # de fim de linha do repositório.
    caminho.write_text(
        json.dumps(gerar(), indent=2, ensure_ascii=False, sort_keys=True) + "\n",
        encoding="utf-8",
        newline="\n",
    )
    return caminho


if __name__ == "__main__":
    destino = escrever()
    print(f"contrato exportado para {destino}", file=sys.stderr)
