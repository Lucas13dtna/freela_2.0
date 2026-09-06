"""Rotas REST + WebSocket."""

from __future__ import annotations

import logging
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import StreamingResponse
from sqlmodel import Session, select

from freela import config
from freela.api.events import bus
from freela.api.schemas import (
    AiAnalysisOut,
    AiUsageOut,
    AttachmentOut,
    BrowserStatus,
    DraftRequest,
    EnqueueRequest,
    DecidedProposalOut,
    FunnelOut,
    LeadOut,
    OutboxStatusOut,
    SentOut,
    SentProposalOut,
    PortfolioOut,
    QueueItemOut,
    QueueOut,
    SearchRequest,
    SearchResponse,
    SettingsOut,
    SettingsPatch,
    StatusOut,
    TemplateOut,
    TemplatePreviewOut,
    UpdateAttachmentRequest,
    UpdatePortfolioRequest,
    UpdateProposalRequest,
    UpdateTemplateRequest,
    WonRequest,
)
from freela.browser import BrowserBlocked, ManualHold, browser
from freela.db.models import AiUsage, Lead, OutboxEvent, Platform, PortfolioItem, Proposal
from freela.db.session import get_session, get_setting, platform_by_name, set_setting
from freela.platforms import selectors
from freela.platforms.base import ChallengeDetected, NotLoggedIn, SearchFilters
from freela.services import ai, analytics, followup, outbox
from freela.services import leads as leads_service
from freela.services import queue as queue_service
from freela.services import strategy
from freela.services import templates as templates_service
from freela.services.templates import render_message

log = logging.getLogger("freela.api")

router = APIRouter()


def _to_out(session: Session, lead: Lead) -> LeadOut:
    platform = session.get(Platform, lead.platform_id)
    # Uma classificação só por lead: o preço e a frase do `%service` saem dela.
    # Antes cada um reclassificava o mesmo texto por conta própria — três
    # varreduras de léxico por lead, e duas listas de termos que já divergiam.
    work_class = strategy.classify_lead(session, lead)
    bid = strategy.price_for(session, lead, work_class)
    return LeadOut(
        id=lead.id,  # type: ignore[arg-type]
        platform=platform.name if platform else "?",
        external_id=lead.external_id,
        title=lead.title,
        description=lead.description,
        url=lead.url,
        author=lead.author,
        budget_raw=lead.budget_raw,
        budget_min=lead.budget_min,
        budget_max=lead.budget_max,
        bids_count=lead.bids_count,
        posted_at=lead.posted_at,
        skills=lead.skills,
        client_rating=lead.client_rating,
        client_projects_posted=lead.client_projects_posted,
        client_projects_paid=lead.client_projects_paid,
        client_paid_percent=lead.client_paid_percent,
        client_country=lead.client_country,
        score=lead.score,
        score_breakdown=lead.score_breakdown,
        ai_analysis=lead.ai_analysis,
        suggested_bid=bid.amount,
        bid_rule=bid.rule,
        bid_above_announced=bid.above_announced_range,
        bid_needs_review=bid.needs_review,
        bid_review_reason=bid.review_reason,
        budget_hourly=lead.budget_hourly,
        default_message=render_message(session, lead, work_class),
        status=lead.status,
        auto_rejected_reason=lead.auto_rejected_reason,
        first_seen_at=lead.first_seen_at,
    )


# ----------------------------------------------------------------------
# Leads
# ----------------------------------------------------------------------


@router.get("/leads", response_model=list[LeadOut])
def list_leads(min_score: int = 0, session: Session = Depends(get_session)):
    return [_to_out(session, lead) for lead in leads_service.visible_leads(session, min_score)]


@router.post("/leads/search", response_model=SearchResponse)
async def search_leads(req: SearchRequest, session: Session = Depends(get_session)):
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    paginas = req.pages or int(get_setting(session, "search_pages") or 1)

    try:
        found, new = await leads_service.search_and_store(
            session,
            req.platform,
            SearchFilters(category=req.category, page=req.page, pages=paginas),
        )
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        # Estas TÊM tratamento próprio (ver os handlers em main.py). Precisam
        # passar reto por aqui: engolidas pelo `except Exception` abaixo, uma
        # sessão expirada e um captcha virariam ambos um 502 genérico — que é
        # exatamente a confusão que custou caro antes.
        raise
    except Exception as exc:
        log.exception("busca falhou")
        await bus.log(f"Falha na busca da {req.platform}: {exc}", level="error")
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    return SearchResponse(
        found=len(found),
        new=new,
        leads=[_to_out(session, lead) for lead in found],
    )


