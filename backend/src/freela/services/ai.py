"""Camada de IA (Claude API).

Duas chamadas por lead, ambas OPCIONAIS — sem chave da API, tudo cai no template
estático e nenhuma tela quebra:

1. **Análise do briefing** (`analyze_briefing`) — saída estruturada via tool-use:
   tipo de serviço, realismo do orçamento, red flags, portfólios/anexos sugeridos
   e um ajuste no score. Guardada em `lead.ai_analysis`.

2. **Redação da proposta** (`draft_proposal_stream`) — streaming, para o texto
   surgir ao vivo na UI. Recebe o briefing + o template + exemplos de trabalhos
   fechados e escreve algo personalizado. A saída passa por `services.estilo`
   antes de chegar à tela, que apaga as marcas de texto gerado — hoje o
   travessão entre espaços.

**Prompt caching:** o prefixo ESTÁVEL (perfil do Lucas + catálogo de portfólio)
vai no `system` com `cache_control`. O briefing volátil vai na mensagem do
usuário — assim o prefixo é reaproveitado entre chamadas e o custo despenca.

Cada chamada grava `AiUsage` (tokens + custo estimado) para o medidor na UI.
"""

from __future__ import annotations

import json
import logging
import os
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime

from pydantic import BaseModel, Field, ValidationError, field_validator
from sqlmodel import Session, select

from freela import config
from freela.db.models import AiUsage, Lead, Platform, PortfolioItem, Proposal
from freela.db.session import get_engine, get_platform_setting, get_setting
from freela.services import estilo, templates
from freela.services.anexos import group_by_suffix
from freela.services.money import format_amount
from freela.services.naming import client_display_name
from freela.services.strategy import platform_of

log = logging.getLogger("freela.ai")

# --------------------------------------------------------------------------
# Preços (USD por milhão de tokens). São ESTIMATIVAS para o medidor de custo —
# a fatura real vem do Console da Anthropic. Ordem de grandeza do Opus.
# --------------------------------------------------------------------------
#: Regra dos preços de cache (vale para todos): leitura = 0,1× a entrada;
#: escrita = 1,25× a entrada (TTL de 5 min). Sonnet 5 está com preço
#: promocional (US$ 2/10) até 31/08/2026 — mantemos o cheio (US$ 3/15) de
#: propósito: é melhor o medidor superestimar do que te surpreender na fatura.
_PRICING: dict[str, dict[str, float]] = {
    "claude-fable-5": {"input": 10.0, "output": 50.0, "cache_read": 1.0, "cache_write": 12.5},
    "claude-opus-4-8": {"input": 5.0, "output": 25.0, "cache_read": 0.5, "cache_write": 6.25},
    "claude-opus-4-7": {"input": 5.0, "output": 25.0, "cache_read": 0.5, "cache_write": 6.25},
    "claude-sonnet-5": {"input": 3.0, "output": 15.0, "cache_read": 0.3, "cache_write": 3.75},
    "claude-haiku-4-5-20251001": {"input": 1.0, "output": 5.0, "cache_read": 0.1, "cache_write": 1.25},
    "claude-haiku-4-5": {"input": 1.0, "output": 5.0, "cache_read": 0.1, "cache_write": 1.25},
}
#: Preço desconhecido → assume Fable 5 (o mais caro), para o medidor nunca
#: SUBestimar o gasto. Prefixo do modelo casa variantes datadas.
_DEFAULT_PRICING = {"input": 10.0, "output": 50.0, "cache_read": 1.0, "cache_write": 12.5}


def _pricing_for(model: str) -> dict[str, float]:
    if model in _PRICING:
        return _PRICING[model]
    # Casa por prefixo: "claude-haiku-4-5-20251001" → "claude-haiku-4-5".
    for nome, precos in _PRICING.items():
        if model.startswith(nome):
            return precos
    return _DEFAULT_PRICING


class AiUnavailable(Exception):
    """A IA não pode rodar: sem chave, desligada, ou estourou o teto de gasto."""


# --------------------------------------------------------------------------
# Disponibilidade
# --------------------------------------------------------------------------


def api_key(session: Session) -> str:
    """A chave: ANTHROPIC_API_KEY no ambiente tem prioridade sobre o banco."""
    return (os.environ.get("ANTHROPIC_API_KEY") or str(get_setting(session, "ai_api_key") or "")).strip()


