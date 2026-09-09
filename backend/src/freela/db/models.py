"""Modelo de dados do Freela Copilot 2.0.

Duas correções estruturais em relação ao v1:

1. **Identidade real.** Tudo tem `id`. O v1 identificava projetos por
   `título + data`, o que quebrava com títulos repetidos e tornava qualquer
   edição arriscada.

2. **Datas nunca são sobrescritas.** O v1 tinha um único campo `date` que era
   substituído por `datetime.now()` a cada transição, destruindo o histórico.
   Aqui cada momento tem seu próprio campo — é o que torna possível medir
   conversão (proposta → resposta → contrato) e tempo de ciclo.
"""

from __future__ import annotations

from datetime import datetime
from enum import StrEnum
from typing import Any

import sqlalchemy as sa
from sqlalchemy import JSON, Column, UniqueConstraint
from sqlmodel import Field, SQLModel


def _now() -> datetime:
    return datetime.now()


def enum_col(enum_cls: type[StrEnum]) -> sa.Enum:
    """Grava o VALOR do enum ("workana"), não o nome ("WORKANA").

    O default do SQLAlchemy é persistir o nome, o que faria o banco divergir do
    JSON que a API entrega ao Flutter. Aqui os dois falam a mesma língua.
    """
    return sa.Enum(
        enum_cls,
        values_callable=lambda members: [m.value for m in members],
        native_enum=False,
    )


class LeadStatus(StrEnum):
    NEW = "new"
    DISMISSED = "dismissed"
    APPLIED = "applied"
    EXPIRED = "expired"


class DealSource(StrEnum):
    """De onde veio o trabalho. Vai junto no payload para a MoveSet Metrics,
    que é quem calcula comissão — aqui é só rótulo."""

    WORKANA = "workana"
    UPWORK = "upwork"
    CONTRA = "contra"
    DIRECT = "direct"
    REFERRAL = "referral"


class SentMode(StrEnum):
    """Como a proposta entrou na fila.

    O `AUTO` perdeu o produtor quando o preparo automático saiu (08/09/2026). O
    enum fica porque `sent_mode` viaja no payload do outbox para a MoveSet
    Metrics: mexer num contrato entre apps não era parte daquela limpeza.
    """

    MANUAL = "manual"  # você definiu o preço e enfileirou
    AUTO = "auto"  # legado: o app enfileirava sozinho


class ProposalStatus(StrEnum):
    """O ciclo de vida de um item da fila.

    O v1 não tinha nada disso: se um envio falhava, a proposta simplesmente
    sumia e ninguém ficava sabendo. Aqui a falha é um estado, com o erro real e
    a possibilidade de tentar de novo.
    """

    QUEUED = "queued"
    SENDING = "sending"
    SENT = "sent"
    FAILED = "failed"
    CANCELLED = "cancelled"


class Platform(SQLModel, table=True):
    __tablename__ = "platforms"

    id: int | None = Field(default=None, primary_key=True)
    name: str = Field(index=True, unique=True)
    #: Comissão da plataforma. NÃO é imposto — o v1 confundia os dois.
    fee_percent: float = 0.0
    #: Moeda em que esta plataforma anuncia e paga. É o default dos leads dela.
    currency: str = "BRL"
    active: bool = True


