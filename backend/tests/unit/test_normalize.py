"""Testes da normalização de nomes de carta.

É a base do casamento por nome: a loja brasileira escreve "Anjo da Redenção" e a
API internacional "Angel of Redemption", mas a mesma loja também pode escrever
"anjo da redencao" sem acento. Reduzir tudo a uma forma comparável é o que torna
o nível 2 do casamento possível.
"""


def test_acentos_sao_removidos() -> None:
    from app.matching.normalize import normalize

    assert normalize("Anjo da Redenção") == normalize("anjo da redencao")
    assert normalize("Anjo da Redenção") == "anjo da redencao"


def test_caixa_e_unificada() -> None:
    from app.matching.normalize import normalize

    assert normalize("Rajada de Fogo") == normalize("rajada de fogo")


def test_pontuacao_e_descartada() -> None:
    """Removida, não trocada por espaço — é o que o ToDo especifica."""
    from app.matching.normalize import normalize

    assert normalize("Sol'Kanar the Swamp King") == "solkanar the swamp king"
    assert normalize("Jace, the Mind Sculptor") == "jace the mind sculptor"


def test_espacos_repetidos_colapsam() -> None:
    from app.matching.normalize import normalize

    assert normalize("  Lightning   Bolt  ") == "lightning bolt"


def test_carta_dividida_vira_um_nome_so() -> None:
    """"Fire // Ice" e "Fire / Ice" precisam chegar ao mesmo lugar."""
    from app.matching.normalize import normalize

    assert normalize("Fire // Ice") == "fire ice"
    assert normalize("Fire / Ice") == "fire ice"


def test_string_vazia_retorna_vazia() -> None:
    from app.matching.normalize import normalize

    assert normalize("") == ""
    assert normalize("   ") == ""


def test_digitos_sobrevivem() -> None:
    """Alguns nomes carregam números — descartá-los apagaria informação."""
    from app.matching.normalize import normalize

    assert normalize("Borrowing 100,000 Arrows") == "borrowing 100000 arrows"


def test_normalizacao_e_idempotente() -> None:
    """Normalizar duas vezes precisa dar o mesmo resultado.

    Importa porque o nome normalizado é gravado no banco e comparado depois
    contra um recém-normalizado.
    """
    from app.matching.normalize import normalize

    for nome in ("Anjo da Redenção", "Sol'Kanar", "  Fire // Ice  ", ""):
        uma_vez = normalize(nome)
        assert normalize(uma_vez) == uma_vez