def is_available(session: Session) -> bool:
    if not bool(get_setting(session, "ai_enabled")):
        return False
    if not api_key(session):
        return False
    return not over_budget(session)


def unavailable_reason(session: Session) -> str | None:
    """Por que a IA não está disponível — para a UI explicar em vez de só falhar."""
    if not bool(get_setting(session, "ai_enabled")):
        return "A IA está desligada nos Ajustes."
    if not api_key(session):
        return "Sem chave da API. Adicione-a nos Ajustes."
    if over_budget(session):
        teto = float(get_setting(session, "ai_monthly_budget_usd") or 0)
        return f"Teto de gasto do mês (US$ {teto:.0f}) atingido."
    return None


def _model(session: Session) -> str:
    return str(get_setting(session, "ai_model") or "claude-opus-4-8")


def _client(session: Session):
    key = api_key(session)
    if not key:
        raise AiUnavailable("Sem chave da API.")
    import anthropic

    return anthropic.Anthropic(api_key=key)


# --------------------------------------------------------------------------
# Custo e medidor
# --------------------------------------------------------------------------


def _cost(model: str, usage) -> float:
    p = _pricing_for(model)
    read = getattr(usage, "cache_read_input_tokens", 0) or 0
    write = getattr(usage, "cache_creation_input_tokens", 0) or 0
    inp = (usage.input_tokens or 0)
    out = (usage.output_tokens or 0)
    return (
        inp * p["input"]
        + out * p["output"]
        + read * p["cache_read"]
        + write * p["cache_write"]
    ) / 1_000_000.0


def _record(session: Session, purpose: str, model: str, usage, lead_id: int | None) -> float:
    custo = _cost(model, usage)
    row = AiUsage(
        purpose=purpose,
        model=model,
        input_tokens=usage.input_tokens or 0,
        output_tokens=usage.output_tokens or 0,
        cache_read_tokens=getattr(usage, "cache_read_input_tokens", 0) or 0,
        cache_write_tokens=getattr(usage, "cache_creation_input_tokens", 0) or 0,
        cost_usd=custo,
        lead_id=lead_id,
    )
    session.add(row)
    session.commit()
    return custo


def _month_start() -> datetime:
    hoje = datetime.now()
    return hoje.replace(day=1, hour=0, minute=0, second=0, microsecond=0)


def month_cost(session: Session) -> float:
    rows = session.exec(select(AiUsage).where(AiUsage.created_at >= _month_start())).all()
    return sum(r.cost_usd for r in rows)


def over_budget(session: Session) -> bool:
    teto = float(get_setting(session, "ai_monthly_budget_usd") or 0)
    if teto <= 0:
        return False
    return month_cost(session) >= teto


@dataclass(slots=True)
class UsageSummary:
    month_cost_usd: float
    month_budget_usd: float
    calls: int
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int
    enabled: bool
    has_key: bool


def usage_summary(session: Session) -> UsageSummary:
    rows = session.exec(select(AiUsage).where(AiUsage.created_at >= _month_start())).all()
    return UsageSummary(
        month_cost_usd=round(sum(r.cost_usd for r in rows), 4),
        month_budget_usd=float(get_setting(session, "ai_monthly_budget_usd") or 0),
        calls=len(rows),
        input_tokens=sum(r.input_tokens for r in rows),
        output_tokens=sum(r.output_tokens for r in rows),
        cache_read_tokens=sum(r.cache_read_tokens for r in rows),
        enabled=bool(get_setting(session, "ai_enabled")),
        has_key=bool(api_key(session)),
    )


# --------------------------------------------------------------------------
# Contexto estável (cacheável)
# --------------------------------------------------------------------------


def _portfolio_catalog(
    session: Session, platform: str | None = None
) -> tuple[list[PortfolioItem], list[PortfolioItem]]:
    """Portfólios e anexos que a IA pode sugerir — SÓ os da plataforma da vaga.

    Sem o filtro (até 24/09/2026), o catálogo levava as peças das três
    plataformas, e a IA sugeria para uma vaga do Contra os índices da Workana
    ("1", "3") e os títulos da Upwork. O diálogo os pré-marcava, e no Contra —
    teto de 3 projetos — os três primeiros eram todos de fora: a candidatura
    abria a seleção, não achava nenhum e travava ali, sem enviar.
    """
    stmt = select(PortfolioItem)
    if platform:
        linha = session.exec(select(Platform).where(Platform.name == platform)).first()
        if linha is not None:
            stmt = stmt.where(PortfolioItem.platform_id == linha.id)
    itens = session.exec(stmt).all()
    portfolios = [i for i in itens if i.kind == "portfolio"]
    anexos = [i for i in itens if i.kind == "attachment"]
    return portfolios, anexos


