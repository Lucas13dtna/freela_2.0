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
    #: Moeda do orçamento E do `suggested_bid`. Sem ela o Flutter não tem como
    #: saber se "1200" é R$ ou US$, e escreveria o símbolo errado.
    currency: str = "BRL"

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
    #: True quando `suggested_bid` é um valor POR HORA, não o preço do projeto.
    bid_is_hourly: bool = False

    #: A mensagem já renderizada (template + nome do cliente + serviço). O
    #: diálogo de enfileirar pré-preenche isto, EDITÁVEL — você vê e ajusta as
    #: palavras exatas antes de qualquer envio.
    default_message: str

    status: LeadStatus
    auto_rejected_reason: str | None
    first_seen_at: datetime
    #: Apareceu na varredura mais recente. A tela o destaca e o põe no topo até
    #: a próxima varredura, que limpa a marca.
    is_new_batch: bool = False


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
    #: Como a plataforma identifica esta peça. Na Workana é o índice do DOM
    #: (`div id="portfolio-N"`); na Upwork é o TÍTULO, porque o modal de
    #: highlights não expõe id estável — e o título é melhor de qualquer forma,
    #: já que não muda quando o perfil é reordenado.
    external_ref: str
    tags: list[str]
    #: A que plataforma esta peça pertence.
    #:
    #: Sem isto, o seletor do diálogo mostraria as duas listas misturadas, e
    #: escolher uma peça da Workana numa proposta da Upwork mandaria uma
    #: referência que não existe lá — o adapter procuraria por um título
    #: inexistente e a proposta sairia sem portfólio nenhum, em silêncio.
    platform: str = "workana"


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
    #: O TIPO, tirado do nome (`NVS_SAAS.mp4` -> `SAAS`). É por ele que a tela
    #: marca um grupo inteiro de uma vez e a IA escolhe. A regra fica no
    #: backend (`services/anexos.py`), e a tela só a consome.
    suffix: str = ""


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

    # --- Campos do formulário da Upwork ---
    #
    # Defaults seguros: um cliente que não os conheça manda uma proposta
    # idêntica à de antes. "project" e não "milestone" porque o formulário da
    # Upwork abre em marcos, e o default do app não pode ser o default do site.
    payment_mode: str = "project"
    project_duration: str = ""
    boost_connects: int = 0
    #: "Schedule a rate increase", das vagas por hora. Vazio = não propor.
    rate_increase_every: str = ""
    rate_increase_percent: str = ""


class QueueItemOut(BaseModel):
    id: int
    lead_id: int
    lead_title: str
    lead_url: str

    bid_amount: float
    message: str
    currency: str = "BRL"

    status: ProposalStatus
    #: O erro REAL quando falha. O v1 dizia só "Proposal Failed.".
    error: str | None
    attempts: int

    sent_mode: SentMode
    score_at_send: int
    bids_at_send: int | None

    #: Campos do formulário da Upwork. A tela só os mostra na plataforma que os
    #: tem — os mesmos que ela esconde portfólios e anexos fora da Workana.
    payment_mode: str = "project"
    project_duration: str = ""
    boost_connects: int = 0
    rate_increase_every: str = ""
    rate_increase_percent: str = ""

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
    currency: str = "BRL"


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
    currency: str = "BRL"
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
    #: O funil de TODAS as plataformas somadas.
    funnel: "FunnelOut"
    #: O mesmo funil, por plataforma — só as que já enviaram alguma coisa.
    #: As taxas não se somam com sentido (a Workana envia muito e barato, o
    #: Contra é grátis, a Upwork custa connects), então a tela deixa escolher.
    funnels_by_platform: dict[str, "FunnelOut"] = {}
    #: A economia das propostas onde elas CUSTAM. `None` nas plataformas em que
    #: a candidatura é barata — mostrar "1 connect por proposta" para a Workana
    #: seria dar ares de métrica a um número fixo.
    connects: "ConnectsOut | None" = None


class WonRequest(BaseModel):
    #: O valor RENEGOCIADO. O Lucas renegocia antes de fechar, então costuma
    #: diferir do proposto — e é este que segue para a Metrics.
    budget: float | None = None
    deadline: datetime | None = None


class UpdateQueuedRequest(BaseModel):
    """Edição de uma proposta que ainda não saiu.

    Todo campo é opcional: a UI manda só o que mudou, e `None` significa "não
    mexa", não "apague". Sem isso, um diálogo que não carregou os anexos
    limparia os anexos ao salvar o texto.
    """

    bid_amount: float | None = None
    message: str | None = None
    portfolio_refs: list[str] | None = None
    attachment_names: list[str] | None = None
    payment_mode: str | None = None
    project_duration: str | None = None
    boost_connects: int | None = None
    rate_increase_every: str | None = None
    rate_increase_percent: str | None = None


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


class ConnectsOut(BaseModel):
    """Quanto custa ganhar um contrato, em connects.

    `connects_per_win` é `None` enquanto não houve vitória — zero seria a
    mentira agradável ("não custa nada ganhar"), e é justamente o estado
    inicial: connects gastos e nenhum contrato ainda.
    """

    platform: str
    sent: int
    won: int
    connects: int
    revenue: float
    currency: str
    connects_per_win: float | None = None
    revenue_per_win: float | None = None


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
    #: O grupo de anexos escolhido; os nomes abaixo são os arquivos dele.
    suggested_attachment_suffix: str = ""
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


class SourceHealthOut(BaseModel):
    """O resultado de "esta plataforma consegue buscar agora?"."""

    platform: str
    #: A fonte ATIVA: "workana:scraping", "upwork:api".
    source: str
    ok: bool
    detail: str = ""
    #: "scraping" | "api" — a UI mostra por qual caminho a busca está indo.
    mode: str = ""
    uses_browser: bool = True
    min_poll_seconds: int = 0


class BrowserStatus(BaseModel):
    running: bool
    #: A janela fica num canto fora da tela. Substituiu `headless`, que era um
    #: interruptor de detecção disfarçado de conveniência — ver browser.py.
    offscreen: bool = False
    #: Disjuntor aberto: um desafio foi detectado e a automação está parada.
    #: "existe ALGUM bloqueio" — mantido porque a barra de status sempre
    #: perguntou isso, e continua sendo a pergunta certa para um indicador só.
    blocked: bool = False
    block_reason: str = ""
    #: Os bloqueios ativos, plataforma -> motivo. A chave "*" é o global.
    #: Existe porque com duas plataformas "automação bloqueada" sem o nome
    #: manda o Lucas conferir as duas para descobrir qual caiu.
    blocks: dict[str, str] = {}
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
    #: Quais pollers estão de fato rodando agora. `polling_enabled` diz o que
    #: você PEDIU; isto diz o que está acontecendo — e os dois divergem quando
    #: um poller morre ou uma plataforma está bloqueada.
    polling_running: dict[str, bool] = {}
    ai_enabled: bool
    ai_cost_this_month_usd: float

    #: Eventos aguardando entrega na MoveSet Metrics.
    outbox_pending: int

    min_acceptable_price: float
