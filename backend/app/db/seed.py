"""Carga das linhas de referência: jogos, provedores, mercados e seus vínculos.

A configuração é a fonte da verdade — o banco é um espelho dela com integridade
referencial e o carimbo de ``last_request_at``. Por isso a carga é idempotente e
atualiza no lugar: mudar o intervalo de uma loja no arquivo de configuração e
reiniciar precisa bastar, sem migração e sem edição manual de linha.

Falhas de escrita sobem para quem chamou. Esta função roda na inicialização, e um
banco de referência incompleto tornaria toda comparação silenciosamente errada —
melhor não subir do que subir mentindo.
"""

from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import Settings
from app.db.models import Game, Market, Provider, ProviderMarket

logger = structlog.get_logger(__name__)

JOGOS: tuple[tuple[str, str], ...] = (
    ("MTG", "Magic: The Gathering"),
    ("PKM", "Pokémon TCG"),
    ("RFT", "Riftbound"),
)

MERCADOS: tuple[tuple[str, str], ...] = (
    ("tcgplayer", "TCGplayer"),
    ("cardmarket", "Cardmarket"),
    ("mypcards", "mypcards.com"),
    ("ligamagic", "LigaMagic"),
    ("ligapokemon", "Liga Pokémon"),
    ("ligariftbound", "Liga Riftbound"),
)

# (jogo, mercado, provedor) — o provedor depende do jogo, e é justamente por
# isso que o vínculo é um trio. O riftscribe não aparece: ele serve catálogo de
# Riftbound, não preço.
VINCULOS: tuple[tuple[str, str, str], ...] = (
    ("MTG", "tcgplayer", "scryfall"),
    ("MTG", "cardmarket", "scryfall"),
    ("MTG", "mypcards", "mypcards"),
    ("MTG", "ligamagic", "ligamagic"),
    ("PKM", "tcgplayer", "pokemontcg"),
    ("PKM", "cardmarket", "pokemontcg"),
    ("PKM", "mypcards", "mypcards"),
    ("PKM", "ligapokemon", "ligapokemon"),
    ("RFT", "mypcards", "mypcards"),
    ("RFT", "ligariftbound", "ligariftbound"),
)


@dataclass(frozen=True)
class ResumoDaCarga:
    """Quantas linhas a carga criou e quantas ajustou."""

    inseridos: int
    atualizados: int


async def _por_codigo(sessao: AsyncSession, modelo: Any, codigo: str) -> Any:
    """Busca uma linha pelo campo ``code``.

    O modelo entra como ``Any`` porque Game, Provider e Market não compartilham
    uma base que declare ``code``. Os chamadores atribuem o resultado a
    dicionários tipados, então o tipo se recupera ali.
    """
    resultado = await sessao.execute(select(modelo).where(modelo.code == codigo))
    return resultado.scalar_one_or_none()


async def semear(sessao: AsyncSession, configuracoes: Settings) -> ResumoDaCarga:
    """Cria ou atualiza as linhas de referência. Seguro de rodar quantas vezes for."""
    inseridos = 0
    atualizados = 0

    jogos: dict[str, Game] = {}
    for codigo, nome in JOGOS:
        linha = await _por_codigo(sessao, Game, codigo)
        if linha is None:
            linha = Game(code=codigo, name=nome)
            sessao.add(linha)
            inseridos += 1
        elif linha.name != nome:
            linha.name = nome
            atualizados += 1
        jogos[codigo] = linha

    provedores: dict[str, Provider] = {}
    for codigo, ajustes in configuracoes.providers.items():
        desejado = {
            "kind": ajustes.kind,
            "min_interval_seconds": ajustes.min_interval_seconds,
            "rate_bucket": ajustes.rate_bucket,
            "enabled": ajustes.enabled,
        }
        linha = await _por_codigo(sessao, Provider, codigo)
        if linha is None:
            linha = Provider(code=codigo, **desejado)
            sessao.add(linha)
            inseridos += 1
        elif any(getattr(linha, campo) != valor for campo, valor in desejado.items()):
            for campo, valor in desejado.items():
                setattr(linha, campo, valor)
            atualizados += 1
        provedores[codigo] = linha

    mercados: dict[str, Market] = {}
    for codigo, nome_exibicao in MERCADOS:
        linha = await _por_codigo(sessao, Market, codigo)
        if linha is None:
            linha = Market(code=codigo, display_name=nome_exibicao, enabled=True)
            sessao.add(linha)
            inseridos += 1
        elif linha.display_name != nome_exibicao:
            linha.display_name = nome_exibicao
            atualizados += 1
        mercados[codigo] = linha

    # Os ids só existem depois do flush; os vínculos dependem deles.
    await sessao.flush()

    for codigo_jogo, codigo_mercado, codigo_provedor in VINCULOS:
        provedor = provedores.get(codigo_provedor)
        if provedor is None:
            # A configuração pode omitir um provedor. Sem ele não há vínculo a
            # criar, e um mercado sem provedor simplesmente não é consultado.
            logger.warning(
                "vinculo_ignorado_provedor_ausente",
                game=codigo_jogo,
                market=codigo_mercado,
                provider=codigo_provedor,
            )
            continue

        jogo = jogos[codigo_jogo]
        mercado = mercados[codigo_mercado]
        consulta = select(ProviderMarket).where(
            ProviderMarket.game_id == jogo.id,
            ProviderMarket.market_id == mercado.id,
        )
        linha = (await sessao.execute(consulta)).scalar_one_or_none()
        if linha is None:
            sessao.add(
                ProviderMarket(
                    game_id=jogo.id,
                    market_id=mercado.id,
                    provider_id=provedor.id,
                )
            )
            inseridos += 1
        elif linha.provider_id != provedor.id:
            linha.provider_id = provedor.id
            atualizados += 1

    await sessao.flush()

    logger.info(
        "carga_de_referencia_concluida",
        inseridos=inseridos,
        atualizados=atualizados,
    )
    return ResumoDaCarga(inseridos=inseridos, atualizados=atualizados)
