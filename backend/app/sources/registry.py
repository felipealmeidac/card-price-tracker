"""Registro de fontes: quem responde a qual jogo, com qual capacidade.

As fontes chegam por injeção, e não são construídas aqui. Isso mantém o registro
ignorante sobre integrações concretas — ele resolve, não instancia — e permite
verificá-lo antes de qualquer fonte real existir.

O ``kind`` é derivado da **configuração**, nunca lido da fonte. Se a fonte
declarasse o próprio, uma loja de 360 s poderia afirmar que responde ao vivo, e a
regra que existe para impedir essa contradição não valeria nada. Aqui a
configuração ganha sempre.
"""

from collections.abc import Iterable

import structlog

from app.config import ProviderSettings, Settings
from app.sources.base import Capability, GameCode, Source, SourceKind

logger = structlog.get_logger(__name__)


class UnknownSource(Exception):
    """Código de fonte que o registro não conhece."""


class RegistroDeFontes:
    """Resolve fontes por jogo, capacidade e tipo."""

    def __init__(self, configuracoes: Settings, fontes: Iterable[Source]) -> None:
        self._configuracoes = configuracoes
        self._fontes: dict[str, Source] = {}

        for fonte in fontes:
            if fonte.code not in configuracoes.providers:
                # Rejeitar aqui, e não no primeiro uso: sem configuração a fonte
                # não tem intervalo mínimo, e sem intervalo não há como respeitar
                # ritmo nenhum. Falhar na partida é bem mais barato que descobrir
                # isso no meio da coleta noturna.
                raise UnknownSource(
                    f"a fonte {fonte.code} não tem provedor correspondente na "
                    "configuração; sem intervalo mínimo não há como respeitar o ritmo"
                )
            self._fontes[fonte.code] = fonte

        logger.info(
            "registro_de_fontes_montado",
            registradas=sorted(self._fontes),
            habilitadas=self.enabled_codes(),
        )

    def _ajustes(self, codigo: str) -> ProviderSettings:
        ajustes = self._configuracoes.providers.get(codigo)
        if ajustes is None:
            raise UnknownSource(f"provedor desconhecido na configuração: {codigo}")
        return ajustes

    def _habilitada(self, codigo: str) -> bool:
        ajustes = self._configuracoes.providers.get(codigo)
        return ajustes is not None and ajustes.enabled

    def get(self, codigo: str) -> Source:
        """A fonte de um código. Levanta nomeando o código quando não existe."""
        fonte = self._fontes.get(codigo)
        if fonte is None:
            raise UnknownSource(f"fonte desconhecida: {codigo}")
        return fonte

    def kind_de(self, codigo: str) -> SourceKind:
        """Tipo derivado do intervalo declarado na configuração (R5.8)."""
        return SourceKind(self._ajustes(codigo).kind)

    def enabled_codes(self) -> list[str]:
        """Códigos registrados e habilitados, em ordem estável."""
        return sorted(c for c in self._fontes if self._habilitada(c))

    def for_game(
        self,
        game: GameCode,
        capability: Capability,
        kind: SourceKind | None = None,
    ) -> list[Source]:
        """Fontes habilitadas que servem o jogo com a capacidade pedida.

        Passando ``kind``, separa as que respondem ao vivo das que só o coletor
        consulta — é assim que a comparação decide o que perguntar agora e o que
        ler do que já foi coletado.
        """
        selecionadas = [
            fonte
            for codigo, fonte in self._fontes.items()
            if self._habilitada(codigo)
            and game in fonte.games
            and capability in fonte.capabilities
            and (kind is None or self.kind_de(codigo) is kind)
        ]
        return sorted(selecionadas, key=lambda f: f.code)
