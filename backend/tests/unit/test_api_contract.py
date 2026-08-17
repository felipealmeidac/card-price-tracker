"""Verificação do contrato da API contra o design.

Este arquivo existe por causa de uma classe de falha específica: um campo que a
interface lê e a API nunca envia. Sem esta verificação, o erro só aparece quando
alguém abre a tela — e aparece como `undefined`, não como erro.

O contrato publicado é ``backend/openapi.json``, que a task 15 espelha em
esquemas zod. Um arquivo commitado que divergisse do que a aplicação serve seria
pior que nenhum, então o primeiro teste é justamente o de frescor.

Os nomes de classe são em português, por decisão do projeto; os nomes de tipo do
design são em inglês. ``ESQUEMAS`` é a ponte entre os dois — e é verificada, em
vez de ficar só na cabeça de quem escreveu.
"""

import json
from pathlib import Path
from typing import Any

import pytest

RAIZ_DO_BACKEND = Path(__file__).resolve().parents[2]
CAMINHO_DO_CONTRATO = RAIZ_DO_BACKEND / "openapi.json"

# Tipo do design.md -> esquema servido.
ESQUEMAS = {
    "QuoteRow": "LinhaResposta",
    "FxInfo": "CambioResposta",
    "SourceFailure": "FalhaResposta",
    "Series": "SerieResposta",
}

# Todo campo que a QuoteRow declara, e se ele pode chegar nulo.
CAMPOS_DA_QUOTE_ROW: dict[str, bool] = {
    "market": False,
    "provider": False,
    "kind": False,
    "status": False,
    "amount": True,
    "currency": True,
    "amount_brl": True,
    "fx_rate": True,
    "fx_stale": False,
    "collected_at": True,
    "stale": False,
    "listing_url": True,
    "failure_reason": True,
}

# Seis, e não cinco: `unavailable` foi acrescentado na task 11 para nomear o
# mercado ligado a um provedor sem integração, estado que nenhuma das outras
# cinco palavras descrevia sem mentir.
STATUS_DOCUMENTADOS = {
    "priced",
    "not_found",
    "not_collected_yet",
    "collection_in_progress",
    "failed",
    "unavailable",
}

TIPOS_DE_FONTE = {"live", "collection_only"}

# Toda operação da tabela de API do design, com o prefixo real.
OPERACOES_DOCUMENTADAS = {
    ("get", "/api/health"),
    ("get", "/api/games"),
    ("get", "/api/search"),
    ("get", "/api/prints/{print_id}"),
    ("get", "/api/prints/{print_id}/quotes"),
    ("get", "/api/prints/{print_id}/history"),
    ("get", "/api/wishlist"),
    ("post", "/api/wishlist"),
    ("delete", "/api/wishlist/{print_id}"),
    ("post", "/api/collect"),
    ("get", "/api/collect/runs"),
    ("get", "/api/sources"),
    ("get", "/api/fx"),
}


def _servido() -> dict[str, Any]:
    from app.main import criar_app

    esquema: dict[str, Any] = criar_app().openapi()
    return esquema


def _definicao(esquema: dict[str, Any], tipo_do_design: str) -> dict[str, Any]:
    nome = ESQUEMAS[tipo_do_design]
    definicoes = esquema["components"]["schemas"]
    assert nome in definicoes, (
        f"o esquema {nome} (contrato {tipo_do_design}) não é servido; "
        f"servidos: {sorted(definicoes)}"
    )
    definicao: dict[str, Any] = definicoes[nome]
    return definicao


def _resolver(esquema: dict[str, Any], propriedade: dict[str, Any]) -> dict[str, Any]:
    """Segue um ``$ref`` até a definição que ele aponta."""
    referencia = propriedade.get("$ref")
    if referencia is None:
        return propriedade
    nome = referencia.rsplit("/", 1)[-1]
    resolvida: dict[str, Any] = esquema["components"]["schemas"][nome]
    return resolvida


def _permite_nulo(propriedade: dict[str, Any]) -> bool:
    if propriedade.get("type") == "null":
        return True
    return any(
        alternativa.get("type") == "null"
        for alternativa in propriedade.get("anyOf", [])
    )


def _ausentes(definicao: dict[str, Any], esperados: dict[str, bool]) -> list[str]:
    """Os campos do contrato que o esquema servido não declara."""
    return sorted(set(esperados) - set(definicao.get("properties", {})))


def test_o_arquivo_de_contrato_existe() -> None:
    """A task 15 espelha este arquivo — ele precisa estar no repositório."""
    assert CAMINHO_DO_CONTRATO.exists(), (
        f"{CAMINHO_DO_CONTRATO} não existe; gere com "
        "`python -m app.contrato` a partir de backend/"
    )


def test_o_contrato_commitado_reflete_o_que_a_aplicacao_serve() -> None:
    """Um contrato desatualizado engana quem confia nele.

    Este teste transforma "mudei uma rota e esqueci de exportar" numa falha de
    suíte, em vez de num campo que some da interface semanas depois.
    """
    gravado = json.loads(CAMINHO_DO_CONTRATO.read_text(encoding="utf-8"))

    assert gravado == _servido(), (
        "openapi.json está defasado em relação às rotas atuais; "
        "regenere com `python -m app.contrato` a partir de backend/"
    )