@router.post("/leads/{lead_id}/dismiss", response_model=LeadOut)
def dismiss_lead(lead_id: int, session: Session = Depends(get_session)):
    lead = leads_service.dismiss(session, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead não encontrado")
    return _to_out(session, lead)


# ----------------------------------------------------------------------
# Propostas no ar — o desfecho.
#
# O kanban saiu junto com o dashboard: contrato fechado é da MoveSet Metrics,
# que recebe pelo outbox. Ver services/outbox.py.
# ----------------------------------------------------------------------


@router.get("/sent", response_model=SentOut)
def read_sent(session: Session = Depends(get_session)):
    # A varredura roda AQUI, e não num scheduler, porque não existe scheduler
    # neste app — a única task de background é o drainer, e ele só nasce quando
    # você clica. Esta é a rota que a aba Fila busca ao abrir e depois de cada
    # ação de desfecho, então na prática a varredura acontece toda vez que você
    # olha para o assunto. É idempotente: `outcome IS NULL` filtra o resto.
    followup.sweep_auto_lost(session)

    f = analytics.funnel(session)
    return SentOut(
        proposals=[SentProposalOut(**vars(x)) for x in followup.sent_awaiting_outcome(session)],
        # O funil vem junto: é métrica da máquina de propostas, e sem o
        # dashboard ele não teria onde aparecer.
        funnel=FunnelOut(
            sent=f.sent, replied=f.replied, won=f.won, lost=f.lost, pending=f.pending,
            lost_auto=f.lost_auto,
            reply_rate=round(f.reply_rate, 1), win_rate=round(f.win_rate, 1),
            win_rate_decided=round(f.win_rate_decided, 1),
        ),
    )


# ⚠️ ESTA ROTA PRECISA VIR ANTES de `/proposals/{proposal_id}`.
#
# O FastAPI casa por PADRÃO de caminho, na ordem de declaração, e só depois
# valida os tipos — então `/proposals/decided` também casa com
# `/proposals/{proposal_id}` (com `proposal_id="decided"`). Declarada depois,
# esta rota fica inalcançável, e o sintoma é traiçoeiro: em vez de 404, a UI
# recebe **405 Method Not Allowed**, porque o caminho casou e o método não.
# "Method Not Allowed" não sugere nada sobre ordem de rotas.
#
# `test_rotas.py` trava isso.
@router.get("/proposals/decided", response_model=list[DecidedProposalOut])
def read_decided(
    outcome: str = "won", limit: int = 50, session: Session = Depends(get_session)
):
    """O histórico: propostas que já tiveram desfecho, da mais recente à mais antiga.

    Fica FORA de `/sent` de propósito. `/sent` é uma caixa de entrada que você
    quer esvaziar e cabe inteira na resposta; o histórico só cresce, e juntar os
    dois faria a tela da Fila carregar o passado inteiro para mostrar o presente.
    """
    if outcome not in (followup.WON, followup.LOST):
        raise HTTPException(status_code=400, detail="outcome deve ser 'won' ou 'lost'")
    return [
        DecidedProposalOut(**vars(x))
        for x in followup.decided(session, outcome, limit=max(1, min(limit, 200)))
    ]


@router.post("/proposals/{proposal_id}/replied")
async def proposal_replied(proposal_id: int, session: Session = Depends(get_session)):
    if followup.mark_replied(session, proposal_id) is None:
        raise HTTPException(status_code=404, detail="proposta não encontrada")
    return {"ok": True}


@router.post("/proposals/{proposal_id}/lost")
async def proposal_lost(proposal_id: int, session: Session = Depends(get_session)):
    # `auto=False`: quem clicou foi você, e isso fica registrado — é o que
    # separa, no funil e no card, a derrota confirmada da assumida.
    if followup.mark_lost(session, proposal_id, auto=False) is None:
        raise HTTPException(status_code=404, detail="proposta não encontrada")
    return {"ok": True}


@router.post("/proposals/{proposal_id}/won")
async def proposal_won(
    proposal_id: int, req: WonRequest, session: Session = Depends(get_session)
):
    """Marca a proposta como ganha e enfileira o contrato para a Metrics.

    O envio em si é tentado logo em seguida, mas **não é condição de sucesso**:
    se a Metrics estiver fechada, o evento espera na fila e a resposta diz
    quantos estão pendentes.
    """
    p = followup.mark_won(session, proposal_id, budget=req.budget, deadline=req.deadline)
    if p is None:
        raise HTTPException(status_code=404, detail="proposta não encontrada")

    resultado = await outbox.flush(session)
    return {"ok": True, "won_amount": p.won_amount, "outbox": resultado}


@router.patch("/proposals/{proposal_id}")
async def edit_proposal(
    proposal_id: int, req: UpdateProposalRequest, session: Session = Depends(get_session)
):
    if followup.update_proposal(session, proposal_id, bid_amount=req.bid_amount) is None:
        raise HTTPException(status_code=404, detail="proposta não encontrada")
    return {"ok": True}


# ----------------------------------------------------------------------
# Integração com a MoveSet Metrics (mão única: só empurramos)
# ----------------------------------------------------------------------


@router.get("/outbox", response_model=OutboxStatusOut)
def outbox_status(session: Session = Depends(get_session)):
    base = str(get_setting(session, "metrics_base_url") or "")
    chave = str(get_setting(session, "metrics_api_key") or "")
    ultimo = session.exec(
        select(OutboxEvent)
        .where(OutboxEvent.sent_at.is_(None))  # type: ignore[union-attr]
        .order_by(OutboxEvent.id.desc())  # type: ignore[union-attr]
        .limit(1)
    ).first()
    return OutboxStatusOut(
        pending=outbox.pending_count(session),
        configured=bool(base and chave),
        last_error=ultimo.last_error if ultimo else None,
    )


@router.post("/outbox/flush", response_model=OutboxStatusOut)
async def outbox_flush(session: Session = Depends(get_session)):
    await outbox.flush(session)
    return outbox_status(session)


@router.post("/leads/{lead_id}/description")
async def full_description(lead_id: int, session: Session = Depends(get_session)):
    """Captura a descrição COMPLETA da página do projeto (o card traz só um
    trecho). Chamado ao abrir o diálogo de enfileirar, para você ver o briefing
    inteiro na hora de decidir o preço. Idempotente: instantâneo se já capturado.
    """
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead não encontrado")
    await leads_service.ensure_full_description(session, lead)
    return {"description": lead.description, "detail_fetched": lead.detail_fetched}


# ----------------------------------------------------------------------
# IA (Claude API) — opcional. Sem chave, tudo cai no template estático.
# ----------------------------------------------------------------------


@router.get("/ai/usage", response_model=AiUsageOut)
def ai_usage(session: Session = Depends(get_session)):
    s = ai.usage_summary(session)
    return AiUsageOut(
        month_cost_usd=s.month_cost_usd,
        month_budget_usd=s.month_budget_usd,
        calls=s.calls,
        input_tokens=s.input_tokens,
        output_tokens=s.output_tokens,
        cache_read_tokens=s.cache_read_tokens,
        enabled=s.enabled,
        has_key=s.has_key,
        reason=ai.unavailable_reason(session),
    )


@router.post("/leads/{lead_id}/analyze", response_model=AiAnalysisOut)
async def analyze_lead(lead_id: int, session: Session = Depends(get_session)):
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead não encontrado")
    if not ai.is_available(session):
        raise HTTPException(status_code=400, detail=ai.unavailable_reason(session) or "IA indisponível")

    # A IA precisa do briefing COMPLETO — o card traz só um trecho. Abre a
    # página do projeto e captura a descrição inteira antes de analisar.
    if await leads_service.ensure_full_description(session, lead):
        leads_service.rescore(lead, strategy.build_score_config(session))
        session.add(lead)
        session.commit()
        session.refresh(lead)

    try:
        analysis = ai.analyze_briefing(session, lead)
    except ai.AiUnavailable as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    return AiAnalysisOut(**analysis.model_dump())


@router.post("/leads/{lead_id}/draft")
async def draft_lead(lead_id: int, req: DraftRequest, session: Session = Depends(get_session)):
    """Redige a proposta em streaming (texto surge ao vivo na UI).

    Valida a disponibilidade AQUI (com a sessão do request) para poder devolver
    um 400 limpo; o gerador abre a própria sessão para sobreviver ao streaming.
    """
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead não encontrado")
    if not ai.is_available(session):
        raise HTTPException(status_code=400, detail=ai.unavailable_reason(session) or "IA indisponível")

    # Garante o briefing completo antes de redigir (caso você redija sem ter
    # analisado antes). Idempotente: no-op se já foi capturado.
    await leads_service.ensure_full_description(session, lead)

    def gen():
        try:
            yield from ai.draft_proposal_stream(lead_id, req.amount, req.extra)
        except ai.AiUnavailable:
            return

    return StreamingResponse(gen(), media_type="text/plain; charset=utf-8")


# ----------------------------------------------------------------------
# Fila de propostas
# ----------------------------------------------------------------------


def _queue_out(session: Session, p: Proposal) -> QueueItemOut:
    lead = session.get(Lead, p.lead_id)
    return QueueItemOut(
        id=p.id,  # type: ignore[arg-type]
        lead_id=p.lead_id,
        lead_title=lead.title if lead else "(lead removido)",
        lead_url=lead.url if lead else "",
        bid_amount=p.bid_amount,
        message=p.message,
        status=p.status,
        error=p.error,
        attempts=p.attempts,
        sent_mode=p.sent_mode,
        score_at_send=p.score_at_send,
        bids_at_send=p.bids_at_send,
        queued_at=p.queued_at,
        sent_at=p.sent_at,
    )


@router.get("/queue", response_model=QueueOut)
def read_queue(session: Session = Depends(get_session)):
    items = queue_service.queued(session)
    return QueueOut(
        draining=queue_service.drainer.running,
        sent_today=queue_service.sent_today(session),
        max_per_day=int(get_setting(session, "queue_max_per_day")),
        items=[_queue_out(session, p) for p in items],
    )


@router.get("/portfolios", response_model=list[PortfolioOut])
def list_portfolios(session: Session = Depends(get_session)):
    """Seus portfólios (por link), para escolher quais entregar."""
    stmt = select(PortfolioItem).where(PortfolioItem.kind == "portfolio")
    return [
        PortfolioOut(
            id=p.id,  # type: ignore[arg-type]
            label=p.label,
            external_ref=p.external_ref,
            tags=p.tags,
        )
        for p in session.exec(stmt).all()
    ]


@router.post("/portfolios/sync", response_model=list[PortfolioOut])
async def sync_portfolios(session: Session = Depends(get_session)):
    """Lê os títulos reais dos portfólios do perfil, direto da Workana.

    O Lucas atualizou o portfólio desde o v1; isto atualiza os rótulos sem
    renomear à mão. Preserva as tags que ele tenha adicionado.
    """
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    lead = session.exec(
        select(Lead).where(Lead.url != "").order_by(Lead.first_seen_at.desc())  # type: ignore[union-attr]
    ).first()
    if lead is None:
        raise HTTPException(
            status_code=400,
            detail="Busque projetos primeiro — preciso de um formulário para ler os portfólios.",
        )

    try:
        reais = await leads_service.get_adapter("workana").list_portfolios(lead.url)
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"falha ao ler portfólios: {exc}") from exc

    workana = platform_by_name(session, "workana")
    existentes = {
        p.external_ref: p
        for p in session.exec(
            select(PortfolioItem).where(PortfolioItem.kind == "portfolio")
        ).all()
    }
    for ref, titulo in reais:
        if ref in existentes:
            existentes[ref].label = titulo  # atualiza rótulo, preserva tags
            session.add(existentes[ref])
        else:
            session.add(
                PortfolioItem(label=titulo, kind="portfolio", external_ref=ref,
                             platform_id=workana.id)
            )
    session.commit()

    await bus.log(f"{len(reais)} portfólios sincronizados da Workana.")
    return list_portfolios(session)


