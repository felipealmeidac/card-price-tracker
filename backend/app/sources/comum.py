"""Peças compartilhadas pelas fontes concretas.

Ficam aqui, e não em ``base.py``, para que o módulo do contrato continue puro —
sem saber que existe cliente HTTP ou configuração.
"""

from decimal import Decimal, InvalidOperation
from typing import Any, ClassVar

from app.config import ProviderSettings
from app.http.client import ClienteHttp
from app.sources.base import Capability, GameCode

ACABAMENTO_PADRAO = "normal"


class RespostaInesperada(Exception):
    """A fonte respondeu num formato que não sabemos ler."""


def exigir_lista(dados: Any, chave: str | None, codigo_da_fonte: str) -> list[Any]:
    """Extrai a lista de resultados, ou falha nomeando a fonte.

    Falhar alto aqui é intencional: um formato que mudou precisa aparecer como
    erro, e não como busca que silenciosamente devolve zero cartas.
    """
    bruto = dados if chave is None else (dados or {}).get(chave)
    if not isinstance(bruto, list):
        raise RespostaInesperada(
            f"{codigo_da_fonte}: esperava uma lista"
            f"{'' if chave is None else f' em {chave!r}'}, "
            f"recebeu {type(bruto).__name__}"
        )
    return bruto


def para_decimal(valor: Any) -> Decimal | None:
    """Converte um preço para ``Decimal``, ou ``None`` quando não há preço.

    Ausente, vazio e **zero** viram ``None``. O zero importa: no bloco do
    Cardmarket, ``0.0`` significa "sem dado", e deixá-lo passar colocaria um
    preço de graça na comparação.
    """
    if valor is None or valor == "":
        return None
    try:
        numero = Decimal(str(valor))
    except (InvalidOperation, ValueError, TypeError):
        return None
    return numero if numero > 0 else None


def codigo_de_edicao(bruto: Any) -> str:
    """Uniformiza o código de edição em maiúsculas.

    O Scryfall devolve ``"m10"`` e o RiftScribe ``"OGN"``. Sem unificar, o
    casamento contra o anúncio de uma loja quebraria por diferença de caixa —
    e quebraria em silêncio, virando "não encontrado".
    """
    return str(bruto or "").strip().upper()


def numero_de_coletor(bruto: Any) -> str | None:
    """Normaliza o número de coletor para texto.

    O RiftScribe devolve inteiro; o Scryfall, string. O banco guarda texto.
    """
    if bruto is None or bruto == "":
        return None
    return str(bruto).strip()


class FonteBase:
    """Liga uma fonte às suas configurações. Herança opcional.

    Existe porque as sete fontes concretas repetiriam o mesmo construtor e a
    mesma propriedade de intervalo. O ``kind`` continua fora: quem o deriva é o
    registro.
    """

    code: ClassVar[str]
    games: ClassVar[frozenset[GameCode]]
    capabilities: ClassVar[frozenset[Capability]]
    markets: ClassVar[frozenset[str]]

    def __init__(self, cliente: ClienteHttp, ajustes: ProviderSettings) -> None:
        self._cliente = cliente
        self._ajustes = ajustes

    @property
    def min_interval_seconds(self) -> float:
        return self._ajustes.min_interval_seconds

    def _url(self, caminho: str) -> str:
        return f"{self._ajustes.base_url.rstrip('/')}{caminho}"
