"""Testes do registro de recusas de casamento.

Guardar a recusa é o que torna visível uma quebra sistemática de parser: uma
sequência delas na mesma loja significa que o HTML mudou. Por isso a falha
precisa virar linha no banco — mas nunca ao custo de derrubar a busca de preço
que a produziu.
"""

import json
from decimal import Decimal

from sqlalchemy import select
from structlog.testing import capture_logs


class _SessaoQuebrada:
    """Simula um banco fora do ar no momento do commit."""

    async def __aenter__(self) -> "_SessaoQuebrada":
        return self

    async def __aexit__(self, *args: object) -> bool:
        return False

    def add(self, objeto: object) -> None:
        pass

    async def commit(self) -> None:
        raise RuntimeError("banco fora do ar")

    async def rollback(self) -> None:
        pass


def _anuncio(**ajustes):
    from app.sources.base import Listing

    base = dict(
        name="Angel of Redemption",
        amount=Decimal("12.50"),
        currency="BRL",
        set_code="CON",
        set_name="Conflux",
        collector_number="161",
        finish="normal",
        url="https://exemplo.test/carta",
    )
    base.update(ajustes)
    return Listing(**base)


async def _cenario(sessao):
    """Cria mercado e impressão mínimos, devolvendo os ids."""
    from app.db.models import Card, Game, Market, Print

    jogo = Game(code="MTG", name="Magic: The Gathering")
    mercado = Market(code="ligamagic", display_name="LigaMagic", enabled=True)
    sessao.add_all([jogo, mercado])
    await sessao.flush()

    carta = Card(
        game_id=jogo.id,
        name_en="Angel of Redemption",
        normalized_en="angel of redemption",
    )
    sessao.add(carta)
    await sessao.flush()

    impressao = Print(
        card_id=carta.id,
        set_code="CON",
        set_name="Conflux",
        language="pt",
        finish="normal",
        catalog_source="scryfall",
        external_id="con-161",
    )
    sessao.add(impressao)
    await sessao.flush()
    await sessao.commit()
    return impressao.id, mercado.id


async def test_recusa_sem_correspondencia_grava_uma_linha(
    sessao, fabrica_de_sessoes
) -> None:
    from app.db.models import MatchFailure
    from app.matching.matcher import Unmatched
    from app.matching.recorder import registrar_recusa

    print_id, market_id = await _cenario(sessao)

    await registrar_recusa(
        fabrica_de_sessoes,
        print_id=print_id,
        market_id=market_id,
        resultado=Unmatched("sem_correspondencia"),
    )

    linhas = (await sessao.execute(select(MatchFailure))).scalars().all()
    assert len(linhas) == 1
    assert linhas[0].reason == "unmatched"
    assert linhas[0].print_id == print_id
    assert linhas[0].market_id == market_id
    # O detalhe distingue "a loja não devolveu nada" de "devolveu e nada casou",
    # que são problemas diferentes: parser quebrado versus casamento frouxo.
    assert json.loads(linhas[0].candidates_json)["detail"] == "sem_correspondencia"


async def test_recusa_ambigua_serializa_os_candidatos(
    sessao, fabrica_de_sessoes
) -> None:
    from app.db.models import MatchFailure
    from app.matching.matcher import Ambiguous
    from app.matching.recorder import registrar_recusa

    print_id, market_id = await _cenario(sessao)

    await registrar_recusa(
        fabrica_de_sessoes,
        print_id=print_id,
        market_id=market_id,
        resultado=Ambiguous((_anuncio(), _anuncio(amount=Decimal("9.00")))),
    )

    linha = (await sessao.execute(select(MatchFailure))).scalar_one()
    assert linha.reason == "ambiguous"

    payload = json.loads(linha.candidates_json)
    assert len(payload["candidates"]) == 2
    # Decimal vira string: JSON não tem decimal exato, e float trairia o
    # princípio de nunca representar dinheiro em ponto flutuante.
    assert payload["candidates"][0]["amount"] == "12.50"
    assert payload["candidates"][1]["amount"] == "9.00"


async def test_casamento_bem_sucedido_nao_grava_nada(
    sessao, fabrica_de_sessoes
) -> None:
    from app.db.models import MatchFailure
    from app.matching.matcher import Matched
    from app.matching.recorder import registrar_recusa

    print_id, market_id = await _cenario(sessao)

    await registrar_recusa(
        fabrica_de_sessoes,
        print_id=print_id,
        market_id=market_id,
        resultado=Matched(_anuncio()),
    )

    linhas = (await sessao.execute(select(MatchFailure))).scalars().all()
    assert linhas == []


async def test_falha_de_escrita_nao_derruba_a_busca_de_preco() -> None:
    """Contabilidade que falha não pode abortar o trabalho que a gerou."""
    from app.matching.matcher import Unmatched
    from app.matching.recorder import registrar_recusa

    with capture_logs() as eventos:
        await registrar_recusa(
            lambda: _SessaoQuebrada(),
            print_id=1,
            market_id=1,
            resultado=Unmatched("sem_candidatos"),
        )

    erros = [e for e in eventos if e.get("log_level") == "error"]
    assert erros, eventos
    assert erros[0]["event"] == "falha_ao_registrar_recusa"