# ----------------------------------------------------------------------
# Texto padrão da proposta (o template que vem pré-preenchido no diálogo)
# ----------------------------------------------------------------------


def _template_out(t) -> TemplateOut:
    return TemplateOut(
        id=t.id, name=t.name, body=t.body, placeholders=templates_service.PLACEHOLDERS
    )


@router.get("/template", response_model=TemplateOut)
def read_template(session: Session = Depends(get_session)):
    """O texto padrão da proposta. Cria um vazio se ainda não houver nenhum."""
    return _template_out(templates_service.ensure_template(session))


@router.patch("/template", response_model=TemplateOut)
def update_template(req: UpdateTemplateRequest, session: Session = Depends(get_session)):
    t = templates_service.ensure_template(session)
    if req.name is not None and req.name.strip():
        t.name = req.name.strip()
    if req.body is not None:
        t.body = req.body
    session.add(t)
    session.commit()
    session.refresh(t)
    return _template_out(t)


@router.get("/template/preview", response_model=TemplatePreviewOut)
def preview_template(lead_id: int | None = None, session: Session = Depends(get_session)):
    """O template renderizado — o texto exato que o cliente receberia.

    Usa um lead real (o mais recente, ou o que você indicar) para resolver
    `%client` e `%service`. Sem leads, mostra o template cru.
    """
    lead = (
        session.get(Lead, lead_id)
        if lead_id is not None
        else session.exec(
            select(Lead).where(Lead.url != "").order_by(Lead.first_seen_at.desc())  # type: ignore[union-attr]
        ).first()
    )
    if lead is None:
        return TemplatePreviewOut(rendered=templates_service.ensure_template(session).body)
    return TemplatePreviewOut(rendered=render_message(session, lead))


