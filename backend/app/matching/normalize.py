"""Normalização de nomes de carta para comparação.

Função pura, sem I/O: é chamada tanto ao gravar o catálogo quanto ao casar um
anúncio, e as duas chamadas precisam produzir exatamente a mesma forma.

A pontuação é **removida**, não trocada por espaço. Assim "Sol'Kanar" e
"SolKanar" convergem — a grafia sem apóstrofo é a variação que aparece nas
vitrines, enquanto trocar por espaço só ajudaria quem escrevesse "Sol Kanar".
"""

import re
import unicodedata

# Tudo que não for letra, dígito, sublinhado ou espaço.
_PONTUACAO = re.compile(r"[^\w\s]", flags=re.UNICODE)
_ESPACOS = re.compile(r"\s+")


def normalize(nome: str) -> str:
    """Reduz um nome à forma usada nas comparações.

    Ordem: decompõe em NFKD, descarta as marcas combinantes (é o que remove o
    acento sem tocar na letra), unifica a caixa, remove pontuação e colapsa
    espaços. A operação é idempotente — importa porque o resultado é gravado no
    banco e depois comparado contra um nome recém-normalizado.
    """
    decomposto = unicodedata.normalize("NFKD", nome)
    sem_acento = "".join(c for c in decomposto if not unicodedata.combining(c))
    sem_pontuacao = _PONTUACAO.sub("", sem_acento.casefold())
    return _ESPACOS.sub(" ", sem_pontuacao).strip()