def _system_blocks(session: Session, platform: str | None = None) -> list[dict]:
    """Prefixo estável do system prompt, marcado para cache.

    O perfil é lido POR PLATAFORMA. Ele já estava em `PLATFORM_OVERRIDABLE`
    desde que os ajustes por plataforma nasceram, mas era lido com `get_setting`
    — ou seja, o override existia no banco, aparecia nos Ajustes, e não
    chegava ao prompt. Um ajuste que não faz nada é indistinguível, para quem o
    configurou, de um que faz.

    Cache: plataformas diferentes têm prefixos diferentes e portanto entradas de
    cache diferentes. É o custo correto — um perfil em inglês e um em português
    não são o mesmo prefixo, e compartilhá-los é que seria errado.
    """
    perfil = str(
        (
            get_platform_setting(session, platform, "ai_profile")
            if platform
            else get_setting(session, "ai_profile")
        )
        or ""
    )
    portfolios, anexos = _portfolio_catalog(session, platform)

    linhas = [perfil, "", "CATÁLOGO DE PORTFÓLIOS (ref → título · tags):"]
    if portfolios:
        for p in portfolios:
            tags = ", ".join(p.tags) if p.tags else "—"
            linhas.append(f"  - ref={p.external_ref} · {p.label} · [{tags}]")
    else:
        linhas.append("  (nenhum portfólio cadastrado)")

    # Os anexos vão por GRUPO (o sufixo do nome), que é o que a IA escolhe:
    # um tipo de trabalho, e não arquivos soltos (24/09/2026). Os nomes ficam
    # sob cada grupo como contexto; as tags do grupo são a união das dos
    # arquivos dele.
    linhas.append("")
    linhas.append("GRUPOS DE ANEXOS (sufixo · arquivos · tags):")
    if anexos:
        por_nome = {a.label: a for a in anexos}
        for sufixo, nomes in group_by_suffix([a.label for a in anexos]).items():
            tags = list(dict.fromkeys(t for n in nomes for t in por_nome[n].tags))
            linhas.append(
                f"  - sufixo={sufixo or '(sem sufixo)'} · {len(nomes)} arquivo(s) · "
                f"[{', '.join(tags) or '—'}]"
            )
            linhas.append(f"      {', '.join(nomes)}")
    else:
        linhas.append("  (nenhum anexo cadastrado)")

    texto = "\n".join(linhas)
    return [{"type": "text", "text": texto, "cache_control": {"type": "ephemeral"}}]


def _briefing_text(lead: Lead) -> str:
    partes = [
        f"TÍTULO: {lead.title}",
        f"ORÇAMENTO ANUNCIADO: {lead.budget_raw or '—'}",
    ]
    # O nome do cliente, raspado do anúncio. É A QUEM a proposta se dirige — e
    # sem ele aqui o modelo passava a saudar o cliente como "Lucas": o perfil
    # (`ai_profile`) é o único lugar com um nome próprio, e é o do REMETENTE.
    # Dar o nome do destinatário desfaz a confusão na origem.
    if lead.author:
        partes.append(
            f"NOME DO CLIENTE (o DESTINATÁRIO, a quem você escreve): "
            f"{client_display_name(lead.author)}"
        )
    if lead.client_rating is not None:
        partes.append(f"REPUTAÇÃO DO CLIENTE: {lead.client_rating}★, {lead.client_country or '—'}")
    if lead.skills:
        partes.append(f"TAGS DA PLATAFORMA: {', '.join(lead.skills)}")
    partes.append("")
    partes.append("BRIEFING:")
    partes.append(lead.description or "(sem descrição)")
    return "\n".join(partes)


# --------------------------------------------------------------------------
# 1) Análise do briefing (estruturada)
# --------------------------------------------------------------------------


