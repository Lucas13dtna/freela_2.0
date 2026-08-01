"""Contrato comum das plataformas freelancer.

Qualquer plataforma nova (99Freelas, Upwork...) só precisa implementar este
protocolo — nada na UI, no scoring, no financeiro ou no scheduler muda.

`prepare_proposal` (preenche o formulário) e `submit_proposal` (clica em enviar)
seguem separados porque são passos com riscos diferentes, mas hoje são sempre
chamados EM SEQUÊNCIA, por `send_proposal`, dentro de uma única sessão de
navegador. Os três modos (manual/assistido/autônomo) foram substituídos pela
Fila, e ninguém mais preenche um formulário para aprovar depois — um formulário
aberto esperando aprovação humana significava uma aba parada segurando a sessão.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Protocol, runtime_checkable


@dataclass(slots=True)
class LeadRaw:
    """Um projeto como aparece na listagem, antes de qualquer enriquecimento."""

    external_id: str
    title: str
    url: str
    author: str = ""
    description: str = ""
    budget_raw: str = ""
    budget_min: float | None = None
    budget_max: float | None = None
    #: True quando o valor anunciado é POR HORA, não pelo projeto. Muda tudo:
    #: não faz sentido propor um valor fechado num trabalho cobrado por hora.
    budget_hourly: bool = False
    bids_count: int | None = None
    posted_at: datetime | None = None

    #: Tags que a própria plataforma atribuiu ao projeto ("Motion Graphics",
    #: "Animação"). Sinal forte e gratuito para o scoring e para a IA.
    skills: list[str] = field(default_factory=list)

    # ---- Reputação do cliente (o dossiê escondido no popover da Workana) ----
    #: Nota do cliente, 0 a 5.
    client_rating: float | None = None
    #: Quantos projetos ele já publicou.
    client_projects_posted: int | None = None
    #: Quantos ele efetivamente pagou.
    client_projects_paid: int | None = None
    #: Percentual de pagamento. O sinal mais forte que a plataforma oferece:
    #: quem publica e nunca paga é red flag; quem paga 90% é ouro.
    client_paid_percent: float | None = None
    client_country: str | None = None

    #: True quando a plataforma indica que já nos candidatamos a este projeto.
    already_applied: bool = False


@dataclass(slots=True)
class LeadDetail:
    """O briefing completo, obtido ao abrir a página do projeto."""

    description: str
    bids_count: int | None = None
    client_verified: bool = False
    extra: dict[str, str] = field(default_factory=dict)


@dataclass(slots=True)
class ProposalDraft:
    """Tudo que é necessário para preencher o formulário de proposta."""

    lead_url: str
    message: str
    bid_amount: float
    client_name: str = ""
    service: str = ""
    #: Referências externas dos portfólios (na Workana, o índice posicional).
    portfolio_refs: list[str] = field(default_factory=list)
    #: Anexos por NOME visível — o v1 usava índice posicional, o que exigia o
    #: hack `++Attachs`/`--Attachs` toda vez que um arquivo era adicionado.
    attachment_names: list[str] = field(default_factory=list)


@dataclass(slots=True)
class ProposalResult:
    ok: bool
    message: str = ""
    connects_spent: int = 0


@dataclass(slots=True)
class AccountInfo:
    connects_used: int | None = None
    connects_total: int | None = None
    notifications: int | None = None
    messages: int | None = None


class NotLoggedIn(Exception):
    """A sessão na plataforma expirou.

    Existe como exceção PRÓPRIA porque o modo de falha é traiçoeiro: deslogado,
    o site devolve a página de login com HTTP 200, o parser não acha nenhum
    card, e a busca "termina com sucesso" trazendo zero projetos. O v1 fazia
    exatamente isso — você achava que não havia trabalho, quando na verdade
    estava deslogado.
    """

    def __init__(self, platform: str, login_url: str) -> None:
        self.platform = platform
        self.login_url = login_url
        super().__init__(
            f"Sua sessão na {platform} expirou. Abra o navegador visível e faça login."
        )


class ChallengeDetected(Exception):
    """A plataforma interpôs um desafio: captcha, "verificando seu navegador", 429.

    Existe separada de `NotLoggedIn` porque o tratamento é OPOSTO. Sessão caída se
    resolve LOGANDO — dá para tentar de novo logo em seguida. Desafio se resolve
    PARANDO: cada nova tentativa contra um bloqueio ativo confirma para a
    plataforma que existe um robô do outro lado, e é assim que um bloqueio leve
    (um captcha) vira um pesado (conta suspensa).

    Antes desta exceção o desafio caía no `except` genérico de `_wait_for_content`,
    virava "a listagem não renderizou", e a busca terminava com ZERO leads como se
    fosse sucesso — enquanto a fila seguia tentando de 30 em 30 segundos.
    """

    def __init__(self, platform: str, evidence: str, url: str = "") -> None:
        self.platform = platform
        #: O que denunciou o desafio (seletor que casou, status HTTP, texto).
        #: Vai para o log e para a UI: "bloqueado" sem o porquê é indepurável.
        self.evidence = evidence
        self.url = url
        super().__init__(
            f"A {platform} interpôs um desafio ({evidence}). "
            "A automação parou de propósito — insistir agora piora a situação."
        )


@dataclass(slots=True)
class SearchFilters:
    """Filtros de busca. `page` é 1-indexado, como na URL das plataformas."""

    category: str = "default"
    page: int = 1
    #: Quantas páginas varrer a partir de `page`. Elas são abertas EM PARALELO —
    #: é aqui que o async real paga: o v1, com Selenium bloqueante, só
    #: conseguia uma página por vez.
    pages: int = 1


@runtime_checkable
class PlatformAdapter(Protocol):
    name: str

    def search_url(self, filters: SearchFilters) -> str: ...

    async def search(self, filters: SearchFilters) -> list[LeadRaw]: ...

    async def fetch_detail(self, lead_url: str) -> LeadDetail: ...

    async def send_proposal(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche e envia, do começo ao fim, numa única sessão de navegador."""
        ...

    async def dismiss(self, lead_url: str) -> None: ...

    async def account_info(self) -> AccountInfo: ...
