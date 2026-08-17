"""Configuração tipada da aplicação.

Tudo é lido do ambiente com o prefixo ``CPT_`` e validado na partida. Um valor
inválido derruba o processo aqui, com o nome do campo, em vez de aparecer no meio
de uma coleta noturna como comportamento estranho.

Os nomes de campo seguem o design (inglês) por serem contrato entre tarefas.
"""

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# Acima deste intervalo, uma fonte não consegue responder a uma busca ao vivo:
# ninguém espera minutos por um preço. As três lojas Liga declaram 360 s.
LIMITE_COLETA_APENAS_SEGUNDOS = 30.0


class ProviderSettings(BaseModel):
    """Ajustes de um provedor — quem emite a requisição e carrega o ritmo.

    Provedor não é mercado. O Scryfall é um provedor que alimenta dois mercados
    (TCGplayer em USD, Cardmarket em EUR): o ritmo pertence ao provedor, o preço
    pertence ao mercado.

    ``min_interval_seconds`` e ``base_url`` são obrigatórios de propósito. Um
    padrão silencioso para o intervalo faria o coletor martelar uma loja sem que
    ninguém percebesse — o erro precisa ser alto.
    """

    base_url: str
    min_interval_seconds: float = Field(gt=0)
    rate_bucket: str
    enabled: bool = True
    # API pública e documentada para uso programático, em oposição a uma vitrine
    # HTML que raspamos. Decide o comportamento quando o robots.txt não pode ser
    # lido: para raspagem falhamos fechado, porque política desconhecida é
    # tratada como proibição; para API documentada seguimos em frente.
    official_api: bool = False

    @property
    def kind(self) -> str:
        """``collection_only`` quando o ritmo impede consulta ao vivo.

        A regra mora aqui, num lugar só, para que nenhuma fonte possa discordar
        do próprio limite: quem tem intervalo grande simplesmente não pode
        responder a uma busca — o usuário não espera seis minutos.
        """
        limite = LIMITE_COLETA_APENAS_SEGUNDOS
        return "collection_only" if self.min_interval_seconds > limite else "live"


def _provedores_padrao() -> dict[str, ProviderSettings]:
    """Os sete provedores do design, cada um com o ritmo que sua origem declara.

    Os 360 s das três lojas Liga não são escolha nossa: é o ``Crawl-delay`` que a
    plataforma declara no próprio robots.txt. As três compartilham um único balde
    de limite porque são a mesma infraestrutura sob hosts diferentes — um limite
    declarado em comum se lê melhor como orçamento comum.
    """
    return {
        "scryfall": ProviderSettings(
            base_url="https://api.scryfall.com",
            min_interval_seconds=0.1,
            rate_bucket="scryfall",
            official_api=True,
        ),
        "pokemontcg": ProviderSettings(
            base_url="https://api.pokemontcg.io/v2",
            min_interval_seconds=0.1,
            rate_bucket="pokemontcg",
            official_api=True,
        ),
        "riftscribe": ProviderSettings(
            base_url="https://riftscribe.gg",
            min_interval_seconds=1.0,
            rate_bucket="riftscribe",
            official_api=True,
        ),
        "mypcards": ProviderSettings(
            base_url="https://mypcards.com",
            min_interval_seconds=2.0,
            rate_bucket="mypcards",
        ),
        "ligamagic": ProviderSettings(
            base_url="https://www.ligamagic.com.br",
            min_interval_seconds=360.0,
            rate_bucket="liga",
        ),
        "ligapokemon": ProviderSettings(
            base_url="https://www.ligapokemon.com.br",
            min_interval_seconds=360.0,
            rate_bucket="liga",
        ),
        "ligariftbound": ProviderSettings(
            base_url="https://www.ligariftbound.com.br",
            min_interval_seconds=360.0,
            rate_bucket="liga",
        ),
        # O câmbio não serve mercado nenhum, mas é um host que chamamos — e um
        # provedor é justamente "quem emite a requisição e carrega o ritmo".
        # Modelá-lo assim mantém a regra de porta única de saída: todo tráfego
        # passa pelo cliente compartilhado, com os mesmos portões.
        "fx": ProviderSettings(
            base_url="https://economia.awesomeapi.com.br",
            min_interval_seconds=1.0,
            rate_bucket="fx",
            official_api=True,
        ),
    }


class Settings(BaseSettings):
    """Configuração da aplicação inteira.

    ``BaseSettings`` já traz ``extra='forbid'`` e ``validate_default=True``, então
    uma variável escrita errada vira erro e os padrões acima também são validados.
    """

    model_config = SettingsConfigDict(
        env_prefix="CPT_",
        env_nested_delimiter="__",
    )

    # Driver assíncrono: ver app/db/engine.py para o porquê.
    database_url: str = "sqlite+aiosqlite:///./card_price_tracker.db"
    api_host: str = "127.0.0.1"
    api_port: int = Field(default=8000, ge=1, le=65535)

    # A interface roda noutra origem — outra porta no PC, outro esquema no
    # Android —, então sem CORS o navegador bloqueia toda chamada e a aplicação
    # simplesmente não funciona. A lista é explícita, e não `*`, porque esta API
    # não tem autenticação: com origem livre, qualquer página que o usuário
    # abrisse poderia ler a lista de desejos dele e disparar coletas.
    # O empacotamento Android (task 18) acrescenta a origem do Capacitor aqui.
    cors_origins: list[str] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:4173",
            "http://127.0.0.1:4173",
        ]
    )

    providers: dict[str, ProviderSettings] = Field(
        default_factory=_provedores_padrao
    )