class Lead(SQLModel, table=True):
    __tablename__ = "leads"
    __table_args__ = (UniqueConstraint("platform_id", "external_id", name="uq_lead_external"),)

    id: int | None = Field(default=None, primary_key=True)
    platform_id: int = Field(foreign_key="platforms.id", index=True)
    #: Identificador estável vindo da plataforma (slug da URL). É o que permite
    #: deduplicar entre execuções sem depender do título.
    external_id: str = Field(index=True)

    title: str
    description: str = ""
    url: str = ""
    author: str = ""

    budget_raw: str = ""
    budget_min: float | None = None
    budget_max: float | None = None
    #: Moeda deste lead. Nasce da plataforma, mas o adapter pode sobrescrever —
    #: a Workana publica alguns projetos em dólar, e ler "US$ 500" como reais
    #: erraria o score e o preço sugerido por um fator de cinco.
    currency: str = "BRL"
    #: O valor anunciado é POR HORA, não pelo projeto. Nesse caso não faz
    #: sentido propor um valor fechado — o lead vai para revisão manual.
    budget_hourly: bool = False

    bids_count: int | None = None
    posted_at: datetime | None = None

    #: Tags atribuídas pela própria plataforma ("Motion Graphics", "Animação").
    skills: list[str] = Field(default_factory=list, sa_column=Column(JSON))

    # ---- Reputação do cliente ----
    # A Workana esconde isso no popover do card. É o sinal mais forte que a
    # plataforma oferece — e o v1 ignorava por completo.
    client_rating: float | None = None
    client_projects_posted: int | None = None
    client_projects_paid: int | None = None
    #: Percentual de projetos que o cliente efetivamente pagou.
    client_paid_percent: float | None = None
    client_country: str | None = None

    score: int = 0
    score_breakdown: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))

    #: Leitura da IA (opcional). Vazio quando a IA está desligada.
    ai_analysis: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))

    #: True quando a descrição COMPLETA já foi capturada da página do projeto
    #: (o card da listagem traz só um trecho truncado). Enriquecida sob demanda,
    #: na hora de analisar/redigir com a IA. Protege `description` de ser
    #: sobrescrita pelo trecho curto num re-scrape.
    detail_fetched: bool = Field(default=False)

    status: LeadStatus = Field(
        default=LeadStatus.NEW, index=True, sa_type=enum_col(LeadStatus)
    )
    #: Motivo pelo qual o modo `auto` recusou este lead e o mandou para revisão.
    auto_rejected_reason: str | None = None

    first_seen_at: datetime = Field(default_factory=_now, index=True)
    #: A última vez que este projeto apareceu numa varredura.
    #:
    #: Existe por causa do polling. `_discard_untouched` apagava todo lead
    #: intocado a cada busca e o laço seguinte o recriava — inofensivo quando
    #: só se busca clicando, destrutivo num ciclo automático: o poll varre UMA
    #: página e a busca manual varre três, então cada ciclo apagaria o que só
    #: aparece nas páginas 2 e 3, e a lista encolheria sozinha.
    #:
    #: Com este campo o descarte passa a ser por IDADE de última vista, e o
    #: `id` do lead para de mudar a cada ciclo — um diálogo aberto na tela
    #: deixa de apontar para uma linha que não existe mais.
    last_seen_at: datetime | None = Field(default=None, index=True)

    #: Apareceu na varredura MAIS RECENTE desta plataforma.
    #:
    #: É o que sustenta o destaque na lista: os novos sobem para o topo e ficam
    #: marcados até a próxima varredura, que limpa a marca de todos antes de
    #: marcar os seus. Assim o destaque significa sempre "novo desde a última
    #: vez que você olhou", e não "novo algum dia".
    #:
    #: Poderia ser derivado de `first_seen_at >= início do último ciclo`, mas
    #: isso exigiria guardar esse instante em algum lugar e mantê-lo em sincronia
    #: com a varredura. Uma coluna que a própria varredura escreve não pode
    #: dessincronizar.
    is_new_batch: bool = Field(default=False, index=True)
    dismissed_at: datetime | None = None


class Template(SQLModel, table=True):
    __tablename__ = "templates"

    id: int | None = Field(default=None, primary_key=True)
    name: str
    #: A plataforma a que este template pertence. `None` = vale para todas.
    #:
    #: Mesmo padrão de `platform_settings`: o template da plataforma vence, e o
    #: global é o default. Assim a Workana não precisou de linha nenhuma no
    #: banco quando a Upwork ganhou o texto em inglês dela.
    platform_id: int | None = Field(default=None, foreign_key="platforms.id")
    service_type: str | None = None
    body: str
    language: str = "pt"
    times_used: int = 0
    times_won: int = 0
    active: bool = True


