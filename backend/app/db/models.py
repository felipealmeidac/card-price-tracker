"""Modelo de dados do rastreador de preços.

Duas decisões estruturais que valem ser ditas em voz alta:

**Dinheiro é inteiro em centavos, nunca ponto flutuante.** Float binário não
representa decimal exato — R$ 0,10 vira 0,1000000000000000055 — e o erro se
acumula na conversão para real e na soma. ``fx_rate`` é Float de propósito: taxa
de câmbio é fator, não dinheiro.

**``price_quote`` é append-only.** A linha mais recente por (impressão, mercado)
é o valor da comparação; a série inteira é o gráfico de histórico. Uma tabela só,
sem sincronizar "atual" com "histórico" — que é justamente a classe de bug que
uma tabela separada de preço atual convida. Nenhum código deve fazer UPDATE aqui.

``collection_task`` aponta para um **provedor**, não para um mercado, porque o
ritmo é propriedade do host chamado: uma tarefa do Scryfall rende cotações para
dois mercados. Já ``price_quote`` e ``match_failure`` apontam para o **mercado**,
porque é isso que o usuário compara.

Todos os instantes são gravados em UTC sem tzinfo: o SQLite não guarda offset de
forma confiável, então a convenção é fixa e explícita.

Nomes de tabela e coluna seguem o design (inglês) por serem contrato entre tarefas.
"""

from datetime import UTC, date, datetime

from sqlalchemy import (
    Boolean,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    desc,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def agora_utc() -> datetime:
    """Instante atual em UTC, sem tzinfo — convenção única do banco."""
    return datetime.now(UTC).replace(tzinfo=None)


class Base(DeclarativeBase):
    """Base declarativa comum a todas as tabelas."""


class Game(Base):
    """Um card game: Magic, Pokémon ou Riftbound."""

    __tablename__ = "game"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(8), unique=True)
    name: Mapped[str] = mapped_column(String(64))


class Card(Base):
    """A carta abstrata, independente de edição.

    Os campos normalizados existem para a busca: acentos removidos e caixa
    unificada, de modo que "Raio" e "raio" cheguem à mesma linha.
    """

    __tablename__ = "card"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"))
    name_en: Mapped[str] = mapped_column(String(256))
    name_pt: Mapped[str | None] = mapped_column(String(256))
    normalized_en: Mapped[str] = mapped_column(String(256))
    normalized_pt: Mapped[str | None] = mapped_column(String(256))

    __table_args__ = (
        Index("ix_card_game_normalized_en", "game_id", "normalized_en"),
        Index("ix_card_game_normalized_pt", "game_id", "normalized_pt"),
    )


class Print(Base):
    """Uma impressão concreta: edição, número, idioma e acabamento.

    É este o nível em que preço faz sentido — a mesma carta varia 2 a 5 vezes
    entre edições, e foil costuma valer múltiplos do normal.
    """

    __tablename__ = "print"

    id: Mapped[int] = mapped_column(primary_key=True)
    card_id: Mapped[int] = mapped_column(ForeignKey("card.id"))
    set_code: Mapped[str] = mapped_column(String(16))
    set_name: Mapped[str] = mapped_column(String(128))
    collector_number: Mapped[str | None] = mapped_column(String(32))
    language: Mapped[str] = mapped_column(String(8))
    # 32, e não 16: as variantes do Pokémon TCG são o acabamento, e chegam com
    # nomes como "1stEditionHolofoil". O SQLite ignora o limite, mas a
    # declaração precisa ser verdadeira.
    finish: Mapped[str] = mapped_column(String(32))
    catalog_source: Mapped[str] = mapped_column(String(32))
    external_id: Mapped[str] = mapped_column(String(64))
    released_at: Mapped[date | None] = mapped_column(Date)

    __table_args__ = (
        # Sem esta restrição, uma segunda passada do catálogo duplicaria a base.
        UniqueConstraint(
            "catalog_source", "external_id", name="uq_print_catalog_external"
        ),
    )


class Provider(Base):
    """Quem emite a requisição e carrega o limite de ritmo.

    ``rate_bucket`` permite que hosts distintos dividam um orçamento: as três
    lojas Liga declaram o mesmo Crawl-delay na mesma infraestrutura.
    ``kind`` é derivado do intervalo pelo registro de fontes, não escolhido à mão.
    """

    __tablename__ = "provider"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    kind: Mapped[str] = mapped_column(String(16))
    min_interval_seconds: Mapped[float] = mapped_column(Float)
    rate_bucket: Mapped[str] = mapped_column(String(32))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    last_request_at: Mapped[datetime | None] = mapped_column(DateTime)
    # Preenchido ao receber 403 ou 429: a fonte fica fora até este instante.
    # Persistido de propósito — um bloqueio que some no reinício faz a aplicação
    # voltar batendo na loja que acabou de recusá-la, e é assim que bloqueio
    # temporário vira permanente.
    disabled_until: Mapped[datetime | None] = mapped_column(DateTime)


class Market(Base):
    """A quem o preço pertence — apenas identidade.

    O Scryfall entrega, na mesma resposta, o preço de referência do TCGplayer em
    USD e o do Cardmarket em EUR. Atribuir os dois ao "Scryfall" nomearia o
    mensageiro em vez da loja, por isso mercado é uma entidade própria.

    Quem serve cada mercado fica em ``provider_market``, e não aqui, porque a
    resposta depende do jogo.
    """

    __tablename__ = "market"

    id: Mapped[int] = mapped_column(primary_key=True)
    code: Mapped[str] = mapped_column(String(32), unique=True)
    display_name: Mapped[str] = mapped_column(String(64))
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)