class BriefingAnalysis(BaseModel):
    service_type: str = Field(description="Tipo de serviço identificado")
    budget_realism: str = Field(description="realista | inflado | baixo | por_hora | desconhecido")
    red_flags: list[str] = Field(default_factory=list)
    suggested_portfolio_refs: list[str] = Field(default_factory=list)
    #: O GRUPO de anexos escolhido (o sufixo, ex. "SAAS"). É o que o modelo
    #: devolve; `suggested_attachment_names` é derivado dele pelo backend.
    suggested_attachment_suffix: str = ""
    #: Os arquivos do grupo, expandidos por `_so_do_catalogo`. A tela
    #: pré-marca por aqui, como antes do sufixo existir.
    suggested_attachment_names: list[str] = Field(default_factory=list)
    score_adjustment: int = Field(default=0, description="-20 a +20, ajuste fino no score")
    summary: str = Field(default="", description="1-2 frases sobre o encaixe do lead")

    @field_validator(
        "red_flags", "suggested_portfolio_refs", "suggested_attachment_names",
        mode="before",
    )
    @classmethod
    def _lista_de_texto(cls, v: object) -> list[str]:
        """Aceita o que o modelo mandar e normaliza para lista de strings.

        Os refs de portfólio da Workana são ÍNDICES (0, 1, 3...), então o modelo
        frequentemente os devolve como NÚMEROS JSON em vez de strings — e o
        Pydantic v2 não converte int→str sozinho. Sem isto, a análise estourava
        de forma intermitente (dependia do humor do modelo), com 500 na cara do
        usuário DEPOIS da chamada já ter sido paga.
        """
        if v is None:
            return []
        if not isinstance(v, list):
            v = [v]
        return [str(x).strip() for x in v if x is not None and str(x).strip()]

    @field_validator("suggested_attachment_suffix", mode="before")
    @classmethod
    def _sufixo(cls, v: object) -> str:
        """Um sufixo só, como texto. O modelo às vezes devolve lista (`["SAAS"]`)
        mesmo com o schema pedindo string — a mesma família do bug dos refs
        numéricos. Fica o primeiro."""
        if isinstance(v, list):
            v = next((x for x in v if x is not None and str(x).strip()), "")
        return "" if v is None else str(v).strip()

    @field_validator("service_type", "budget_realism", "summary", mode="before")
    @classmethod
    def _texto(cls, v: object) -> str:
        return "" if v is None else str(v)

    @field_validator("score_adjustment", mode="before")
    @classmethod
    def _inteiro(cls, v: object) -> int:
        # Pode vir "5" ou 5.0; e fora da faixa combinada.
        try:
            n = int(float(v))  # type: ignore[arg-type]
        except (TypeError, ValueError):
            return 0
        return max(-20, min(20, n))


_ANALYSIS_TOOL = {
    "name": "record_analysis",
    "description": "Registra a leitura estruturada do briefing.",
    "input_schema": {
        "type": "object",
        "properties": {
            "service_type": {"type": "string"},
            "budget_realism": {
                "type": "string",
                "enum": ["realista", "inflado", "baixo", "por_hora", "desconhecido"],
            },
            "red_flags": {"type": "array", "items": {"type": "string"}},
            "suggested_portfolio_refs": {"type": "array", "items": {"type": "string"}},
            "suggested_attachment_suffix": {
                "type": "string",
                "description": (
                    "O sufixo de UM grupo de anexos do catálogo (ex.: SAAS). "
                    "Vazio se o catálogo não tiver anexos."
                ),
            },
            "score_adjustment": {"type": "integer"},
            "summary": {"type": "string"},
        },
        "required": ["service_type", "budget_realism", "summary"],
    },
}


def _so_do_catalogo(
    analysis: BriefingAnalysis,
    portfolios: list[PortfolioItem],
    anexos: list[PortfolioItem],
) -> None:
    """Descarta sugestões que não existem no catálogo da plataforma.

    O modelo recebe o catálogo certo, mas pode devolver um ref que não está
    nele (inventado, ou de uma análise anterior). Um ref desconhecido não é
    inofensivo: o diálogo o pré-marca sem mostrá-lo, e ele ocupa uma vaga do
    teto de portfólios da plataforma.
    """
    refs = {p.external_ref for p in portfolios}
    fora = [r for r in analysis.suggested_portfolio_refs if r not in refs]
    if fora:
        log.info("sugestões fora do catálogo descartadas: %s", fora)
    analysis.suggested_portfolio_refs = [
        r for r in analysis.suggested_portfolio_refs if r in refs
    ]

    # Anexos: o modelo escolhe um GRUPO, e o backend o expande nos arquivos
    # dele. Um sufixo que não existe (inventado, ou de antes de um renome na
    # Workana) vira nenhum anexo — nunca um grupo parecido.
    grupos = group_by_suffix([a.label for a in anexos])
    sufixo = analysis.suggested_attachment_suffix
    if sufixo and sufixo not in grupos:
        log.info("grupo de anexos fora do catálogo descartado: %s", sufixo)
        sufixo = ""
    analysis.suggested_attachment_suffix = sufixo
    analysis.suggested_attachment_names = list(grupos.get(sufixo, [])) if sufixo else []


