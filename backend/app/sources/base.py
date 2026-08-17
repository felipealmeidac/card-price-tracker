"""Contrato único que toda fonte de catálogo ou de preço implementa.

O valor deste contrato é negativo, no bom sentido: enquanto ele se sustentar,
nenhuma lógica de comparação precisa saber que o LigaMagic é HTML raspado e o
Scryfall é JSON. No dia em que precisar, o contrato vazou.

``kind`` **não** faz parte do protocolo. Quem o deriva é o registro, a partir do
intervalo mínimo. Se cada fonte declarasse o próprio, uma fonte de 360 s poderia
afirmar que responde ao vivo — exatamente a discordância que a regra existe para
impedir.

Nomes de campo seguem o design (inglês) por serem contrato entre tarefas.
"""

from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from enum import StrEnum
from typing import NoReturn, Protocol, runtime_checkable


class GameCode(StrEnum):
    """Os três jogos cobertos. Os valores casam com ``game.code`` no banco."""

    MTG = "MTG"
    PKM = "PKM"
    RFT = "RFT"


class Capability(StrEnum):
    """O que uma fonte sabe fazer.

    São independentes: o RiftScribe serve catálogo e não preço; as lojas Liga
    servem preço e não catálogo.
    """

    CATALOG = "catalog"
    PRICES = "prices"


class SourceKind(StrEnum):
    """Se a fonte pode ser consultada durante uma busca, ou só pelo coletor."""

    LIVE = "live"
    COLLECTION_ONLY = "collection_only"


class UnsupportedCapability(Exception):
    """A fonte não implementa a capacidade pedida."""


def capacidade_nao_suportada(codigo: str, capacidade: Capability) -> NoReturn:
    """Levanta ``UnsupportedCapability`` com mensagem uniforme.

    É guarda contra erro de programação, e não caminho de execução: o registro
    nunca deveria rotear uma chamada que a fonte não sabe atender.
    """
    raise UnsupportedCapability(
        f"a fonte {codigo} não implementa a capacidade {capacidade}"
    )


def _exigir_decimal(nome: str, valor: object) -> None:
    if not isinstance(valor, Decimal):
        raise TypeError(
            f"{nome} precisa ser Decimal, recebeu {type(valor).__name__}. "
            "Ponto flutuante binário não representa decimal exato, e o erro se "
            "acumula na conversão para real e na soma."
        )


@dataclass(frozen=True, slots=True)
class CatalogQuery:
    """Uma busca de catálogo."""

    game: GameCode
    term: str
    limit: int = 50


@dataclass(frozen=True, slots=True)
class PrintRef:
    """Identifica a impressão exata cujo preço se quer.

    Carrega os dois nomes porque a loja brasileira lista em português e a API
    internacional em inglês — o casamento precisa poder tentar os dois.
    """

    game: GameCode
    name_en: str
    set_code: str
    language: str
    finish: str
    name_pt: str | None = None
    collector_number: str | None = None


@dataclass(frozen=True, slots=True)
class PrintRecord:
    """Uma impressão devolvida por uma fonte de catálogo."""

    game: GameCode
    name_en: str
    set_code: str
    set_name: str
    language: str
    finish: str
    external_id: str
    name_pt: str | None = None
    collector_number: str | None = None
    released_at: date | None = None


@dataclass(frozen=True, slots=True)
class QuoteRecord:
    """Um preço atribuído a um mercado.

    ``market_code`` é obrigatório: sem ele a cotação não diz de quem é o preço, e
    uma única chamada ao Scryfall devolve cotações de dois mercados distintos.
    """

    market_code: str
    amount: Decimal
    currency: str
    listing_url: str | None = None

    def __post_init__(self) -> None:
        _exigir_decimal("amount", self.amount)


@dataclass(frozen=True, slots=True)
class Listing:
    """Um anúncio bruto de vitrine, antes do casamento.

    Os campos de identificação são opcionais porque é exatamente isso que a loja
    às vezes omite — e é essa omissão que obriga o casamento por nome.
    """

    name: str
    amount: Decimal
    currency: str
    set_code: str | None = None
    set_name: str | None = None
    collector_number: str | None = None
    finish: str | None = None
    url: str | None = None

    def __post_init__(self) -> None:
        _exigir_decimal("amount", self.amount)


@runtime_checkable
class Source(Protocol):
    """A porta única por onde todo catálogo e todo preço entram.

    Os cinco atributos são **somente leitura** de propósito. Declarados como
    variáveis de instância, uma implementação que os fixasse em ``ClassVar`` —
    que é o caso de todas as nossas, via ``FonteBase`` — deixaria de satisfazer
    o protocolo: um atributo de classe não aceita atribuição por instância, e o
    protocolo estaria prometendo algo que ninguém cumpre. Como propriedade, o
    contrato passa a ser só "dá para ler", e ``ClassVar``, atributo de instância
    e ``property`` valem igualmente.
    """

    @property
    def code(self) -> str: ...

    @property
    def games(self) -> frozenset[GameCode]: ...

    @property
    def capabilities(self) -> frozenset[Capability]: ...

    @property
    def markets(self) -> frozenset[str]: ...

    @property
    def min_interval_seconds(self) -> float: ...

    async def search_catalog(self, query: CatalogQuery) -> list[PrintRecord]:
        """Busca impressões no catálogo da fonte."""
        ...

    async def fetch_prices(self, ref: PrintRef) -> list[QuoteRecord]:
        """Devolve as cotações da impressão, uma por mercado que a fonte serve."""
        ...
