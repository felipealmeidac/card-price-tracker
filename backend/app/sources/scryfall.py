"""Fonte Scryfall: catálogo de Magic e preços de referência de dois mercados.

Um provedor, dois mercados. O ``prices`` do Scryfall traz ``usd`` — que é o
preço de referência do **TCGplayer** — e ``eur``, que é o do **Cardmarket**.
Atribuir ambos ao "Scryfall" nomearia o mensageiro em vez da loja.

Duas formas verificadas por chamada real à API, e não presumidas:

- ``prices`` traz **strings** com ``null`` para ausente, e existe ``usd_etched``
  mas **não** ``eur_etched``.
- ``finishes`` é lista: uma resposta rende uma impressão por acabamento, com
  preços diferentes. É por isso que ``external_id`` inclui o acabamento — sem
  isso a restrição única do banco rejeitaria a segunda.
- ``name`` é sempre o nome em inglês, mesmo na linha em português; o nome
  traduzido vive em ``printed_name``. Uma busca com ``include_multilingual``
  devolve as duas linhas com o mesmo número de coletor.
"""

from datetime import date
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
    FonteBase,
    codigo_de_edicao,
    exigir_lista,
    numero_de_coletor,
    para_decimal,
)

logger = structlog.get_logger(__name__)

# O vocabulário do Scryfall para o do design.
ACABAMENTOS = {"nonfoil": "normal", "foil": "foil", "etched": "etched"}

# acabamento -> (chave do preço em USD, chave do preço em EUR).
# O Scryfall não publica um eur_etched, daí o None.
CHAVES_DE_PRECO: dict[str, tuple[str, str | None]] = {
    "normal": ("usd", "eur"),
    "foil": ("usd_foil", "eur_foil"),
    "etched": ("usd_etched", None),
}

MERCADO_POR_MOEDA = {"USD": "tcgplayer", "EUR": "cardmarket"}


def _data(bruto: Any) -> date | None:
    try:
        return date.fromisoformat(str(bruto))
    except (TypeError, ValueError):
        return None


class ScryfallSource(FonteBase):
    """Catálogo e preços de referência de Magic."""

    code = "scryfall"
    games = frozenset({GameCode.MTG})
    capabilities = frozenset({Capability.CATALOG, Capability.PRICES})
    markets = frozenset({"tcgplayer", "cardmarket"})

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        resposta = await self._cliente.get(
            self.code,
            self._url("/cards/search"),
            params={
                # include_multilingual faz a busca alcançar o nome traduzido, e o
                # recorte de idioma evita trazer as outras sete línguas à toa.
                "q": f"{query.term} (lang:en or lang:pt)",
                "unique": "prints",
                "include_multilingual": "true",
            },
        )

        # O Scryfall responde 404 quando a busca não casa com nada. Não é erro:
        # é resultado vazio.
        if resposta.status_code == 404:
            return []

        cartas = exigir_lista(resposta.json(), "data", self.code)

        # Agrupa as línguas da mesma impressão: mesma edição e mesmo número.
        grupos: dict[tuple[str, str | None], list[dict[str, Any]]] = {}
        for carta in cartas:
            chave = (
                codigo_de_edicao(carta.get("set")),
                numero_de_coletor(carta.get("collector_number")),
            )
            grupos.setdefault(chave, []).append(carta)

        prints: list[PrintRecord] = []
        for (edicao, numero), linhas in grupos.items():
            canonica = next((c for c in linhas if c.get("lang") == "en"), linhas[0])
            traduzida = next((c for c in linhas if c.get("lang") == "pt"), None)

            for bruto in canonica.get("finishes") or ["nonfoil"]:
                acabamento = ACABAMENTOS.get(bruto)
                if acabamento is None:
                    continue
                prints.append(
                    PrintRecord(
                        game=GameCode.MTG,
                        # "name" é o nome inglês mesmo na linha traduzida.
                        name_en=str(canonica.get("name", "")),
                        name_pt=(
                            traduzida.get("printed_name") if traduzida else None
                        ),
                        set_code=edicao,
                        set_name=str(canonica.get("set_name", "")),
                        collector_number=numero,
                        language="en",
                        finish=acabamento,
                        # Estável e independente de qual linha virou canônica —
                        # e distinto por acabamento, que a unicidade exige.
                        external_id=f"{edicao}-{numero}-{acabamento}".lower(),
                        released_at=_data(canonica.get("released_at")),
                    )
                )

        return prints[: query.limit]

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        if not ref.collector_number:
            logger.warning(
                "scryfall_sem_numero_de_coletor",
                card=ref.name_en,
                set=ref.set_code,
            )
            return []

        chaves = CHAVES_DE_PRECO.get(ref.finish)
        if chaves is None:
            logger.warning("scryfall_acabamento_desconhecido", finish=ref.finish)
            return []

        # A URL do Scryfall usa o código em minúsculas; guardamos maiúsculo.
        resposta = await self._cliente.get(
            self.code,
            self._url(f"/cards/{ref.set_code.lower()}/{ref.collector_number}"),
        )
        if resposta.status_code == 404:
            return []

        corpo = resposta.json()
        precos = corpo.get("prices") or {}
        compras = corpo.get("purchase_uris") or {}

        cotacoes: list[QuoteRecord] = []
        for moeda, chave in zip(("USD", "EUR"), chaves, strict=True):
            if chave is None:
                continue
            valor = para_decimal(precos.get(chave))
            if valor is None:
                continue
            mercado = MERCADO_POR_MOEDA[moeda]
            cotacoes.append(
                QuoteRecord(
                    market_code=mercado,
                    amount=valor,
                    currency=moeda,
                    listing_url=compras.get(mercado),
                )
            )
        return cotacoes
