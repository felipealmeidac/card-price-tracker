"""Fonte RiftScribe: catálogo de Riftbound, e só catálogo.

Riftbound não tem API oficial da Riot. O RiftScribe é projeto de fã — sem
autenticação, sem garantia de disponibilidade publicada — e foi escolhido por
entregar exatamente a chave que o casamento entre fontes exige: código de edição
mais número de coletor. O preço em real vem da Liga Riftbound.

Três formas verificadas por chamada real, todas diferentes das outras duas APIs:

- a resposta é um **array puro**, sem envelope ``data``;
- ``collector_number`` vem como **inteiro**;
- **não existe** campo de nome de edição — só ``set_id``.

A API também não expõe idioma, e é daí que vem a limitação de buscar Riftbound
apenas em inglês (R9.4).
"""

from typing import Any, ClassVar

from app.sources.base import (
    Capability,
    CatalogQuery,
    GameCode,
    PrintRecord,
    PrintRef,
    QuoteRecord,
    capacidade_nao_suportada,
)
from app.sources.comum import (
    ACABAMENTO_PADRAO,
    FonteBase,
    codigo_de_edicao,
    exigir_lista,
    numero_de_coletor,
)


class RiftScribeSource(FonteBase):
    """Catálogo de Riftbound. Não serve preço."""

    code = "riftscribe"
    games = frozenset({GameCode.RFT})
    capabilities = frozenset({Capability.CATALOG})
    markets: ClassVar[frozenset[str]] = frozenset()

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        resposta = await self._cliente.get(
            self.code,
            self._url("/api/cards"),
            params={"name": query.term, "limit": str(query.limit)},
        )
        # Array puro: sem chave para extrair.
        cartas: list[dict[str, Any]] = exigir_lista(resposta.json(), None, self.code)

        prints: list[PrintRecord] = []
        for carta in cartas:
            codigo = codigo_de_edicao(carta.get("set_id"))
            prints.append(
                PrintRecord(
                    game=GameCode.RFT,
                    name_en=str(carta.get("name", "")),
                    name_pt=None,
                    set_code=codigo,
                    # A API não publica nome de edição. Repetir o código é mais
                    # útil que deixar vazio na tela.
                    set_name=codigo,
                    collector_number=numero_de_coletor(carta.get("collector_number")),
                    language="en",
                    finish=str(carta.get("variant") or ACABAMENTO_PADRAO),
                    external_id=str(carta.get("id", "")),
                )
            )

        return prints[: query.limit]

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        capacidade_nao_suportada(self.code, Capability.PRICES)