class ProviderMarket(Base):
    """Vínculo (jogo, mercado) → provedor.

    A relação é escopada por jogo, não fixa: o preço do TCGplayer chega pelo
    Scryfall no Magic e pela pokemontcg.io no Pokémon. O mesmo mercado, dois
    provedores — um campo único em ``market`` não conseguiria expressar isso.
    """

    __tablename__ = "provider_market"

    id: Mapped[int] = mapped_column(primary_key=True)
    game_id: Mapped[int] = mapped_column(ForeignKey("game.id"))
    market_id: Mapped[int] = mapped_column(ForeignKey("market.id"))
    provider_id: Mapped[int] = mapped_column(ForeignKey("provider.id"))

    __table_args__ = (
        # Dentro de um jogo, um mercado tem exatamente um provedor. É esta
        # restrição que torna a resolução inequívoca na hora da busca.
        UniqueConstraint(
            "game_id", "market_id", name="uq_provider_market_game_market"
        ),
    )


class PriceQuote(Base):
    """Um ponto de preço. Append-only: nunca sofre UPDATE.

    Guarda o valor original com sua moeda e o equivalente em real, junto da taxa
    aplicada — sem a taxa, um valor convertido é irreproduzível depois.
    """

    __tablename__ = "price_quote"

    id: Mapped[int] = mapped_column(primary_key=True)
    print_id: Mapped[int] = mapped_column(ForeignKey("print.id"))
    market_id: Mapped[int] = mapped_column(ForeignKey("market.id"))
    amount_cents: Mapped[int] = mapped_column(Integer)
    currency: Mapped[str] = mapped_column(String(3))
    amount_brl_cents: Mapped[int | None] = mapped_column(Integer)
    fx_rate: Mapped[float | None] = mapped_column(Float)
    fx_stale: Mapped[bool] = mapped_column(Boolean, default=False)
    listing_url: Mapped[str | None] = mapped_column(Text)
    collected_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)

    __table_args__ = (
        # Serve as duas leituras: a cotação mais recente da comparação e a série
        # inteira do histórico.
        Index(
            "ix_price_quote_print_market_collected",
            "print_id",
            "market_id",
            desc("collected_at"),
        ),
    )


class WishlistItem(Base):
    """Impressão que o usuário acompanha — e que a coleta diária visita."""

    __tablename__ = "wishlist_item"

    id: Mapped[int] = mapped_column(primary_key=True)
    print_id: Mapped[int] = mapped_column(ForeignKey("print.id"), unique=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)


class MatchFailure(Base):
    """Registro de recusa: não casou, ou casou com mais de um candidato.

    Guardar a recusa é o que torna visível uma quebra sistemática de parser —
    uma sequência delas na mesma loja significa que o HTML mudou.
    """

    __tablename__ = "match_failure"

    id: Mapped[int] = mapped_column(primary_key=True)
    print_id: Mapped[int] = mapped_column(ForeignKey("print.id"))
    market_id: Mapped[int] = mapped_column(ForeignKey("market.id"))
    reason: Mapped[str] = mapped_column(String(16))
    candidates_json: Mapped[str] = mapped_column(Text, default="[]")
    occurred_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)


class FxRate(Base):
    """Taxa de câmbio de um par, com o instante em que foi obtida."""

    __tablename__ = "fx_rate"

    id: Mapped[int] = mapped_column(primary_key=True)
    base: Mapped[str] = mapped_column(String(3))
    quote: Mapped[str] = mapped_column(String(3))
    rate: Mapped[float] = mapped_column(Float)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)

    __table_args__ = (UniqueConstraint("base", "quote", name="uq_fx_rate_base_quote"),)


class CollectionRun(Base):
    """Uma execução de coleta: a diária das 03:00, uma manual, ou a de inclusão."""

    __tablename__ = "collection_run"

    id: Mapped[int] = mapped_column(primary_key=True)
    trigger: Mapped[str] = mapped_column(String(16))
    status: Mapped[str] = mapped_column(String(16), default="running")
    points_recorded: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)


class CollectionTask(Base):
    """Intenção de coleta persistida.

    Persistir a fila é o que faz o ritmo sobreviver a reinício: um processo novo
    retoma de onde parou em vez de disparar tudo de uma vez. ``priority`` menor
    roda antes, para que uma carta recém-incluída não espere atrás da varredura
    noturna inteira.
    """

    __tablename__ = "collection_task"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[int | None] = mapped_column(ForeignKey("collection_run.id"))
    print_id: Mapped[int] = mapped_column(ForeignKey("print.id"))
    provider_id: Mapped[int] = mapped_column(ForeignKey("provider.id"))
    status: Mapped[str] = mapped_column(String(16), default="pending")
    priority: Mapped[int] = mapped_column(Integer, default=10)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    last_error: Mapped[str | None] = mapped_column(Text)
    requested_at: Mapped[datetime] = mapped_column(DateTime, default=agora_utc)

    __table_args__ = (
        Index(
            "ix_collection_task_pending", "status", "priority", "requested_at"
        ),
    )
