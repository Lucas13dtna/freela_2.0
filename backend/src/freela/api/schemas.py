"""Schemas da API — o contrato com o app Flutter.

Os enums são serializados pelo VALOR ("workana", "assisted"), coerentes com o
que está gravado no banco. Foi por isso que o `enum_col` existe em `db/models`.
"""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel

from freela.db.models import (
    LeadStatus,
    ProposalStatus,
    SentMode,
)


class LeadOut(BaseModel):
    id: int
    platform: str
    external_id: str
    title: str
    description: str
    url: str
    author: str

    budget_raw: str
    budget_min: float | None
    budget_max: float | None

    bids_count: int | None
    posted_at: datetime | None
    skills: list[str]

    # Dossiê do cliente — o sinal que o v1 ignorava.
    client_rating: float | None
    client_projects_posted: int | None
    client_projects_paid: int | None
    client_paid_percent: float | None
    client_country: str | None

    score: int
    score_breakdown: dict
    ai_analysis: dict

    # Valor que o app vai propor, decidido pela tabela por tipo de serviço.
    # Não é orçamento: é renegociado antes de fechar, e pode ficar ACIMA da
    # faixa anunciada de propósito (é assim que o Lucas se posiciona no
    # trabalho premium).
    suggested_bid: float
    bid_rule: str
    bid_above_announced: bool
    #: True quando o app se recusa a decidir o valor sozinho (ex.: projeto
    #: cotado por hora). Bloqueia o envio automático.
    bid_needs_review: bool
    bid_review_reason: str | None
    budget_hourly: bool

    #: A mensagem já renderizada (template + nome do cliente + serviço). O
    #: diálogo de enfileirar pré-preenche isto, EDITÁVEL — você vê e ajusta as
    #: palavras exatas antes de qualquer envio.
    default_message: str

    status: LeadStatus
    auto_rejected_reason: str | None
    first_seen_at: datetime


class SearchRequest(BaseModel):
    platform: str = "workana"
    category: str = "default"
    page: int = 1
    #: Quantas páginas varrer. As páginas são abertas EM PARALELO. Se vier
    #: `None`, usa o valor de `search_pages` nos ajustes.
    pages: int | None = None


class SearchResponse(BaseModel):
    found: int
    new: int
    leads: list[LeadOut]




class PortfolioOut(BaseModel):
    id: int
    label: str
    #: O índice que a Workana usa no DOM (div id="portfolio-N").
    external_ref: str
    tags: list[str]


class AttachmentOut(BaseModel):
    """Um arquivo de anexo disponível na Workana, identificado pelo NOME.

    Substitui o sistema de índices do v1 — o nome do arquivo é estável, o índice
    não era.
    """

    id: int
    filename: str
    #: O que a IA usa para casar o anexo com o briefing. Sem tags, ela só tem o
    #: nome do arquivo para adivinhar.
    tags: list[str] = []


class TemplateOut(BaseModel):
    """O texto padrão da proposta — o que vem pré-preenchido no diálogo."""

    id: int
    name: str
    body: str
    #: Os marcadores que o `render_message` substitui, para a UI explicar.
    placeholders: dict[str, str] = {}


class UpdateTemplateRequest(BaseModel):
    name: str | None = None
    body: str | None = None


class TemplatePreviewOut(BaseModel):
    """O template já renderizado — como o cliente veria."""

    rendered: str


class UpdatePortfolioRequest(BaseModel):
    label: str | None = None
    tags: list[str] | None = None


class UpdateAttachmentRequest(BaseModel):
    """Só tags. O `filename` NÃO é editável: é a chave que a automação usa para
    achar o arquivo na Workana (`_attach_by_name`) — renomear aqui quebraria o
    envio. Para mudar o nome, renomeie na Workana e sincronize."""

    tags: list[str]


class EnqueueRequest(BaseModel):
    """Você define o preço, escolhe portfólios E anexos. O app só executa."""

    lead_id: int
    bid_amount: float
    message: str | None = None
    #: Índices dos portfólios (por link) a entregar. Você escolhe.
    portfolio_refs: list[str] = []
    #: Nomes dos arquivos de anexo a entregar. Você escolhe.
    attachment_names: list[str] = []