def _clean_tags(tags: list[str]) -> list[str]:
    """Normaliza: sem espaços nas pontas, sem vazias, sem duplicatas, minúsculas.
    A ordem que você digitou é preservada."""
    vistas: set[str] = set()
    limpas: list[str] = []
    for t in tags:
        t = t.strip().lower()
        if t and t not in vistas:
            vistas.add(t)
            limpas.append(t)
    return limpas


@router.patch("/portfolios/{portfolio_id}", response_model=PortfolioOut)
def update_portfolio(
    portfolio_id: int, req: UpdatePortfolioRequest, session: Session = Depends(get_session)
):
    """Rótulo e/ou tags de um portfólio. As tags são o que a IA usa para casar a
    peça com o briefing — cada item aceita quantas você quiser."""
    p = session.get(PortfolioItem, portfolio_id)
    if p is None or p.kind != "portfolio":
        raise HTTPException(status_code=404, detail="portfólio não encontrado")
    if req.label is not None and req.label.strip():
        p.label = req.label.strip()
    if req.tags is not None:
        p.tags = _clean_tags(req.tags)
    session.add(p)
    session.commit()
    session.refresh(p)
    return PortfolioOut(id=p.id, label=p.label, external_ref=p.external_ref, tags=p.tags)  # type: ignore[arg-type]


