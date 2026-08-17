"""Raiz de composição: monta e amarra os componentes da aplicação.

Fica separada de ``main.py`` para que as rotas possam importar ``Componentes``
sem criar ciclo — ``main`` importa as rotas, e as rotas importariam ``main``.

Aqui é o único lugar que sabe montar o grafo inteiro. Cada componente recebe
suas dependências prontas e não constrói nada por conta própria, que é o que
permite trocar fontes por dublês num teste sem tocar em nenhum deles.
"""

from dataclasses import dataclass

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.collector.scheduler import Agendador
from app.collector.worker import Trabalhador
from app.config import Settings
from app.http.client import ClienteHttp
from app.http.rate_limiter import LimitadorDeRitmo
from app.http.robots import PortaoRobots
from app.services.comparison import ServicoDeComparacao
from app.services.fx import ServicoDeCambio
from app.services.history import ServicoDeHistorico
from app.services.search import ServicoDeBusca
from app.services.wishlist import ServicoDeListaDeDesejos
from app.sources.base import Source
from app.sources.pokemontcg import PokemonTcgSource
from app.sources.registry import RegistroDeFontes
from app.sources.riftscribe import RiftScribeSource
from app.sources.scryfall import ScryfallSource


def fontes_padrao(cliente: ClienteHttp, configuracoes: Settings) -> list[Source]:
    """As fontes implementadas.

    Nenhuma loja brasileira aparece aqui: a task 9 verificou as quatro
    candidatas e nenhuma é implementável — ver as restrições do story.md.
    """
    return [
        ScryfallSource(cliente, configuracoes.providers["scryfall"]),
        PokemonTcgSource(cliente, configuracoes.providers["pokemontcg"]),
        RiftScribeSource(cliente, configuracoes.providers["riftscribe"]),
    ]


@dataclass
class Componentes:
    """Tudo que as rotas precisam, montado uma vez."""

    configuracoes: Settings
    fabrica_de_sessoes: async_sessionmaker[AsyncSession]
    registro: RegistroDeFontes
    cliente: ClienteHttp
    cambio: ServicoDeCambio
    busca: ServicoDeBusca
    comparacao: ServicoDeComparacao
    lista: ServicoDeListaDeDesejos
    historico: ServicoDeHistorico
    agendador: Agendador
    trabalhador: Trabalhador
    engine: AsyncEngine | None = None

    @classmethod
    def montar(
        cls,
        configuracoes: Settings,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        engine: AsyncEngine | None = None,
        fontes: list[Source] | None = None,
    ) -> "Componentes":
        limitador = LimitadorDeRitmo(fabrica_de_sessoes, configuracoes)
        portao = PortaoRobots(configuracoes)
        cliente = ClienteHttp(configuracoes, limitador, portao, fabrica_de_sessoes)
        registro = RegistroDeFontes(
            configuracoes,
            fontes_padrao(cliente, configuracoes) if fontes is None else fontes,
        )
        cambio = ServicoDeCambio(cliente, fabrica_de_sessoes, configuracoes)
        return cls(
            configuracoes=configuracoes,
            fabrica_de_sessoes=fabrica_de_sessoes,
            registro=registro,
            cliente=cliente,
            cambio=cambio,
            busca=ServicoDeBusca(registro, fabrica_de_sessoes),
            comparacao=ServicoDeComparacao(registro, fabrica_de_sessoes, cambio),
            lista=ServicoDeListaDeDesejos(registro, fabrica_de_sessoes),
            historico=ServicoDeHistorico(fabrica_de_sessoes),
            agendador=Agendador(registro, fabrica_de_sessoes),
            trabalhador=Trabalhador(registro, fabrica_de_sessoes, cambio),
            engine=engine,
        )

    @classmethod
    def para_testes(
        cls,
        configuracoes: Settings,
        fabrica_de_sessoes: async_sessionmaker[AsyncSession],
        fontes: list[Source],
    ) -> "Componentes":
        """Monta com fontes injetadas e sem dono do motor.

        O motor pertence à fixture do teste, então ``encerrar`` não o descarta.
        """
        return cls.montar(configuracoes, fabrica_de_sessoes, fontes=fontes)

    async def encerrar(self) -> None:
        await self.agendador.encerrar()
        await self.cliente.aclose()
        if self.engine is not None:
            await self.engine.dispose()


def obter_componentes(request: Request) -> Componentes:
    """Dependência do FastAPI: recupera os componentes montados na aplicação."""
    componentes: Componentes = request.app.state.componentes
    return componentes
