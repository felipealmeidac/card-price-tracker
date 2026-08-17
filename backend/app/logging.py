"""Log estruturado em JSON, com redação de segredos no próprio logger.

Redigir no logger, e não em cada chamada, é o ponto central: assim, esquecer de
redigir num ponto do código não vaza nada. Hoje o projeto não tem credencial
alguma — todas as APIs usadas são abertas —, mas o processador é barato agora e
nunca é adicionado depois que a primeira credencial aparece.

Este módulo se chama ``logging`` dentro do pacote ``app``. Como o Python 3 usa
importação absoluta, ``import logging`` aqui dentro continua trazendo a biblioteca
padrão, e não este arquivo.
"""

import logging as logging_padrao
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

VALOR_REDIGIDO = "[REDACTED]"

# Casamos por substring, não por igualdade: 'access_token', 'DB_PASSWORD' e
# 'client_secret' também são segredo. Sub-redigir vaza; sobre-redigir apenas
# atrapalha a leitura — o erro mais barato é o segundo.
TERMOS_SENSIVEIS = ("password", "token", "secret", "api_key", "authorization")


def _e_sensivel(chave: Any) -> bool:
    if not isinstance(chave, str):
        return False
    normalizada = chave.casefold()
    return any(termo in normalizada for termo in TERMOS_SENSIVEIS)


def _redigir_valor(valor: Any) -> Any:
    """Percorre sequências e mapas trocando valores de chave sensível."""
    if isinstance(valor, Mapping):
        return _redigir_mapa(valor)
    if isinstance(valor, list):
        return [_redigir_valor(item) for item in valor]
    if isinstance(valor, tuple):
        return tuple(_redigir_valor(item) for item in valor)
    return valor


def _redigir_mapa(mapa: Mapping[str, Any]) -> dict[str, Any]:
    return {
        chave: VALOR_REDIGIDO if _e_sensivel(chave) else _redigir_valor(interno)
        for chave, interno in mapa.items()
    }


def redigir_segredos(
    logger: Any, nome_metodo: str, event_dict: MutableMapping[str, Any]
) -> Mapping[str, Any]:
    """Processador structlog: troca todo valor de chave sensível por ``[REDACTED]``.

    A assinatura ``(logger, nome_metodo, event_dict)`` é a que o structlog exige.
    O parâmetro é ``MutableMapping`` porque é isso que o structlog entrega — não
    necessariamente um ``dict``.
    """
    return _redigir_mapa(event_dict)


def configurar_logs(nivel: str = "INFO") -> None:
    """Configura o structlog para emitir uma linha JSON por evento no stdout.

    A ordem da cadeia importa: a redação roda **antes** do ``JSONRenderer``. Depois
    dele o evento já virou string, e o segredo teria escapado.
    """
    structlog.configure(
        processors=[
            # Contexto amarrado por requisição (ver vincular_id_de_requisicao).
            structlog.contextvars.merge_contextvars,
            structlog.processors.add_log_level,
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.processors.StackInfoRenderer(),
            structlog.processors.format_exc_info,
            redigir_segredos,
            structlog.processors.JSONRenderer(),
        ],
        wrapper_class=structlog.make_filtering_bound_logger(
            logging_padrao.getLevelName(nivel.upper())
        ),
        logger_factory=structlog.PrintLoggerFactory(),
        # Sem cache: reconfigurar precisa surtir efeito de verdade, seja para mudar
        # o nível em execução, seja para os testes não herdarem um logger antigo.
        cache_logger_on_first_use=False,
    )


def vincular_id_de_requisicao(request_id: str) -> None:
    """Amarra o id da requisição a todo evento emitido no contexto atual.

    Chamado na fronteira HTTP; a task 10 monta o middleware que gera o id.
    """
    structlog.contextvars.bind_contextvars(request_id=request_id)


def limpar_contexto() -> None:
    """Descarta o contexto amarrado — usar ao final de cada requisição."""
    structlog.contextvars.clear_contextvars()
