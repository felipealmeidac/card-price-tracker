"""Fonte pokemontcg.io: catálogo de Pokémon e preços de dois mercados.

Duas particularidades verificadas por chamada real, e ambas moldam o mapeamento:

**O catálogo não informa acabamento.** As variantes — ``holofoil``,
``reverseHolofoil``, ``1stEditionHolofoil`` — existem apenas como chaves do bloco
de preço do TCGplayer. Como a diferença entre elas é grande (699,99 contra 597,59
dólares na mesma carta), cada variante vira uma impressão própria. Uma carta sem
bloco de preço ainda entra no catálogo como ``normal``: fazer o catálogo depender
de haver preço faria a carta sumir da busca.

**Nenhum bloco informa moeda.** TCGplayer é dólar e Cardmarket é euro, por
convenção — e o Cardmarket usa ``0.0`` para "sem dado", que ``para_decimal``
trata como ausência.
"""

from typing import Any

import structlog

from app.sources.base import (
    Capability,
    CatalogQuery,
    GameCode,
    PrintRecord,
    PrintRef,
    QuoteRecord,
)
from app.sources.comum import (
    ACABAMENTO_PADRAO,
    FonteBase,
    codigo_de_edicao,
    exigir_lista,
    numero_de_coletor,
    para_decimal,
)

logger = structlog.get_logger(__name__)

CAMPO_TCGPLAYER = "market"
CAMPO_CARDMARKET = "trendPrice"
CAMPO_CARDMARKET_REVERSE = "reverseHoloTrend"


def _variantes(carta: dict[str, Any]) -> list[str]:
    """Acabamentos da carta, derivados das chaves de preço do TCGplayer.

    Sem preço algum, devolve o acabamento padrão: o catálogo precisa existir
    mesmo quando o mercado ainda não precificou a carta.
    """
    precos = ((carta.get("tcgplayer") or {}).get("prices")) or {}
    return sorted(precos) or [ACABAMENTO_PADRAO]


class PokemonTcgSource(FonteBase):
    """Catálogo e preços de referência de Pokémon TCG."""

    code = "pokemontcg"
    games = frozenset({GameCode.PKM})
    capabilities = frozenset({Capability.CATALOG, Capability.PRICES})
    markets = frozenset({"tcgplayer", "cardmarket"})

    async def _cartas(self, consulta: str, limite: int) -> list[dict[str, Any]]:
        resposta = await self._cliente.get(
            self.code,
            self._url("/cards"),
            params={"q": consulta, "pageSize": str(limite)},
        )
        return exigir_lista(resposta.json(), "data", self.code)

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        cartas = await self._cartas(f'name:"{query.term}"', query.limit)

        prints: list[PrintRecord] = []
        for carta in cartas:
            edicao = carta.get("set") or {}
            codigo = codigo_de_edicao(edicao.get("id"))
            numero = numero_de_coletor(carta.get("number"))
            identificador = str(carta.get("id", ""))

            for variante in _variantes(carta):
                prints.append(
                    PrintRecord(
                        game=GameCode.PKM,
                        name_en=str(carta.get("name", "")),
                        # A API não publica nome em português.
                        name_pt=None,
                        set_code=codigo,
                        set_name=str(edicao.get("name", "")),
                        collector_number=numero,
                        language="en",
                        finish=variante,
                        external_id=f"{identificador}-{variante}".lower(),
                    )
                )

        return prints[: query.limit]

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        if not ref.collector_number:
            logger.warning("pokemontcg_sem_numero", card=ref.name_en)
            return []

        # A API usa o código de edição em minúsculas; guardamos maiúsculo.
        consulta = f"set.id:{ref.set_code.lower()} number:{ref.collector_number}"
        cartas = await self._cartas(consulta, 1)
        if not cartas:
            return []

        carta = cartas[0]
        cotacoes: list[QuoteRecord] = []

        tcgplayer = carta.get("tcgplayer") or {}
        da_variante = (tcgplayer.get("prices") or {}).get(ref.finish) or {}
        valor = para_decimal(da_variante.get(CAMPO_TCGPLAYER))
        if valor is not None:
            cotacoes.append(
                QuoteRecord(
                    market_code="tcgplayer",
                    amount=valor,
                    currency="USD",
                    listing_url=tcgplayer.get("url"),
                )
            )
        elif da_variante:
            logger.debug(
                "pokemontcg_variante_sem_market",
                card=ref.name_en,
                finish=ref.finish,
            )

        cardmarket = carta.get("cardmarket") or {}
        precos = cardmarket.get("prices") or {}
        # O Cardmarket publica uma tendência própria para reverse holo; para o
        # resto, uma só. É o máximo de granularidade que o bloco oferece.
        campo = (
            CAMPO_CARDMARKET_REVERSE
            if "reverse" in ref.finish.casefold()
            else CAMPO_CARDMARKET
        )
        valor = para_decimal(precos.get(campo))
        if valor is not None:
            cotacoes.append(
                QuoteRecord(
                    market_code="cardmarket",
                    amount=valor,
                    currency="EUR",
                    listing_url=cardmarket.get("url"),
                )
            )

        return cotacoes
