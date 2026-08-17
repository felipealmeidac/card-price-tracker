"""Testes da configuração tipada da aplicação.

Os nomes de campo seguem o design (inglês) porque são contrato entre tarefas;
o restante do texto está em português.
"""

import pytest
from pydantic import ValidationError

# Os oito provedores. Um provedor é quem faz a requisição e carrega o limite de
# ritmo — diferente de mercado, que é a quem o preço pertence. Nem todo provedor
# serve mercado: o riftscribe entrega catálogo e o fx entrega taxa de câmbio.
PROVEDORES_ESPERADOS = {
    "scryfall",
    "pokemontcg",
    "riftscribe",
    "mypcards",
    "ligamagic",
    "ligapokemon",
    "ligariftbound",
    "fx",
}

LOJAS_LIGA = ("ligamagic", "ligapokemon", "ligariftbound")


def test_padroes_carregam_sem_variavel_de_ambiente() -> None:
    """Sem nada no ambiente, a configuração nasce completa e utilizável."""
    from app.config import Settings

    cfg = Settings()

    assert cfg.api_host == "127.0.0.1"
    assert cfg.api_port == 8000
    assert set(cfg.providers) == PROVEDORES_ESPERADOS

    # As três lojas Liga servem o mesmo robots.txt, com Crawl-delay de 360 s,
    # e dividem um único balde de limite por serem a mesma plataforma.
    for codigo in LOJAS_LIGA:
        assert cfg.providers[codigo].min_interval_seconds == 360.0
        assert cfg.providers[codigo].rate_bucket == "liga"

    assert cfg.providers["mypcards"].min_interval_seconds == 2.0
    assert cfg.providers["scryfall"].min_interval_seconds == 0.1
    assert cfg.providers["riftscribe"].min_interval_seconds == 1.0

    # Todo provedor nasce habilitado; desligar é decisão explícita (R5.14).
    assert all(p.enabled for p in cfg.providers.values())


def test_intervalo_por_provedor_pode_ser_sobrescrito(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """O intervalo mínimo vem da configuração, não de constante no código (R5.6)."""
    from app.config import Settings

    monkeypatch.setenv(
        "CPT_PROVIDERS",
        '{"ligamagic": {"base_url": "https://www.ligamagic.com.br",'
        ' "min_interval_seconds": 600, "rate_bucket": "liga"}}',
    )

    cfg = Settings()

    assert cfg.providers["ligamagic"].min_interval_seconds == 600.0


def test_intervalo_malformado_falha_nomeando_o_campo(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Valor inválido precisa falhar alto, apontando qual campo de qual provedor.

    Um padrão silencioso aqui faria o coletor martelar uma loja sem ninguém notar.
    """
    from app.config import Settings

    monkeypatch.setenv(
        "CPT_PROVIDERS",
        '{"scryfall": {"base_url": "https://api.scryfall.com",'
        ' "min_interval_seconds": "muito rapido"}}',
    )

    with pytest.raises(ValidationError) as excecao:
        Settings()

    caminhos = [
        ".".join(str(parte) for parte in erro["loc"])
        for erro in excecao.value.errors()
    ]
    assert any("min_interval_seconds" in c for c in caminhos), caminhos
    assert any("scryfall" in c for c in caminhos), caminhos


def test_intervalo_ausente_nao_tem_padrao_silencioso() -> None:
    """min_interval_seconds é obrigatório: omitir precisa falhar, não assumir valor."""
    from app.config import ProviderSettings

    with pytest.raises(ValidationError) as excecao:
        ProviderSettings(base_url="https://exemplo.test")

    campos = {erro["loc"][0] for erro in excecao.value.errors()}
    assert "min_interval_seconds" in campos
