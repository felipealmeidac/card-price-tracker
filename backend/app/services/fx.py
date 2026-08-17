"""Taxas de câmbio: busca, cache de 24 horas e conversão para real.

Uma requisição traz os dois pares — USD-BRL e EUR-BRL — e o resultado vale por um
dia. A regra que mais importa é a do fracasso: quando a fonte não responde, a
linha antiga **permanece**. Uma taxa velha, marcada como velha, vale mais que
nenhuma taxa; apagá-la transformaria uma indisponibilidade momentânea da API de
câmbio em ausência total de comparação em reais.

O câmbio é modelado como provedor e sai pelo cliente HTTP compartilhado, com os
mesmos portões de todo o resto. Ele não serve mercado algum — telas que listam
fontes de preço precisam filtrar por isso.
"""

from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from decimal import ROUND_HALF_UP, Decimal

import structlog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import Settings
from app.db.models import FxRate, agora_utc
from app.http.client import ClienteHttp, ErroDeCliente

logger = structlog.get_logger(__name__)

CODIGO_DO_PROVEDOR = "fx"
CAMINHO_COTACOES = "/last/USD-BRL,EUR-BRL"
MOEDA_DESTINO = "BRL"
MOEDAS_DE_ORIGEM = ("USD", "EUR")
VALIDADE = timedelta(hours=24)

# Falhas previstas ao consultar a API de câmbio. São engolidas de propósito, para
# que a comparação continue com a taxa antiga. Qualquer outra exceção sobe: um
# erro que não previmos é bug, e esconder bug é pior que uma coluna faltando.
_FALHAS_PREVISTAS = (ErroDeCliente, ValueError, KeyError, TypeError)


CENTAVO = Decimal("0.01")


@dataclass(frozen=True, slots=True)
class TaxaVigente:
    """A taxa em uso, com a idade explícita."""

    rate: Decimal
    fetched_at: datetime
    stale: bool


@dataclass(frozen=True, slots=True)
class Conversion:
    """Um valor em real, com a taxa que o produziu e a idade dessa taxa.

    A taxa viaja junto porque, sem ela, um valor convertido é irreproduzível
    depois — e porque a tela precisa mostrá-la (R4.6).
    """

    amount_brl: Decimal
    rate: Decimal
    fetched_at: datetime
    stale: bool


def _em_centavos(valor: Decimal) -> Decimal:
    """Arredonda para centavos, meio para cima.

    Meio-para-cima, e não o padrão do Python (meio-para-par): é o que a intuição
    de preço espera. Em 2,525 devolve 2,53, e não 2,52.
    """
    return valor.quantize(CENTAVO, rounding=ROUND_HALF_UP)


class ServicoDeCambio:
    """Mantém as taxas atualizadas e converte valores para real."""

    def __init__(
        self,
        cliente: ClienteHttp,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        configuracoes: Settings,
        agora: Callable[[], datetime] = agora_utc,
    ) -> None:
        self._cliente = cliente
        self._fabrica = fabrica_de_sessoes
        self._configuracoes = configuracoes
        self._agora = agora

    async def _linha(self, moeda: str) -> FxRate | None:
        async with self._fabrica() as sessao:
            consulta = select(FxRate).where(
                FxRate.base == moeda, FxRate.quote == MOEDA_DESTINO
            )
            return (await sessao.execute(consulta)).scalar_one_or_none()

    def _vencida(self, linha: FxRate | None) -> bool:
        if linha is None:
            return True
        return (self._agora() - linha.fetched_at) >= VALIDADE

    async def _buscar_e_gravar(self) -> None:
        """Busca os dois pares e grava. Nunca apaga o que já existe."""
        base_url = self._configuracoes.providers[CODIGO_DO_PROVEDOR].base_url
        url = f"{base_url}{CAMINHO_COTACOES}"

        try:
            resposta = await self._cliente.get(CODIGO_DO_PROVEDOR, url)
            dados = resposta.json()
            valores = {
                moeda: Decimal(str(dados[f"{moeda}{MOEDA_DESTINO}"]["bid"]))
                for moeda in MOEDAS_DE_ORIGEM
            }
        except _FALHAS_PREVISTAS as erro:
            logger.warning(
                "cambio_indisponivel",
                url=url,
                motivo=str(erro),
                consequencia="mantendo a taxa anterior",
            )
            return

        instante = self._agora()
        async with self._fabrica() as sessao:
            try:
                for moeda, valor in valores.items():
                    consulta = select(FxRate).where(
                        FxRate.base == moeda, FxRate.quote == MOEDA_DESTINO
                    )
                    linha = (await sessao.execute(consulta)).scalar_one_or_none()
                    if linha is None:
                        sessao.add(
                            FxRate(
                                base=moeda,
                                quote=MOEDA_DESTINO,
                                rate=float(valor),
                                fetched_at=instante,
                            )
                        )
                    else:
                        linha.rate = float(valor)
                        linha.fetched_at = instante
                await sessao.commit()
            except Exception as erro:
                await sessao.rollback()
                logger.error("falha_ao_gravar_cambio", motivo=str(erro))
                return

        logger.info(
            "cambio_atualizado",
            pares=sorted(valores),
            instante=instante.isoformat(),
        )

    async def taxa_para_brl(self, moeda: str) -> TaxaVigente | None:
        """Taxa vigente da moeda para real, buscando se o cache passou de 24 h.

        Devolve ``None`` só quando não há taxa alguma — nem fresca nem velha —,
        que é o sinal para o chamador omitir a coluna em reais (R4.4).
        """
        linha = await self._linha(moeda)
        if self._vencida(linha):
            await self._buscar_e_gravar()
            linha = await self._linha(moeda)

        if linha is None:
            return None

        # float -> str -> Decimal: o repr de float em Python faz round-trip, então
        # "5.2131" volta exatamente como foi gravado.
        return TaxaVigente(
            rate=Decimal(str(linha.rate)),
            fetched_at=linha.fetched_at,
            stale=self._vencida(linha),
        )

    async def to_brl(self, amount: Decimal, currency: str) -> Conversion | None:
        """Converte para real. ``None`` significa que não há taxa alguma (R4.4).

        Real entra e sai com taxa 1, sem consultar nada. O valor ainda passa pelo
        arredondamento a centavos: assim ``amount_brl`` é sempre cent-preciso,
        que é o formato de que o chamador precisa para gravar em centavos
        inteiros. Para as entradas reais, todas já com duas casas, é inócuo.
        """
        if currency == MOEDA_DESTINO:
            return Conversion(
                amount_brl=_em_centavos(amount),
                rate=Decimal(1),
                fetched_at=self._agora(),
                stale=False,
            )

        taxa = await self.taxa_para_brl(currency)
        if taxa is None:
            return None

        return Conversion(
            amount_brl=_em_centavos(amount * taxa.rate),
            rate=taxa.rate,
            fetched_at=taxa.fetched_at,
            stale=taxa.stale,
        )