class PortfolioItem(SQLModel, table=True):
    """Portfólios e anexos.

    `external_ref` guarda o identificador que a plataforma usa (na Workana, o
    índice do portfólio). `tags` é o que permite à IA casar um briefing com as
    peças certas — o v1 não tinha nada disso.
    """

    __tablename__ = "portfolio_items"

    id: int | None = Field(default=None, primary_key=True)
    label: str
    platform_id: int | None = Field(default=None, foreign_key="platforms.id")
    kind: str = "portfolio"  # portfolio | attachment
    external_ref: str = ""
    tags: list[str] = Field(default_factory=list, sa_column=Column(JSON))


class Proposal(SQLModel, table=True):
    """Uma proposta — enfileirada, enviada ou falha.

    A FILA é o centro do desenho: você triaga vários leads rápido (define o
    preço, enfileira), e o app escoa a fila sozinho, no seu ritmo, enquanto você
    faz outra coisa. Isso separa a DECISÃO (rápida, humana) da EXECUÇÃO (lenta,
    mecânica) — que era o gargalo do modelo "preparar → revisar → enviar", em
    que cada proposta te prendia esperando o navegador.

    Uma proposta enfileirada É uma proposta que ainda não foi enviada, por isso
    ela vive nesta mesma tabela em vez de uma tabela à parte.
    """

    __tablename__ = "proposals"

    id: int | None = Field(default=None, primary_key=True)
    lead_id: int = Field(foreign_key="leads.id", index=True)
    template_id: int | None = Field(default=None, foreign_key="templates.id")

    bid_amount: float
    #: A moeda do `bid_amount`, CONGELADA no enfileiramento — como
    #: `score_at_send`. O histórico precisa saber em que moeda o número era,
    #: independente de o lead ainda existir ou de a plataforma ter mudado de
    #: configuração depois.
    currency: str = "BRL"
    message: str
    #: Índices dos portfólios a entregar (os `external_ref` da Workana), que
    #: VOCÊ escolheu ao enfileirar.
    portfolio_refs: list[str] = Field(default_factory=list, sa_column=Column(JSON))
    attachment_names: list[str] = Field(default_factory=list, sa_column=Column(JSON))

    status: ProposalStatus = Field(
        default=ProposalStatus.QUEUED, index=True, sa_type=enum_col(ProposalStatus)
    )
    #: A mensagem de erro REAL quando o envio falha. O v1 mostrava
    #: "Proposal Failed." e engolia a causa.
    error: str | None = None
    attempts: int = 0

    #: Desfecho da proposta, para o funil de conversão. None = ainda pendente.
    #: "won" quando virou contrato, "lost" quando não deu.
    outcome: str | None = None
    #: Quando o desfecho foi registrado — para ganha E para perdida.
    #:
    #: Faltava: `mark_lost` não gravava data nenhuma, embora o cabeçalho do
    #: followup prometesse que "cada transição grava a SUA data". Sem isto,
    #: "quando perdi" era irrecuperável e o histórico não tinha por onde ordenar.
    #: `won_at` continua existindo à parte porque o payload do outbox depende
    #: dele (`dates.hired_at`), e mexer nisso reingeriria contratos na Metrics.
    outcome_at: datetime | None = None
    #: True quando foi o APP que assumiu a derrota pelo tempo decorrido, não
    #: você. Sem esta distinção, "eu decidi" e "o app chutou" ficam iguais no
    #: banco — e reverter uma perda automática vira adivinhação.
    outcome_auto: bool = False

    #: Registro MÍNIMO do contrato fechado. O contrato em si — dinheiro,
    #: entregas, parcelas — vive na MoveSet Metrics, não aqui; estes dois campos
    #: existem só para o que este app ainda precisa saber: quanto e quando, para
    #: dar exemplos de "trabalhos já fechados" à IA na hora de redigir.
    #:
    #: `won_amount` é o valor RENEGOCIADO, que costuma diferir de `bid_amount`.
    won_amount: float | None = None
    won_at: datetime | None = None

    #: Quem enfileirou: você ou o app. Permite comparar a conversão dos dois.
    sent_mode: SentMode = Field(default=SentMode.MANUAL, sa_type=enum_col(SentMode))
    #: Score e concorrência congelados no momento do envio, para auditoria e
    #: para o dashboard responder depois: "propostas em leads saturados
    #: convertem menos?"
    score_at_send: int = 0
    bids_at_send: int | None = None

    connects_spent: int = 0

    # --- Campos do formulário da Upwork, congelados no enfileiramento ---
    #
    # Congelados como `bid_amount` e `score_at_send`: o ajuste global pode mudar
    # depois, e o histórico precisa dizer o que ESTA proposta usou.
    #: "project" | "milestone".
    payment_mode: str = "project"
    #: A duração escolhida no formulário. Vazio = não preenchida.
    project_duration: str = ""
    #: Lance de boost, em connects. 0 = sem boost, que é a verdade de toda
    #: proposta já gravada — a Workana não tem leilão.
    boost_connects: int = 0
    #: "Schedule a rate increase", das vagas por hora da Upwork. Vazio = não
    #: propor aumento, que é a verdade de tudo o que já está no banco.
    rate_increase_every: str = ""
    rate_increase_percent: str = ""

    created_at: datetime = Field(default_factory=_now)
    queued_at: datetime = Field(default_factory=_now, index=True)
    sent_at: datetime | None = Field(default=None, index=True)
    replied_at: datetime | None = None