def analyze_briefing(session: Session, lead: Lead) -> BriefingAnalysis:
    if not is_available(session):
        raise AiUnavailable(unavailable_reason(session) or "IA indisponível.")

    client = _client(session)
    model = _model(session)
    resp = client.messages.create(
        model=model,
        max_tokens=1024,
        system=_system_blocks(session, platform_of(session, lead)),
        tools=[_ANALYSIS_TOOL],
        tool_choice={"type": "tool", "name": "record_analysis"},
        messages=[
            {
                "role": "user",
                "content": (
                    "Analise este briefing e registre a leitura estruturada. "
                    "Sugira portfólios pelo ref do catálogo, só os que realmente "
                    "casam. Anexos: se houver GRUPOS DE ANEXOS no catálogo, escolha "
                    "EXATAMENTE UM sufixo — o grupo que mais combina com o "
                    "briefing — e devolva só o sufixo, nunca nomes de arquivo."
                    "\n\n" + _briefing_text(lead)
                ),
            }
        ],
    )
    _record(session, "analysis", model, resp.usage, lead.id)

    dados: dict = {}
    for bloco in resp.content:
        if getattr(bloco, "type", None) == "tool_use":
            dados = bloco.input  # type: ignore[assignment]
            break

    # A chamada já foi PAGA neste ponto (o usage está gravado). Se a resposta
    # vier fora do formato, devolve um erro explicado — não um 500 opaco.
    if not dados:
        raise AiUnavailable("A IA não devolveu uma análise estruturada. Tente de novo.")
    try:
        analysis = BriefingAnalysis.model_validate(dados)
    except ValidationError as e:
        log.warning("análise em formato inesperado: %s | dados=%r", e, dados)
        raise AiUnavailable(
            "A IA devolveu a análise num formato inesperado. Tente de novo."
        ) from e

    _so_do_catalogo(analysis, *_portfolio_catalog(session, platform_of(session, lead)))

    # Persiste no lead — a UI mostra o resumo e as sugestões.
    lead.ai_analysis = analysis.model_dump()
    session.add(lead)
    session.commit()
    return analysis


# --------------------------------------------------------------------------
# 2) Redação da proposta (streaming)
# --------------------------------------------------------------------------


def _similar_projects(session: Session, limit: int = 8) -> list[tuple[str, float]]:
    """(título, valor fechado) dos maiores trabalhos que este app já ganhou.

    Lia da tabela de projetos, que se mudou para a MoveSet Metrics. Agora sai
    das propostas com `outcome="won"`, usando o valor RENEGOCIADO (`won_amount`)
    e o título do lead.

    Some da amostra o trabalho direto e por indicação, que nunca passou por
    aqui. Perda pequena para o fim a que serve: a IA está redigindo uma proposta
    de Workana, e o histórico de Workana é justamente a referência certa de tom
    e de faixa de preço.
    """
    ganhas = session.exec(
        select(Proposal).where(Proposal.outcome == "won")
    ).all()
    exemplos = []
    for p in ganhas:
        lead = session.get(Lead, p.lead_id)
        valor = p.won_amount or p.bid_amount
        if lead and valor:
            exemplos.append((lead.title, float(valor)))
    exemplos.sort(key=lambda x: x[1], reverse=True)
    return exemplos[:limit]


def _reais(valor: float, currency: str = "BRL") -> str:
    """Formata um valor na moeda do lead. "R$ 2.500", "US$ 1,200".

    Mantido com este nome, e com BRL no default, porque é chamado em vários
    pontos do prompt e os testes travam a saída em reais. Virou um envelope de
    uma linha sobre `money.format_amount`, para que exista UMA implementação do
    formato — ter duas foi como "R$ 2.500" virou 2,5 no v1.
    """
    return format_amount(valor, currency)