def test_todo_campo_da_quote_row_e_servido() -> None:
    """R2.1 e R5.17: nenhum campo do contrato pode faltar no esquema."""
    esquema = _servido()
    definicao = _definicao(esquema, "QuoteRow")

    faltando = _ausentes(definicao, CAMPOS_DA_QUOTE_ROW)
    assert not faltando, f"campos do QuoteRow ausentes no esquema: {faltando}"


def test_todo_campo_da_quote_row_e_obrigatorio() -> None:
    """A chave chega sempre, mesmo quando o valor é nulo.

    É a diferença entre `linha.amount === null` e `linha.amount === undefined`:
    a primeira é um estado previsto, a segunda é um contrato quebrado.
    """
    definicao = _definicao(_servido(), "QuoteRow")
    obrigatorios = set(definicao.get("required", []))

    opcionais = sorted(set(CAMPOS_DA_QUOTE_ROW) - obrigatorios)
    assert not opcionais, f"campos do QuoteRow que podem não vir: {opcionais}"


def test_a_nulabilidade_de_cada_campo_bate_com_o_contrato() -> None:
    esquema = _servido()
    propriedades = _definicao(esquema, "QuoteRow")["properties"]

    divergentes = {
        campo: (_permite_nulo(propriedades[campo]), esperado)
        for campo, esperado in CAMPOS_DA_QUOTE_ROW.items()
        if _permite_nulo(propriedades[campo]) is not esperado
    }
    assert not divergentes, (
        "nulabilidade divergente (servido, esperado): " f"{divergentes}"
    )


def test_status_enumera_exatamente_os_seis_documentados() -> None:
    """Um `status` como string livre não é contrato — é sugestão.

    Enumerado, o esquema publicado obriga a interface a tratar os seis casos, e
    um sétimo estado futuro aparece como quebra de contrato, não como linha em
    branco na tela.
    """
    esquema = _servido()
    propriedades = _definicao(esquema, "QuoteRow")["properties"]
    definicao = _resolver(esquema, propriedades["status"])

    servidos = set(definicao.get("enum", []))
    assert servidos == STATUS_DOCUMENTADOS, (
        f"faltando: {sorted(STATUS_DOCUMENTADOS - servidos)}; "
        f"não documentados: {sorted(servidos - STATUS_DOCUMENTADOS)}"
    )


def test_kind_enumera_os_dois_tipos_de_fonte() -> None:
    """R2.2: ao vivo ou só-coleta, sem terceira possibilidade."""
    esquema = _servido()
    propriedades = _definicao(esquema, "QuoteRow")["properties"]
    definicao = _resolver(esquema, propriedades["kind"])

    assert set(definicao.get("enum", [])) == TIPOS_DE_FONTE


def test_o_envelope_de_cambio_e_de_falha_seguem_o_design() -> None:
    """FxInfo e SourceFailure ganharam forma na task 11; aqui elas são cobradas."""
    esquema = _servido()

    cambio = _definicao(esquema, "FxInfo")
    assert "rates" in cambio["properties"]

    falha = _definicao(esquema, "SourceFailure")
    assert set(falha["properties"]) == {"provider", "markets", "reason"}

    serie = _definicao(esquema, "Series")
    assert set(serie["properties"]) == {"market", "points"}


def test_toda_operacao_do_design_e_servida() -> None:
    """Uma rota documentada e não servida quebra a interface no primeiro clique."""
    caminhos = _servido()["paths"]
    servidas = {
        (metodo, caminho)
        for caminho, operacoes in caminhos.items()
        for metodo in operacoes
    }

    faltando = sorted(OPERACOES_DOCUMENTADAS - servidas)
    assert not faltando, f"operações documentadas e não servidas: {faltando}"


def test_nao_ha_operacao_servida_fora_do_design() -> None:
    """O contrário também importa: rota não documentada é superfície invisível."""
    caminhos = _servido()["paths"]
    servidas = {
        (metodo, caminho)
        for caminho, operacoes in caminhos.items()
        for metodo in operacoes
    }

    extras = sorted(servidas - OPERACOES_DOCUMENTADAS)
    assert not extras, f"operações servidas e não documentadas: {extras}"


def test_um_campo_removido_falha_nomeando_o_campo() -> None:
    """A mensagem de falha precisa dizer QUAL campo sumiu, não só que sumiu."""
    definicao_mutilada = {
        "properties": {
            campo: {"type": "string"}
            for campo in CAMPOS_DA_QUOTE_ROW
            if campo != "provider"
        }
    }

    faltando = _ausentes(definicao_mutilada, CAMPOS_DA_QUOTE_ROW)
    assert faltando == ["provider"]

    with pytest.raises(AssertionError, match="provider"):
        assert not faltando, f"campos do QuoteRow ausentes no esquema: {faltando}"