@router.get("/attachments", response_model=list[AttachmentOut])
def list_attachments(session: Session = Depends(get_session)):
    """Os arquivos de anexo já sincronizados da Workana (por nome)."""
    stmt = select(PortfolioItem).where(PortfolioItem.kind == "attachment")
    return [
        AttachmentOut(id=p.id, filename=p.label, tags=p.tags)  # type: ignore[arg-type]
        for p in session.exec(stmt).all()
    ]


@router.patch("/attachments/{attachment_id}", response_model=AttachmentOut)
def update_attachment(
    attachment_id: int, req: UpdateAttachmentRequest, session: Session = Depends(get_session)
):
    """Só as tags. O nome do arquivo é a chave da automação — não se edita aqui."""
    p = session.get(PortfolioItem, attachment_id)
    if p is None or p.kind != "attachment":
        raise HTTPException(status_code=404, detail="anexo não encontrado")
    p.tags = _clean_tags(req.tags)
    session.add(p)
    session.commit()
    session.refresh(p)
    return AttachmentOut(id=p.id, filename=p.label, tags=p.tags)  # type: ignore[arg-type]


@router.post("/attachments/sync", response_model=list[AttachmentOut])
async def sync_attachments(session: Session = Depends(get_session)):
    """Lê os nomes reais dos anexos direto da Workana e atualiza a lista.

    Substitui a gambiarra do v1 (índices mantidos à mão): o app enumera os
    arquivos que existem AGORA na plataforma, pelo nome. Adicionar ou remover
    arquivos na Workana e clicar em sincronizar mantém tudo em dia.
    """
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    # Precisa de um formulário de proposta qualquer para abrir o modal — os
    # anexos são da conta, iguais em todos.
    lead = session.exec(
        select(Lead).where(Lead.url != "").order_by(Lead.first_seen_at.desc())  # type: ignore[union-attr]
    ).first()
    if lead is None:
        raise HTTPException(
            status_code=400,
            detail="Busque projetos primeiro — preciso de um formulário para ler os anexos.",
        )

    try:
        nomes = await leads_service.get_adapter("workana").list_attachments(lead.url)
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"falha ao ler anexos: {exc}") from exc

    workana = platform_by_name(session, "workana")

    # RECONCILIA em vez de recriar: as TAGS que você escreveu à mão são o dado
    # mais caro aqui (a IA depende delas) e um delete-all as apagaria a cada
    # sincronização. Casa pelo nome, que é a identidade real do anexo.
    existentes = {
        p.label: p
        for p in session.exec(
            select(PortfolioItem).where(PortfolioItem.kind == "attachment")
        ).all()
    }
    atuais = set(nomes)

    # Sumiu da Workana → sai (junto com suas tags, que não servem mais).
    for label, item in existentes.items():
        if label not in atuais:
            session.delete(item)
    # Novo na Workana → entra sem tags, para você preencher.
    for nome in nomes:
        if nome not in existentes:
            session.add(
                PortfolioItem(
                    label=nome, kind="attachment", external_ref=nome, platform_id=workana.id
                )
            )
    session.commit()

    novos = len(atuais - set(existentes))
    await bus.log(f"{len(nomes)} anexos sincronizados da Workana ({novos} novos).")
    return list_attachments(session)