class OutboxEvent(SQLModel, table=True):
    """Um evento a entregar para a MoveSet Metrics.

    A Metrics é um app à parte, que na maior parte do tempo está FECHADA — você
    a abre para olhar um número. Um POST direto na hora de fechar o contrato
    perderia o evento justamente nesse caso, que é o caso comum.

    Por isso o evento é gravado aqui **na mesma transação** do fato de negócio:
    se o commit falha, nem o fechamento nem o evento acontecem, e os dois nunca
    ficam dessincronizados. Um flusher em background entrega depois, com retry.

    Ver `docs/INTEGRATION.md` da Metrics, seção "O padrão de outbox".
    """

    __tablename__ = "outbox_events"

    id: int | None = Field(default=None, primary_key=True)
    endpoint: str = "/ingest/deal"
    payload: dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON))
    #: Torna o reenvio seguro: uma chave já processada pela Metrics vira no-op.
    #: Deriva do FATO (e de quando ele ocorreu), nunca de `datetime.now()` — se
    #: mudasse a cada tentativa, não protegeria de nada.
    idempotency_key: str = ""

    attempts: int = 0
    last_error: str | None = None
    created_at: datetime = Field(default_factory=_now, index=True)
    #: None = pendente. Preenchido = entregue (ou descartado por erro definitivo).
    sent_at: datetime | None = Field(default=None, index=True)


class AiUsage(SQLModel, table=True):
    """Cada chamada à Claude API. Alimenta o medidor de custo na UI."""

    __tablename__ = "ai_usage"

    id: int | None = Field(default=None, primary_key=True)
    created_at: datetime = Field(default_factory=_now, index=True)
    purpose: str  # analysis | drafting
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    cost_usd: float = 0.0
    lead_id: int | None = Field(default=None, foreign_key="leads.id")


class Setting(SQLModel, table=True):
    """Configuração chave/valor. Os defaults vivem em `config.DEFAULT_SETTINGS`."""

    __tablename__ = "settings"

    key: str = Field(primary_key=True)
    value: Any = Field(default=None, sa_column=Column(JSON))