def _posicao_na_faixa(lead: Lead, amount: float) -> str:
    """Onde o valor proposto cai em relação à faixa anunciada — DITO, não deduzido.

    O prompt já trazia os dois números ("ORÇAMENTO ANUNCIADO: Menos de R$ 250" e
    "VALOR A PROPOR: R$ 400"), mas nunca a RELAÇÃO entre eles: o modelo tinha que
    extrair o teto de uma string em texto livre e comparar. Ele costuma acertar,
    mas a orientação de escrita do Lucas diz "é válido mencionar que a proposta
    está acima da faixa" — uma instrução que ASSUME um fato que o prompt não
    afirmava. Num projeto anunciado a R$ 2.500-5.000 com proposta de R$ 1.500, o
    modelo podia anunciar ao cliente que estava cobrando acima da faixa quando
    estava bem abaixo. Erro plausível, e vai direto para o cliente.

    Comparamos contra o `amount` REALMENTE sendo redigido, não contra o valor que
    o app sugeriu: o Lucas edita o preço no diálogo, e `strategy.price_for` só
    conhece a sugestão.
    """
    # Por hora é um caso categórico, não um extremo da faixa: "Menos de R$ 80 /
    # hora" não se compara com um valor fechado de projeto. Dizer "acima" ou
    # "abaixo" aqui seria errado das duas formas.
    if lead.budget_hourly:
        return (
            f"ATENÇÃO — PROJETO COTADO POR HORA: o anúncio diz "
            f"{lead.budget_raw!r}. O valor a propor é FECHADO pelo projeto e não "
            "é comparável ao valor por hora. NÃO diga que a proposta está acima "
            "nem abaixo da faixa."
        )

    moeda = lead.currency or "BRL"
    teto, piso = lead.budget_max, lead.budget_min
    if teto is None and piso is None:
        return (
            "POSIÇÃO DA PROPOSTA: o anúncio não traz faixa de valores. "
            "NÃO afirme nada sobre estar acima ou abaixo dela."
        )

    if teto is not None and amount > teto:
        return (
            f"POSIÇÃO DA PROPOSTA: ACIMA da faixa anunciada — "
            f"{_reais(amount, moeda)} contra um teto de {_reais(teto, moeda)}."
        )
    if piso is not None and amount < piso:
        return (
            f"POSIÇÃO DA PROPOSTA: ABAIXO da faixa anunciada — "
            f"{_reais(amount, moeda)} contra um piso de {_reais(piso, moeda)}."
        )
    return (
        f"POSIÇÃO DA PROPOSTA: DENTRO da faixa anunciada ({lead.budget_raw}). "
        "NÃO diga que está acima dela."
    )