class QueueItemOut(BaseModel):
    id: int
    lead_id: int
    lead_title: str
    lead_url: str

    bid_amount: float
    message: str

    status: ProposalStatus
    #: O erro REAL quando falha. O v1 dizia só "Proposal Failed.".
    error: str | None
    attempts: int

    sent_mode: SentMode
    score_at_send: int
    bids_at_send: int | None

    queued_at: datetime
    sent_at: datetime | None


class QueueOut(BaseModel):
    draining: bool
    sent_today: int
    max_per_day: int
    items: list[QueueItemOut]


# ---------------------------------------------------------------------------
# Pipeline e Dashboard
# ---------------------------------------------------------------------------


class SentProposalOut(BaseModel):
    id: int
    lead_title: str
    lead_url: str
    author: str
    bid_amount: float
    sent_at: datetime | None
    replied_at: datetime | None


class DecidedProposalOut(BaseModel):
    """Uma proposta do HISTÓRICO — já ganha ou já perdida.

    Espelha `followup.DecidedProposal` campo a campo. Ao contrário de
    `SentProposalOut`, carrega o desfecho: sem `outcome_auto` a UI não teria
    como avisar que aquela derrota foi assumida pelo app, e a reversão viraria
    um botão sem contexto.
    """

    id: int
    lead_title: str
    lead_url: str
    author: str
    bid_amount: float
    won_amount: float | None
    sent_at: datetime | None
    replied_at: datetime | None
    outcome: str
    outcome_at: datetime | None
    outcome_auto: bool
    score_at_send: int


class SentOut(BaseModel):
    """As propostas no ar, mais o funil. Aparecem dentro da tela da Fila.

    Não há mais kanban: contrato fechado é da MoveSet Metrics, e uma tela
    inteira só para "aguardando resposta" era mais navegação que informação.
    """

    proposals: list[SentProposalOut]
    funnel: "FunnelOut"


class WonRequest(BaseModel):
    #: O valor RENEGOCIADO. O Lucas renegocia antes de fechar, então costuma
    #: diferir do proposto — e é este que segue para a Metrics.
    budget: float | None = None
    deadline: datetime | None = None


class UpdateProposalRequest(BaseModel):
    bid_amount: float | None = None


class OutboxStatusOut(BaseModel):
    """Estado da entrega para a MoveSet Metrics.

    Fica visível na UI de propósito: um outbox que falha em silêncio é o mesmo
    que não ter integração nenhuma.
    """

    pending: int
    configured: bool
    last_error: str | None = None


class FunnelOut(BaseModel):
    sent: int
    replied: int
    won: int
    lost: int
    pending: int
    #: Quantas das `lost` a varredura assumiu. A UI mostra isto junto da taxa —
    #: uma taxa que melhorou porque o app deduziu derrotas precisa dizer isso.
    lost_auto: int
    reply_rate: float
    win_rate: float
    win_rate_decided: float




class AiAnalysisOut(BaseModel):
    service_type: str
    budget_realism: str
    red_flags: list[str] = []
    suggested_portfolio_refs: list[str] = []
    suggested_attachment_names: list[str] = []
    score_adjustment: int = 0
    summary: str = ""


class AiUsageOut(BaseModel):
    month_cost_usd: float
    month_budget_usd: float
    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    enabled: bool
    has_key: bool
    reason: str | None = None


class DraftRequest(BaseModel):
    amount: float
    extra: str | None = None


class SettingsOut(BaseModel):
    values: dict


class SettingsPatch(BaseModel):
    values: dict


class BrowserStatus(BaseModel):
    running: bool
    #: A janela fica num canto fora da tela. Substituiu `headless`, que era um
    #: interruptor de detecção disfarçado de conveniência — ver browser.py.
    offscreen: bool = False
    #: Disjuntor aberto: um desafio foi detectado e a automação está parada.
    blocked: bool = False
    block_reason: str = ""
    #: O Lucas está com o navegador na mão (login). A automação espera.
    manual_hold: bool = False


class StatusOut(BaseModel):
    """O que a barra de status do app mostra."""

    browser: BrowserStatus

    queue_draining: bool
    queue_size: int
    sent_today: int
    max_per_day: int

    polling_enabled: bool
    ai_enabled: bool
    ai_cost_this_month_usd: float

    #: Eventos aguardando entrega na MoveSet Metrics.
    outbox_pending: int

    min_acceptable_price: float