@router.post("/queue", response_model=QueueItemOut)
async def enqueue(req: EnqueueRequest, session: Session = Depends(get_session)):
    """Enfileira uma proposta. VOCÊ define o preço e escolhe os portfólios."""
    try:
        proposal = queue_service.enqueue(
            session,
            lead_id=req.lead_id,
            bid_amount=req.bid_amount,
            message=req.message or render_message(session, session.get(Lead, req.lead_id)),  # type: ignore[arg-type]
            portfolio_refs=req.portfolio_refs,
            attachment_names=req.attachment_names,
        )
    except queue_service.Enqueued as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    await bus.emit("queue_changed")
    return _queue_out(session, proposal)


@router.post("/queue/drain")
async def drain_queue():
    """Começa a escoar a fila, no ritmo configurado."""
    try:
        queue_service.drainer.start()
    except queue_service.QueueBusy as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return {"draining": True}


@router.post("/queue/stop")
async def stop_queue():
    """O botão de pânico. Para a fila na hora."""
    queue_service.drainer.stop()
    return {"draining": False}


@router.delete("/queue/{proposal_id}")
async def cancel_queued(proposal_id: int, session: Session = Depends(get_session)):
    p = queue_service.cancel(session, proposal_id)
    if p is None:
        raise HTTPException(status_code=404, detail="item não encontrado ou já enviado")
    await bus.emit("queue_changed")
    return {"cancelled": proposal_id}


@router.post("/queue/{proposal_id}/sent", response_model=QueueItemOut)
async def mark_sent(proposal_id: int, session: Session = Depends(get_session)):
    """"Eu já mandei esta à mão." Tira a proposta da fila sem reenviar.

    Sem isto, uma proposta que você concluiu no site (o caso do CAPTCHA no meio
    do envio) fica em `QUEUED` para sempre — e o app a reenvia quando a fila
    voltar, gastando outra conexão e mandando duas mensagens ao mesmo cliente.
    """
    p = queue_service.mark_sent_manually(session, proposal_id)
    if p is None:
        raise HTTPException(status_code=404, detail="item não encontrado ou já enviado")
    await bus.emit("queue_changed")
    await bus.log("Proposta marcada como enviada por você.")
    return _queue_out(session, p)


