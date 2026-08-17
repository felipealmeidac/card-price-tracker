"""Testes do log estruturado e da redação de segredos.

A redação é um controle de segurança: ela roda no logger, não em cada chamada,
justamente para que esquecer de redigir num ponto do código não vaze nada.
"""

import json

import structlog


def test_saida_e_uma_linha_json_por_evento(capsys) -> None:
    """R12.1: uma linha JSON por evento, no stdout."""
    from app.logging import configurar_logs

    configurar_logs()
    structlog.get_logger().info("busca_concluida", carta="Lightning Bolt", fontes=3)

    saida = capsys.readouterr().out.strip()

    assert saida.count("\n") == 0, "esperava exatamente uma linha"
    registro = json.loads(saida)
    assert registro["event"] == "busca_concluida"
    assert registro["carta"] == "Lightning Bolt"
    assert registro["fontes"] == 3
    # Nível e horário entram sozinhos: sem eles o log não serve para diagnóstico.
    assert registro["level"] == "info"
    assert "timestamp" in registro


def test_redige_chave_sensivel_no_topo() -> None:
    from app.logging import redigir_segredos

    resultado = redigir_segredos(
        None, "info", {"event": "login", "password": "hunter2"}
    )

    assert resultado["password"] == "[REDACTED]"
    assert resultado["event"] == "login"


def test_redige_chave_sensivel_aninhada() -> None:
    from app.logging import redigir_segredos

    entrada = {
        "event": "chamada_externa",
        "requisicao": {
            "headers": {"authorization": "Bearer abc123"},
            "host": "api.scryfall.com",
        },
    }

    resultado = redigir_segredos(None, "info", entrada)

    assert resultado["requisicao"]["headers"]["authorization"] == "[REDACTED]"
    assert resultado["requisicao"]["host"] == "api.scryfall.com"


def test_preserva_chaves_nao_sensiveis() -> None:
    from app.logging import redigir_segredos

    entrada = {
        "event": "coleta",
        "provider": "ligamagic",
        "print_id": 42,
        "elapsed_ms": 1234,
        "preco_brl": "12.50",
    }

    resultado = redigir_segredos(None, "info", dict(entrada))

    assert resultado == entrada


def test_redige_variacoes_do_nome_da_chave() -> None:
    """Casar por substring: 'access_token' e 'DB_PASSWORD' também são segredo.

    Sub-redigir vaza; sobre-redigir só atrapalha a leitura. O erro mais barato
    é o segundo.
    """
    from app.logging import redigir_segredos

    entrada = {
        "access_token": "abc",
        "DB_PASSWORD": "xyz",
        "api_key_id": "k-1",
        "client_secret": "s",
        "token_expiry_ms": 900,
    }

    resultado = redigir_segredos(None, "info", entrada)

    assert all(valor == "[REDACTED]" for valor in resultado.values()), resultado


def test_redige_dentro_de_lista_de_dicionarios() -> None:
    """Uma lista de itens é forma comum de log; o segredo não pode escapar por ela."""
    from app.logging import redigir_segredos

    entrada = {
        "fontes": [{"nome": "scryfall", "api_key": "segredo"}, {"nome": "mypcards"}]
    }

    resultado = redigir_segredos(None, "info", entrada)

    assert resultado["fontes"][0]["api_key"] == "[REDACTED]"
    assert resultado["fontes"][0]["nome"] == "scryfall"
    assert resultado["fontes"][1] == {"nome": "mypcards"}


def test_segredo_nao_sobrevive_ate_a_saida(capsys) -> None:
    """Prova de ponta a ponta: o valor bruto não aparece no stdout."""
    from app.logging import configurar_logs

    configurar_logs()
    structlog.get_logger().warning(
        "falha_de_autenticacao", authorization="Bearer super-secreto-123"
    )

    saida = capsys.readouterr().out

    assert "super-secreto-123" not in saida
    assert json.loads(saida.strip())["authorization"] == "[REDACTED]"
