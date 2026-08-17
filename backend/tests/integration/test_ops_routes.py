"""Testes das rotas operacionais: saúde, fontes e câmbio."""

from datetime import datetime, timedelta

import httpx

AGORA = datetime(2026, 8, 17, 3, 0, 0)


class _FabricaQuebrada:
    """Fábrica cuja sessão estoura ao consultar — simula banco fora do ar."""

    def __call__(self) -> "_FabricaQuebrada":
        return self

    async def __aenter__(self) -> "_FabricaQuebrada":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    async def execute(self, *args: object, **kwargs: object) -> object:
        raise RuntimeError("banco fora do ar")

    async def scalar(self, *args: object, **kwargs: object) -> object:
        raise RuntimeError("banco fora do ar")


def _fontes_reais(cliente, configuracoes):
    from app.composicao import fontes_padrao

    return fontes_padrao(cliente, configuracoes)


async def _cliente(sessao, fabrica_de_sessoes, fabrica_alternativa=None):
    from app.composicao import Componentes
    from app.config import Settings
    from app.db.seed import semear
    from app.main import criar_app

    configuracoes = Settings()
    await semear(sessao, configuracoes)
    await sessao.commit()

    componentes = Componentes.montar(
        configuracoes, fabrica_alternativa or fabrica_de_sessoes
    )
    app = criar_app(componentes)
    return httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://teste"
    )


async def test_saude_devolve_200_com_banco_ok(sessao, fabrica_de_sessoes) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/health")

    assert resposta.status_code == 200
    corpo = resposta.json()
    assert corpo["status"] == "ok"
    assert corpo["database"] == "ok"


async def test_saude_devolve_503_com_banco_fora(sessao, fabrica_de_sessoes) -> None:
    """R12.4: reporta a falha em vez de estourar."""
    cliente = await _cliente(sessao, fabrica_de_sessoes, _FabricaQuebrada())
    async with cliente:
        resposta = await cliente.get("/api/health")

    assert resposta.status_code == 503
    corpo = resposta.json()
    assert corpo["database"] != "ok"
    assert "banco fora do ar" in corpo["detail"]


async def test_fontes_lista_as_tres_implementadas(
    sessao, fabrica_de_sessoes
) -> None:
    """Só as que têm Source registrada aparecem."""
    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/sources")

    assert resposta.status_code == 200
    por_codigo = {f["code"]: f for f in resposta.json()}
    assert set(por_codigo) == {"scryfall", "pokemontcg", "riftscribe"}
    assert all(f["kind"] == "live" for f in por_codigo.values())


async def test_fx_nao_aparece_entre_as_fontes(sessao, fabrica_de_sessoes) -> None:
    """O câmbio é provedor, mas não é fonte de preço de carta.

    Ele não tem Source, então nunca entra no registro — e a rota lê do registro,
    e não do banco, justamente para isso.
    """
    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/sources")

    assert "fx" not in {f["code"] for f in resposta.json()}


async def test_scryfall_declara_os_dois_mercados(
    sessao, fabrica_de_sessoes
) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/sources")

    scryfall = {f["code"]: f for f in resposta.json()}["scryfall"]
    assert set(scryfall["markets"]) == {"tcgplayer", "cardmarket"}
    assert scryfall["games"] == ["MTG"]
    assert scryfall["enabled"] is True


async def test_fx_expoe_a_taxa_e_a_marca_de_desatualizada(
    sessao, fabrica_de_sessoes
) -> None:
    """R4.6: a taxa e o instante em que foi obtida precisam ser visíveis."""
    from app.db.models import FxRate, agora_utc

    velha = agora_utc() - timedelta(hours=30)
    sessao.add(FxRate(base="USD", quote="BRL", rate=5.2131, fetched_at=velha))
    sessao.add(FxRate(base="EUR", quote="BRL", rate=6.0429, fetched_at=agora_utc()))
    await sessao.commit()

    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/fx")

    assert resposta.status_code == 200
    por_moeda = {t["base"]: t for t in resposta.json()["rates"]}
    assert por_moeda["USD"]["stale"] is True
    assert por_moeda["EUR"]["stale"] is False
    # String decimal, igual à taxa que a comparação publica.
    assert por_moeda["USD"]["rate"] == "5.2131"
    assert "fetched_at" in por_moeda["USD"]


async def test_fx_sem_taxa_devolve_lista_vazia(sessao, fabrica_de_sessoes) -> None:
    cliente = await _cliente(sessao, fabrica_de_sessoes)
    async with cliente:
        resposta = await cliente.get("/api/fx")

    assert resposta.status_code == 200
    assert resposta.json()["rates"] == []