@router.post("/queue/{proposal_id}/retry", response_model=QueueItemOut)
async def retry_queued(proposal_id: int, session: Session = Depends(get_session)):
    """Devolve uma proposta que falhou para a fila."""
    p = queue_service.retry(session, proposal_id)
    if p is None:
        raise HTTPException(status_code=404, detail="item não encontrado ou não falhou")
    await bus.emit("queue_changed")
    return _queue_out(session, p)


# ----------------------------------------------------------------------
# Configuração
# ----------------------------------------------------------------------


#: Chaves secretas: nunca são devolvidas em texto puro pela API. A UI recebe só
#: um marcador ("já configurada" ou vazio) e só reenvia quando você digita uma
#: nova. Assim o segredo não sai do backend a cada leitura de /settings.
#: A chave da Metrics entra aqui pelo mesmo motivo da chave da IA: o
#: backend escuta em localhost, e uma resposta que a carrega é uma chave
#: a um `fetch` de distância.
_SECRET_SETTINGS = {"ai_api_key", "metrics_api_key"}
#: Sentinela que a UI reenvia intacto quando você NÃO quer trocar a chave.
SECRET_KEPT = "__KEEP__"


def _redact_settings(values: dict) -> dict:
    out = dict(values)
    for k in _SECRET_SETTINGS:
        # Devolve só se há algo salvo (marcador), nunca o valor real.
        out[k] = SECRET_KEPT if out.get(k) else ""
    return out


@router.get("/settings", response_model=SettingsOut)
def read_settings(session: Session = Depends(get_session)):
    return SettingsOut(
        values=_redact_settings(
            {key: get_setting(session, key) for key in config.DEFAULT_SETTINGS}
        )
    )


@router.patch("/settings", response_model=SettingsOut)
async def patch_settings(patch: SettingsPatch, session: Session = Depends(get_session)):
    desconhecidas = set(patch.values) - set(config.DEFAULT_SETTINGS)
    if desconhecidas:
        raise HTTPException(status_code=400, detail=f"chaves desconhecidas: {sorted(desconhecidas)}")

    for key, value in patch.values.items():
        # Segredo com a sentinela = "mantenha o que já está salvo": não sobrescreve.
        if key in _SECRET_SETTINGS and value == SECRET_KEPT:
            continue
        set_setting(session, key, value)
    session.commit()

    await bus.status_changed()
    return SettingsOut(
        values=_redact_settings(
            {key: get_setting(session, key) for key in config.DEFAULT_SETTINGS}
        )
    )


# ----------------------------------------------------------------------
# Navegador e barra de status
# ----------------------------------------------------------------------


def _browser_status() -> BrowserStatus:
    return BrowserStatus(
        running=browser.is_running,
        offscreen=browser.offscreen,
        blocked=browser.blocked,
        block_reason=browser.block_reason,
        manual_hold=browser.manual_hold,
    )


@router.post("/browser/start", response_model=BrowserStatus)
async def start_browser(offscreen: bool = False):
    await browser.start(offscreen=offscreen)
    await bus.status_changed()
    return _browser_status()


@router.post("/browser/offscreen", response_model=BrowserStatus)
async def toggle_offscreen(offscreen: bool):
    """Manda a janela para um canto fora da tela, ou traz de volta.

    Substitui o antigo interruptor de headless, que era um interruptor de
    DETECÇÃO disfarçado de conveniência: medimos que, em headless, o Chrome
    anunciava `Sec-CH-UA: "HeadlessChrome"` em toda requisição. Agora o
    navegador é sempre o Chrome real e visível; isto só decide onde a janela
    fica. O login sobrevive à troca — o perfil é persistente.
    """
    await browser.set_offscreen(offscreen)
    await bus.status_changed()
    return _browser_status()