def _draft_prompt(session: Session, lead: Lead, amount: float, extra: str | None) -> str:
    exemplos = _similar_projects(session)
    plataforma = platform_of(session, lead)
    sem_valor = plataforma in config.PLATFORMS_WITHOUT_BID_AMOUNT
    linhas = [_briefing_text(lead), ""]
    if sem_valor:
        # No Contra a candidatura não tem campo de valor. Dar ao modelo um
        # "VALOR A PROPOR" o convidaria a citá-lo — e o cliente leria um preço
        # que não está em lugar nenhum da candidatura.
        linhas.append(
            "ESTA CANDIDATURA NÃO LEVA VALOR: não mencione preço, taxa, "
            "orçamento nem a faixa anunciada. A conversa sobre valor acontece "
            "depois que o cliente responder."
        )
    else:
        linhas += [
            f"VALOR A PROPOR: {_reais(amount, lead.currency or 'BRL')} "
            "(ponto de partida, renegociável).",
            _posicao_na_faixa(lead, amount),
        ]
    if exemplos:
        linhas.append("")
        linhas.append("TRABALHOS JÁ FECHADOS (referência de tom e faixa):")
        for titulo, valor in exemplos:
            # Sem o valor onde a candidatura não tem preço: um número na
            # referência é um número que o modelo pode repetir.
            linhas.append(f"  - {titulo}" if sem_valor else f"  - {titulo} · R$ {valor:.0f}")
    if lead.ai_analysis:
        linhas.append("")
        linhas.append(f"SUA LEITURA PRÉVIA: {json.dumps(lead.ai_analysis, ensure_ascii=False)}")

    # Orientações de escrita do Lucas (editáveis nos Ajustes). Vêm por último,
    # logo antes da instrução final, para pesarem mais na redação.
    guia = str(
        (
            get_platform_setting(session, plataforma, "ai_draft_guidance")
            if plataforma
            else get_setting(session, "ai_draft_guidance")
        )
        or ""
    ).strip()
    if guia:
        linhas.append("")
        linhas.append("ORIENTAÇÕES DE ESCRITA (siga à risca):")
        linhas.append(guia)
    if extra:
        linhas.append("")
        linhas.append(f"INSTRUÇÃO EXTRA PARA ESTE LEAD: {extra}")
    linhas.append("")
    # O IDIOMA, antes de tudo o mais na instrução final.
    #
    # Sem isto, o modelo escreve na língua do prompt — que é português — e um
    # cliente americano recebia uma proposta que ele não lê. É a instrução mais
    # barata do prompt e a que sozinha decide se a proposta serve para alguma
    # coisa, então vem primeiro e é explícita sobre o idioma do BRIEFING não
    # mandar: um projeto redigido em português na Upwork continua sendo para um
    # mercado que responde em inglês.
    idioma = templates.language_for(session, plataforma)
    if idioma == "en":
        linhas.append(
            "IDIOMA: escreva a proposta INTEIRA em inglês americano natural, "
            "não traduzido do português — mesmo que este briefing esteja em "
            "outra língua."
        )
        linhas.append("")

    instrucao = (
        "Escreva APENAS o texto da proposta, pronto para colar. Sem assunto, sem "
        "assinatura, sem placeholders. Curta (um ou dois parágrafos). "
        # A trava: as ORIENTAÇÕES DE ESCRITA autorizam mencionar que a proposta
        # está acima da faixa, e essa autorização soa como afirmação. Ela só vale
        # quando a POSIÇÃO DA PROPOSTA de fato disser isso — o fato manda na
        # orientação, não o contrário.
        "Qualquer menção à faixa de valores do cliente tem que concordar com a "
        "POSIÇÃO DA PROPOSTA acima; ela vence as ORIENTAÇÕES DE ESCRITA em caso "
        "de conflito."
    )
    # Quem escreve é o Lucas; a quem se escreve é o cliente. O modelo já
    # confundiu os dois e assinou saudando o cliente pelo nome do remetente —
    # por isso a regra é explícita e nomeia o cliente correto.
    if lead.author:
        instrucao += (
            f" Se saudar o cliente, use o nome dele — {client_display_name(lead.author)} — exatamente "
            "como está no briefing, nunca outro nome. Lucas é quem ASSINA a "
            "proposta, não o destinatário."
        )
    limite = config.PROPOSAL_MAX_CHARS.get(plataforma or "")
    if limite:
        # O editor corta no limite: uma proposta longa chegaria truncada no
        # meio de uma frase. A margem é para o modelo, que conta mal.
        instrucao += f" No máximo {limite - 200} caracteres, contando espaços."
    linhas.append(instrucao)
    return "\n".join(linhas)


def draft_proposal_stream(lead_id: int, amount: float, extra: str | None = None) -> Iterator[str]:
    """Gera o texto da proposta em pedaços (streaming).

    Abre a PRÓPRIA sessão: como um StreamingResponse consome o gerador depois que
    a função da rota já retornou, a sessão do Depends já estaria fechada aqui.
    """
    with Session(get_engine()) as session:
        if not is_available(session):
            raise AiUnavailable(unavailable_reason(session) or "IA indisponível.")
        lead = session.get(Lead, lead_id)
        if lead is None:
            raise AiUnavailable("Lead não encontrado.")

        client = _client(session)
        model = _model(session)
        with client.messages.stream(
            model=model,
            max_tokens=1200,
            system=_system_blocks(session, platform_of(session, lead)),
            messages=[{"role": "user", "content": _draft_prompt(session, lead, amount, extra)}],
        ) as stream:
            # O texto passa pelo filtro de estilo ANTES de chegar à tela.
            #
            # Aqui e não na rota: este é o único ponto por onde a redação sai, e
            # filtrar na saída significa que o que você lê é exatamente o que
            # será enviado. Filtrar depois, no envio, mostraria na tela um texto
            # e mandaria outro — a diferença é pequena, e é justamente por isso
            # que ninguém a notaria.
            yield from estilo.filtrar_stream(stream.text_stream)
            final = stream.get_final_message()
        _record(session, "drafting", model, final.usage, lead_id)
