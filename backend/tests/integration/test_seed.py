"""Testes da carga inicial de jogos, provedores, mercados e seus vínculos."""

from sqlalchemy import func, select

# 3 jogos + 8 provedores + 6 mercados + 10 vínculos.
# O oitavo provedor é o fx: não serve mercado, mas é um host que chamamos.
VINCULOS_ESPERADOS = 10
PROVEDORES_ESPERADOS = 8
TOTAL_PRIMEIRA_CARGA = 3 + PROVEDORES_ESPERADOS + 6 + VINCULOS_ESPERADOS


async def _contar(sessao, modelo) -> int:
    resultado = await sessao.execute(select(func.count()).select_from(modelo))
    return resultado.scalar_one()


async def test_primeira_carga_insere_tudo(sessao) -> None:
    from app.config import Settings
    from app.db.models import Game, Market, Provider, ProviderMarket
    from app.db.seed import semear

    resumo = await semear(sessao, Settings())
    await sessao.commit()

    assert await _contar(sessao, Game) == 3
    assert await _contar(sessao, Provider) == PROVEDORES_ESPERADOS
    assert await _contar(sessao, Market) == 6
    assert await _contar(sessao, ProviderMarket) == VINCULOS_ESPERADOS
    assert resumo.inseridos == TOTAL_PRIMEIRA_CARGA
    assert resumo.atualizados == 0


async def test_segunda_carga_nao_insere_nada(sessao) -> None:
    """Idempotência: rodar de novo não pode duplicar nem falhar."""
    from app.config import Settings
    from app.db.models import Provider, ProviderMarket
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    resumo = await semear(sessao, Settings())
    await sessao.commit()

    assert resumo.inseridos == 0
    assert await _contar(sessao, Provider) == PROVEDORES_ESPERADOS
    assert await _contar(sessao, ProviderMarket) == VINCULOS_ESPERADOS


async def test_mudanca_de_intervalo_atualiza_a_linha_existente(sessao) -> None:
    """Se a loja mudar o Crawl-delay, ajustar a configuração precisa bastar."""
    from app.config import Settings
    from app.db.models import Provider
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    configuracao = Settings()
    configuracao.providers["ligamagic"].min_interval_seconds = 600.0
    resumo = await semear(sessao, configuracao)
    await sessao.commit()

    assert resumo.inseridos == 0
    assert resumo.atualizados == 1

    linha = await sessao.execute(
        select(Provider).where(Provider.code == "ligamagic")
    )
    assert linha.scalar_one().min_interval_seconds == 600.0


async def test_o_mesmo_mercado_resolve_a_provedores_diferentes_por_jogo(
    sessao,
) -> None:
    """O caso que motivou a tabela de ligação, verificado ponta a ponta."""
    from app.config import Settings
    from app.db.models import Game, Market, Provider, ProviderMarket
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    async def provedor_de(codigo_jogo: str, codigo_mercado: str) -> str:
        consulta = (
            select(Provider.code)
            .join(ProviderMarket, ProviderMarket.provider_id == Provider.id)
            .join(Market, Market.id == ProviderMarket.market_id)
            .join(Game, Game.id == ProviderMarket.game_id)
            .where(Game.code == codigo_jogo, Market.code == codigo_mercado)
        )
        return (await sessao.execute(consulta)).scalar_one()

    assert await provedor_de("MTG", "tcgplayer") == "scryfall"
    assert await provedor_de("PKM", "tcgplayer") == "pokemontcg"
    assert await provedor_de("MTG", "cardmarket") == "scryfall"
    assert await provedor_de("PKM", "cardmarket") == "pokemontcg"
    assert await provedor_de("RFT", "ligariftbound") == "ligariftbound"


async def test_kind_e_derivado_do_intervalo(sessao) -> None:
    """As três lojas Liga, a 360 s, não podem responder a uma busca ao vivo."""
    from app.config import Settings
    from app.db.models import Provider
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    resultado = await sessao.execute(select(Provider))
    tipos = {p.code: p.kind for p in resultado.scalars()}

    assert tipos["ligamagic"] == "collection_only"
    assert tipos["ligapokemon"] == "collection_only"
    assert tipos["ligariftbound"] == "collection_only"
    assert tipos["scryfall"] == "live"
    assert tipos["pokemontcg"] == "live"
    assert tipos["riftscribe"] == "live"
    assert tipos["mypcards"] == "live"


async def test_riftscribe_nao_alimenta_nenhum_mercado(sessao) -> None:
    """Ele é fonte de catálogo do Riftbound; preço em real vem da loja Liga."""
    from app.config import Settings
    from app.db.models import Provider, ProviderMarket
    from app.db.seed import semear

    await semear(sessao, Settings())
    await sessao.commit()

    consulta = (
        select(func.count())
        .select_from(ProviderMarket)
        .join(Provider, Provider.id == ProviderMarket.provider_id)
        .where(Provider.code == "riftscribe")
    )
    assert (await sessao.execute(consulta)).scalar_one() == 0