@router.post("/browser/login")
async def open_login(platform: str = "workana"):
    """Entrega o navegador para você fazer login, e SUSPENDE a automação.

    Você faz login normalmente; a sessão fica salva no perfil persistente. Não
    pedimos sua senha em lugar nenhum — quem digita é você, no site.

    Enquanto isto está aberto, nenhuma automação toca o navegador: antes, o
    login abria uma página nova direto no contexto e disputava a mesma sessão
    com uma busca em andamento.
    """
    sel = selectors.load(platform)
    login_url = sel.get("meta", "login_url")

    await browser.begin_manual(login_url)

    await bus.log(f"Navegador aberto para login na {platform}. A automação está pausada.")
    await bus.status_changed()
    return {"opened": login_url, "manual_hold": True}


@router.post("/browser/login/done", response_model=BrowserStatus)
async def finish_login():
    """Você terminou de logar. A automação volta a poder usar o navegador."""
    browser.end_manual()
    await bus.log("Login concluído. Automação liberada.")
    await bus.status_changed()
    return _browser_status()


@router.post("/browser/unblock", response_model=BrowserStatus)
async def unblock_browser():
    """Fecha o disjuntor depois de um desafio.

    Só VOCÊ chama isto, e só depois de abrir a Workana e resolver o que ela
    pediu. O app nunca se libera sozinho: tentar de novo contra um bloqueio
    ativo é exatamente como um captcha vira uma conta suspensa.
    """
    browser.unblock()
    await bus.log("Bloqueio liberado por você. A automação pode voltar.")
    await bus.status_changed()
    return _browser_status()


@router.get("/browser/logged_in")
async def check_login(platform: str = "workana", session: Session = Depends(get_session)):
    """Confere se a sessão ainda vale, sem fazer uma busca inteira."""
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    sel = selectors.load(platform)
    ok = await browser.is_logged_in(
        sel.get("search_urls")["default"], sel.get("meta", "logged_out_marker")
    )
    return {"platform": platform, "logged_in": ok}


@router.get("/status", response_model=StatusOut)
def read_status(session: Session = Depends(get_session)):
    inicio_mes = datetime.now().replace(day=1, hour=0, minute=0, second=0, microsecond=0)
    custo = sum(
        u.cost_usd
        for u in session.exec(select(AiUsage).where(AiUsage.created_at >= inicio_mes)).all()
    )

    fila = queue_service.queued(session)

    return StatusOut(
        browser=_browser_status(),
        queue_draining=queue_service.drainer.running,
        queue_size=len(fila),
        sent_today=queue_service.sent_today(session),
        max_per_day=int(get_setting(session, "queue_max_per_day")),
        polling_enabled=bool(get_setting(session, "polling_enabled")),
        ai_enabled=bool(get_setting(session, "ai_enabled")),
        ai_cost_this_month_usd=round(custo, 4),
        outbox_pending=outbox.pending_count(session),
        min_acceptable_price=float(get_setting(session, "min_acceptable_price")),
    )


@router.post("/leads/rescore")
def rescore_all(session: Session = Depends(get_session)):
    """Recalcula o score de todos os leads visíveis.

    Útil quando você mexe nos pesos: o efeito aparece na hora, sem precisar
    buscar de novo na Workana.

    A resposta já levou um `"pace": cfg.pace.value` que ficou para trás quando o
    `Pace` foi aposentado junto com a meta de receita. `ScoreConfig` não tem esse
    atributo, então a rota estourava AttributeError DEPOIS de recalcular e
    commitar — o trabalho acontecia e a resposta virava 500. Como o botão do app
    não mostrava erro nenhum, o sintoma era "o Repontuar não faz nada".
    """
    cfg = strategy.build_score_config(session)
    afetados = leads_service.visible_leads(session)
    for lead in afetados:
        leads_service.rescore(lead, cfg)
        session.add(lead)
    session.commit()
    return {"rescored": len(afetados)}


# ----------------------------------------------------------------------
# WebSocket: eventos ao vivo
# ----------------------------------------------------------------------


@router.websocket("/ws")
async def websocket(ws: WebSocket):
    await bus.connect(ws)
    try:
        while True:
            # O Flutter não envia comandos por aqui — só escuta. Este receive
            # existe para detectar a desconexão.
            await ws.receive_text()
    except WebSocketDisconnect:
        await bus.disconnect(ws)
    except Exception:
        await bus.disconnect(ws)
