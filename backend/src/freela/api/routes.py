"""Rotas REST + WebSocket."""

from __future__ import annotations

import logging

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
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
    ConnectsOut,
    OutboxStatusOut,
    SentOut,
    SentProposalOut,
    PortfolioOut,
    QueueItemOut,
    QueueOut,
    SearchRequest,
    SearchResponse,
    SettingsOut,
    SourceHealthOut,
    SettingsPatch,
    StatusOut,
    TemplateOut,
    TemplatePreviewOut,
    UpdateAttachmentRequest,
    UpdatePortfolioRequest,
    UpdateProposalRequest,
    UpdateQueuedRequest,
    UpdateTemplateRequest,
    WonRequest,
)
from freela.browser import BrowserBlocked, ManualHold, browser
from freela.db.models import (
    Lead,
    OutboxEvent,
    Platform,
    PortfolioItem,
    Proposal,
)
from freela.db.session import (
    get_platform_setting,
    get_session,
    get_setting,
    platform_by_name,
    set_setting,
)
from freela.platforms import selectors
from freela.platforms.base import (
    ChallengeDetected,
    NotLoggedIn,
    ProposalDraft,
    SearchFilters,
)
from freela.services import ai, analytics, anexos, followup, outbox, poller
from freela.services import leads as leads_service
from freela.services import queue as queue_service
from freela.services import strategy, telegram
from freela.services import templates as templates_service
from freela.services.telegram_bot import bot as telegram_bot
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
        currency=lead.currency or (platform.currency if platform else "BRL"),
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
        bid_is_hourly=bid.is_hourly,
        default_message=render_message(session, lead, work_class),
        status=lead.status,
        auto_rejected_reason=lead.auto_rejected_reason,
        first_seen_at=lead.first_seen_at,
        is_new_batch=lead.is_new_batch,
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

    # Por PLATAFORMA, e limitado pelo que a fonte tolera. O ajuste global vale
    # 3 (o da Workana); herdá-lo na Upwork abria três abas em paralelo contra a
    # Cloudflare e derrubava a busca inteira.
    paginas = req.pages or int(
        get_platform_setting(session, req.platform, "search_pages") or 1
    )
    try:
        teto = int(getattr(leads_service.get_source(req.platform), "max_search_pages", 1))
        paginas = max(1, min(paginas, teto))
    except LookupError:
        pass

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


def _funnel_out(f: analytics.Funnel) -> FunnelOut:
    return FunnelOut(
        sent=f.sent, replied=f.replied, won=f.won, lost=f.lost, pending=f.pending,
        lost_auto=f.lost_auto,
        reply_rate=round(f.reply_rate, 1), win_rate=round(f.win_rate, 1),
        win_rate_decided=round(f.win_rate_decided, 1),
    )


@router.get("/sent", response_model=SentOut)
def read_sent(session: Session = Depends(get_session)):
    # A varredura roda AQUI, e não num scheduler, porque não existe scheduler
    # neste app — a única task de background é o drainer, e ele só nasce quando
    # você clica. Esta é a rota que a aba Fila busca ao abrir e depois de cada
    # ação de desfecho, então na prática a varredura acontece toda vez que você
    # olha para o assunto. É idempotente: `outcome IS NULL` filtra o resto.
    followup.sweep_auto_lost(session)

    f = analytics.funnel(session)
    por_plataforma = {
        p.name: analytics.funnel(session, p.name)
        for p in session.exec(select(Platform).order_by(Platform.id)).all()
    }
    # Só a Upwork: é a única plataforma onde a proposta custa. Na Workana
    # `connects_spent` é 1 fixo, e uma "métrica" sobre um número fixo é ruído.
    eco = analytics.connects_economics(session, "upwork")
    return SentOut(
        proposals=[SentProposalOut(**vars(x)) for x in followup.sent_awaiting_outcome(session)],
        # O funil vem junto: é métrica da máquina de propostas, e sem o
        # dashboard ele não teria onde aparecer.
        funnel=_funnel_out(f),
        funnels_by_platform={
            nome: _funnel_out(fp) for nome, fp in por_plataforma.items() if fp.sent
        },
        connects=ConnectsOut(
            platform=eco.platform,
            sent=eco.sent,
            won=eco.won,
            connects=eco.connects,
            revenue=round(eco.revenue, 2),
            currency=eco.currency,
            connects_per_win=(
                round(eco.connects_per_win, 1) if eco.connects_per_win else None
            ),
            revenue_per_win=(
                round(eco.revenue_per_win, 2) if eco.revenue_per_win else None
            ),
        )
        if eco.sent
        else None,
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
# IA — só pelo plano Claude (nunca a API paga). Opcional: sem o plano,
# tudo cai no template estático.
# ----------------------------------------------------------------------


@router.get("/ai/usage", response_model=AiUsageOut)
def ai_usage(session: Session = Depends(get_session)):
    return AiUsageOut(
        enabled=bool(get_setting(session, "ai_enabled")),
        reason=ai.unavailable_reason(session),
        source=ai.source(session),
    )


@router.post("/leads/{lead_id}/analyze", response_model=AiAnalysisOut)
async def analyze_lead(lead_id: int, session: Session = Depends(get_session)):
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="lead não encontrado")
    # Fora do event loop: `is_available` pode esperar até 30 s pelo `claude auth
    # status`, e a análise até 240 s pelo `claude -p`. No loop, isso congelava o
    # /health, o WebSocket, os pollers e o bot do Telegram durante a análise.
    if not await run_in_threadpool(ai.is_available, session):
        raise HTTPException(status_code=400, detail=ai.unavailable_reason(session) or "IA indisponível")

    # A IA precisa do briefing COMPLETO — o card traz só um trecho. Abre a
    # página do projeto e captura a descrição inteira antes de analisar.
    if await leads_service.ensure_full_description(session, lead):
        plat = session.get(Platform, lead.platform_id)
        leads_service.rescore(
            lead, strategy.build_score_config(session, plat.name if plat else None)
        )
        session.add(lead)
        session.commit()
        session.refresh(lead)

    try:
        analysis = await run_in_threadpool(ai.analyze_briefing, session, lead)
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

    # Puxa o primeiro pedaço AQUI, antes de abrir o streaming: é nele que a API
    # recusa (sem crédito, chave inválida). Depois do 200 enviado, o erro só
    # poderia cortar o texto em silêncio; antes, vira um 400 com o motivo.
    pedacos = ai.draft_proposal_stream(lead_id, req.amount, req.extra)
    try:
        primeiro = await run_in_threadpool(next, pedacos, "")
    except ai.AiUnavailable as e:
        raise HTTPException(status_code=400, detail=str(e)) from e

    def gen():
        yield primeiro
        try:
            yield from pedacos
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
        currency=p.currency or "BRL",
        message=p.message,
        status=p.status,
        error=p.error,
        attempts=p.attempts,
        sent_mode=p.sent_mode,
        score_at_send=p.score_at_send,
        bids_at_send=p.bids_at_send,
        payment_mode=p.payment_mode,
        project_duration=p.project_duration,
        boost_connects=p.boost_connects,
        rate_increase_every=p.rate_increase_every,
        rate_increase_percent=p.rate_increase_percent,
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
    nomes = {p.id: p.name for p in session.exec(select(Platform)).all()}
    return [
        PortfolioOut(
            id=p.id,  # type: ignore[arg-type]
            label=p.label,
            external_ref=p.external_ref,
            tags=p.tags,
            platform=nomes.get(p.platform_id, "workana"),
        )
        for p in session.exec(stmt).all()
    ]


@router.post("/portfolios/sync", response_model=list[PortfolioOut])
async def sync_portfolios(
    platform: str = "workana", session: Session = Depends(get_session)
):
    """Lê os títulos reais dos portfólios do perfil, direto da plataforma.

    Atualiza os rótulos sem renomear à mão, e preserva as tags que você tenha
    adicionado — elas são o que a IA usa para casar peça com briefing, e
    perdê-las numa sincronização seria trocar o trabalho manual de renomear
    pelo de re-etiquetar.

    ONDE ler muda por plataforma: na Upwork é o seu PERFIL; na Workana é o
    formulário de proposta de um projeto qualquer, porque lá os portfólios só
    existem dentro dele. O da Workana é um padrão que um usuário não produz —
    por isso a operação é RARA e explícita (um botão), nunca automática.
    """
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    # A UPWORK lê do PERFIL, não de um formulário de proposta.
    #
    # Lá os portfólios moram no perfil, e a diferença deixou de ser estética em
    # 09/09/2026: a Upwork recusa abrir o formulário quando o saldo não cobre a
    # vaga (modal "Buy Connects"), então a sincronização passou a depender de
    # ter connects para uma operação que não gasta nenhum.
    if platform == "upwork":
        perfil = str(get_setting(session, "upwork_profile_url") or "").strip()
        if not perfil:
            raise HTTPException(
                status_code=400,
                detail=(
                    "Preencha `upwork_profile_url` nos Ajustes — é de lá que os "
                    "portfólios são lidos."
                ),
            )
        return await _sincronizar_portfolios(session, platform, perfil)

    # Um lead DESTA plataforma, e o MAIS BARATO que houver.
    #
    # A plataforma importa porque o formulário de uma não abre na outra: sem o
    # filtro, sincronizar a Upwork abriria a URL de um projeto da Workana.
    #
    # O preço importa por um motivo que só apareceu usando (09/09/2026): a
    # Upwork RECUSA abrir o formulário quando o saldo não cobre o custo daquela
    # vaga. Pegando o lead mais recente, a sincronização caiu numa vaga por hora
    # de "mais de 6 meses" — das mais caras — e não abriu com 16 connects no
    # saldo. Ordenar pelo orçamento anunciado é o melhor proxy que temos: o
    # custo em connects acompanha o tamanho do projeto, e o `connects_required`
    # real só é legível DENTRO da página, que é justamente o que não abre.
    #
    # `budget_min IS NULL` primeiro no ORDER BY empurra para o fim as vagas sem
    # valor anunciado — que na Upwork são as por hora, as mais caras.
    alvo = platform_by_name(session, platform)
    lead = session.exec(
        select(Lead)
        .where(Lead.url != "", Lead.platform_id == alvo.id)
        .order_by(
            Lead.budget_min.is_(None),  # type: ignore[union-attr]
            Lead.budget_min.asc(),  # type: ignore[union-attr]
        )
    ).first()
    if lead is None:
        raise HTTPException(
            status_code=400,
            detail=(
                f"Busque projetos na {platform} primeiro — preciso de um "
                "formulário para ler os portfólios."
            ),
        )

    return await _sincronizar_portfolios(session, platform, lead.url)


async def _sincronizar_portfolios(session: Session, platform: str, url: str):
    """Lê os portfólios daquela URL e grava, preservando as tags.

    Uma só para as duas plataformas: o que muda é ONDE ler — o perfil na
    Upwork, o formulário de proposta na Workana —, e não o que fazer com o
    resultado. Duas cópias divergiriam na primeira vez que alguém mexesse em
    uma delas, e as tags são o que a IA usa para casar peça com briefing:
    perdê-las numa sincronização seria trocar o trabalho de renomear pelo de
    re-etiquetar.
    """
    adapter = leads_service.get_adapter(platform)
    if not hasattr(adapter, "list_portfolios"):
        raise HTTPException(
            status_code=400, detail=f"a {platform} não expõe portfólios por proposta"
        )
    try:
        reais = await adapter.list_portfolios(url)
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"falha ao ler portfólios: {exc}") from exc

    plataforma = platform_by_name(session, platform)
    # Por PLATAFORMA, e não por `external_ref` solto.
    #
    # A Workana identifica portfólio por índice posicional ("0", "1", "2"...).
    # Qualquer outra plataforma que também use números — e a Upwork é candidata
    # — colidiria: sincronizar uma renomearia os portfólios da outra, em
    # silêncio, e a proposta entregaria a peça errada ao cliente.
    existentes = {
        p.external_ref: p
        for p in session.exec(
            select(PortfolioItem).where(
                PortfolioItem.kind == "portfolio",
                PortfolioItem.platform_id == plataforma.id,
            )
        ).all()
    }
    for ref, titulo in reais:
        if ref in existentes:
            existentes[ref].label = titulo  # atualiza rótulo, preserva tags
            session.add(existentes[ref])
        else:
            session.add(
                PortfolioItem(label=titulo, kind="portfolio", external_ref=ref,
                             platform_id=plataforma.id)
            )
    session.commit()

    await bus.log(f"{len(reais)} portfólios sincronizados da {platform}.")
    return list_portfolios(session)


# ----------------------------------------------------------------------
# Texto padrão da proposta (o template que vem pré-preenchido no diálogo)
# ----------------------------------------------------------------------


def _template_out(t) -> TemplateOut:
    return TemplateOut(
        id=t.id, name=t.name, body=t.body, placeholders=templates_service.PLACEHOLDERS
    )


@router.get("/template", response_model=TemplateOut)
def read_template(
    platform: str | None = None, session: Session = Depends(get_session)
):
    """O texto padrão da proposta, opcionalmente o DESTA plataforma.

    Sem `platform`, o global — que é o da Workana, já que ela não tem template
    próprio. Com, o dela; e se não existir, um é criado já com o texto do idioma
    configurado, para você editar em vez de escrever do zero.
    """
    return _template_out(templates_service.ensure_template(session, platform))


@router.patch("/template", response_model=TemplateOut)
def update_template(
    req: UpdateTemplateRequest,
    platform: str | None = None,
    session: Session = Depends(get_session),
):
    t = templates_service.ensure_template(session, platform)
    if req.name is not None and req.name.strip():
        t.name = req.name.strip()
    if req.body is not None:
        t.body = req.body
    session.add(t)
    session.commit()
    session.refresh(t)
    return _template_out(t)


@router.get("/template/preview", response_model=TemplatePreviewOut)
def preview_template(
    lead_id: int | None = None,
    platform: str | None = None,
    session: Session = Depends(get_session),
):
    """O template renderizado — o texto exato que o cliente receberia.

    Usa um lead real para resolver `%client` e `%service`. Com `platform`, um
    lead DELA: prever o texto da Upwork com um lead da Workana mostraria a
    frase de serviço em português dentro do template em inglês, que é
    exatamente o defeito que a tela existe para deixar ver.
    """
    stmt = select(Lead).where(Lead.url != "")
    if platform:
        alvo = platform_by_name(session, platform)
        stmt = stmt.where(Lead.platform_id == alvo.id)
    lead = (
        session.get(Lead, lead_id)
        if lead_id is not None
        else session.exec(
            stmt.order_by(Lead.first_seen_at.desc())  # type: ignore[union-attr]
        ).first()
    )
    if lead is None:
        return TemplatePreviewOut(
            rendered=templates_service.ensure_template(session, platform).body
        )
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


def _attachment_out(p: PortfolioItem) -> AttachmentOut:
    return AttachmentOut(
        id=p.id,  # type: ignore[arg-type]
        filename=p.label,
        tags=p.tags,
        suffix=anexos.suffix_of(p.label),
    )


@router.get("/attachments", response_model=list[AttachmentOut])
def list_attachments(session: Session = Depends(get_session)):
    """Os arquivos de anexo já sincronizados da Workana (por nome)."""
    stmt = select(PortfolioItem).where(PortfolioItem.kind == "attachment")
    return [
        _attachment_out(p)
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
    return _attachment_out(p)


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
    # anexos são da conta, iguais em todos. Mas um formulário DA WORKANA: sem o
    # filtro, o lead mais recente podia ser do Contra ou da Upwork, e o adapter
    # da Workana abria uma URL de outro site (achado em 24/09/2026).
    workana = platform_by_name(session, "workana")
    lead = session.exec(
        select(Lead)
        .where(Lead.url != "", Lead.platform_id == workana.id)
        .order_by(Lead.first_seen_at.desc())  # type: ignore[union-attr]
    ).first()
    if lead is None:
        raise HTTPException(
            status_code=400,
            detail=(
                "Busque projetos na Workana primeiro — preciso de um formulário "
                "dela para ler os anexos."
            ),
        )

    try:
        nomes = await leads_service.get_adapter("workana").list_attachments(lead.url)
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        raise
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"falha ao ler anexos: {exc}") from exc

    # RECONCILIA em vez de recriar: as TAGS que você escreveu à mão são o dado
    # mais caro aqui (a IA depende delas) e um delete-all as apagaria a cada
    # sincronização. Casa pelo nome, que é a identidade real do anexo.
    existentes = {
        p.label: p
        for p in session.exec(
            select(PortfolioItem).where(
                PortfolioItem.kind == "attachment",
                PortfolioItem.platform_id == workana.id,
            )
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
            payment_mode=req.payment_mode,
            project_duration=req.project_duration,
            boost_connects=req.boost_connects,
            rate_increase_every=req.rate_increase_every,
            rate_increase_percent=req.rate_increase_percent,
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


@router.patch("/queue/{proposal_id}", response_model=QueueItemOut)
async def update_queued(
    proposal_id: int,
    req: UpdateQueuedRequest,
    session: Session = Depends(get_session),
):
    """Edita uma proposta que ainda não saiu — texto, valor, portfólios, anexos.

    É o que o botão "Editar" do cartão da Fila usa: ele reabre o MESMO diálogo
    de enfileirar, já preenchido, e salva por aqui. Um segundo editor divergiria
    do primeiro na primeira vez que alguém mexesse em um dos dois, e os campos
    que só existem no diálogo ficariam inalcançáveis.
    """
    try:
        p = queue_service.update_draft(
            session,
            proposal_id,
            bid_amount=req.bid_amount,
            message=req.message,
            portfolio_refs=req.portfolio_refs,
            attachment_names=req.attachment_names,
            payment_mode=req.payment_mode,
            project_duration=req.project_duration,
            boost_connects=req.boost_connects,
            rate_increase_every=req.rate_increase_every,
            rate_increase_percent=req.rate_increase_percent,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    if p is None:
        raise HTTPException(
            status_code=404, detail="proposta não encontrada ou já enviada"
        )
    await bus.emit("queue_changed")
    return _queue_out(session, p)


@router.post("/queue/{proposal_id}/preview")
async def preview_queued(proposal_id: int, session: Session = Depends(get_session)):
    """Preenche a proposta no navegador e ENTREGA a janela, sem enviar.

    Existe por causa da economia da Upwork: 9 connects por proposta de um saldo
    de 32 são TRÊS tentativas. Um campo obrigatório que o preenchimento erre não
    devolve "faltou o campo X" — devolve "o formulário continuou na tela", e o
    saldo já foi. Esta rota valida cada seletor contra o site real por zero
    connects.

    **Não muda o estado da proposta.** Ela continua na fila exatamente como
    estava: você confere, clica em enviar você mesmo, e marca "Já enviei". Se
    fechar sem enviar, nada aconteceu. Marcar como enviada aqui seria afirmar um
    fato que depende de um clique que ainda não houve.

    Não é só da Upwork — qualquer adapter que implemente `prepare_in_browser`
    ganha o botão. Mas é lá que ela paga.
    """
    proposal = session.get(Proposal, proposal_id)
    if proposal is None:
        raise HTTPException(status_code=404, detail="proposta não encontrada")

    lead = session.get(Lead, proposal.lead_id)
    if lead is None:
        raise HTTPException(status_code=404, detail="o lead sumiu do banco")

    plataforma = session.get(Platform, lead.platform_id)
    nome = plataforma.name if plataforma else "workana"
    adapter = queue_service.get_adapter(nome)
    if not hasattr(adapter, "prepare_in_browser"):
        raise HTTPException(
            status_code=400,
            detail=f"a {nome} não tem conferência no navegador",
        )

    draft = ProposalDraft(
        lead_url=lead.url,
        message=proposal.message,
        bid_amount=proposal.bid_amount,
        client_name=(lead.author or "").split()[0] if lead.author else "",
        portfolio_refs=list(proposal.portfolio_refs),
        attachment_names=list(proposal.attachment_names),
        payment_mode=proposal.payment_mode or "project",
        duration=proposal.project_duration or "",
        boost_connects=proposal.boost_connects or 0,
        rate_increase_every=proposal.rate_increase_every or "",
        rate_increase_percent=proposal.rate_increase_percent or "",
    )
    try:
        resultado = await adapter.prepare_in_browser(draft)
    except (NotLoggedIn, ChallengeDetected, BrowserBlocked, ManualHold):
        raise
    except Exception as exc:
        log.exception("conferência da proposta %s falhou", proposal_id)
        raise HTTPException(status_code=502, detail=str(exc)) from exc

    # O que o adapter APRENDEU com o site nesta passagem. Mesmo escritor do
    # envio: duas cópias divergiriam, e a que divergiria em silêncio seria a do
    # envio, que ninguém fica olhando.
    queue_service.gravar_opcoes_aprendidas(session, resultado.discovered_options)

    await bus.log(resultado.message)
    await bus.status_changed()
    return {
        "ok": True,
        "message": resultado.message,
        "learned_options": resultado.discovered_options,
    }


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
_SECRET_SETTINGS = {"ai_api_key", "metrics_api_key", "telegram_bot_token"}
#: Sentinela que a UI reenvia intacto quando você NÃO quer trocar a chave.
SECRET_KEPT = "__KEEP__"


def _redact_settings(values: dict) -> dict:
    out = dict(values)
    for k in _SECRET_SETTINGS:
        # Devolve só se há algo salvo (marcador), nunca o valor real.
        out[k] = SECRET_KEPT if out.get(k) else ""
    return out


@router.post("/telegram/test")
async def telegram_test(session: Session = Depends(get_session)):
    """Conecta o bot (descobre o seu chat) e manda uma mensagem de teste.

    Para o bot antes: o `getUpdates` da descoberta brigaria com o long polling
    dele. E religa depois — com o chat recém-descoberto, é a hora em que ele
    passa a poder ligar pela primeira vez.
    """
    await telegram_bot.stop_and_wait()
    try:
        chat_id = await telegram.connect_and_test(session)
    except telegram.TelegramError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    finally:
        telegram_bot.reconcile(session)
    return {"ok": True, "chat_id": chat_id}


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

    # Os interruptores não existem no global — ver `config.PLATFORM_EXCLUSIVE`.
    # Recusar em vez de gravar é a mesma decisão de `set_platform_setting`: uma
    # escrita que não faz nada é indistinguível, para quem a fez, de uma que
    # faz. Foi assim que ligar o preparo automático "da Workana" o ligou na
    # Upwork — a tela gravava no lugar errado e nada reclamava.
    no_global = set(patch.values) & config.PLATFORM_EXCLUSIVE
    if no_global:
        raise HTTPException(
            status_code=400,
            detail=(
                f"{sorted(no_global)}: são por plataforma. Grave dentro de "
                "platform_settings[<plataforma>], não no global."
            ),
        )

    # O MIOLO de `platform_settings` não é alcançado pela checagem acima: ela vê
    # a chave de topo e para. Sem isto, um override numa chave que ninguém lê
    # seria gravado em silêncio — e um ajuste que não faz nada é indistinguível,
    # para quem configurou, de um que faz.
    if "platform_settings" in patch.values:
        bruto = patch.values["platform_settings"] or {}
        if not isinstance(bruto, dict):
            raise HTTPException(
                status_code=400, detail="platform_settings precisa ser um objeto"
            )
        for plataforma, valores in bruto.items():
            if not isinstance(valores, dict):
                raise HTTPException(
                    status_code=400,
                    detail=f"platform_settings[{plataforma}] precisa ser um objeto",
                )
            nao_sobrescreviveis = set(valores) - config.PLATFORM_OVERRIDABLE
            if nao_sobrescreviveis:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        f"{plataforma}: chaves não sobrescrevíveis por plataforma: "
                        f"{sorted(nao_sobrescreviveis)}"
                    ),
                )

    for key, value in patch.values.items():
        # Segredo com a sentinela = "mantenha o que já está salvo": não sobrescreve.
        if key in _SECRET_SETTINGS and value == SECRET_KEPT:
            continue
        set_setting(session, key, value)
    session.commit()

    # Mesmo princípio do poller logo abaixo: `start()` e `ensure_started()` não
    # fazem nada com o Chrome já aberto, então sem isto o interruptor só valeria
    # quando o navegador fosse reaberto.
    if "browser_offscreen" in patch.values:
        await browser.set_offscreen(bool(patch.values["browser_offscreen"]))

    # Ligar `polling_enabled` nos Ajustes tem que ligar o poller AGORA, não no
    # próximo restart. "Mudei o ajuste e nada aconteceu" é o modo de falha que
    # `_migrate_queue_pacing` documenta ter custado caro.
    poller.supervisor.reconcile(session)
    # Idem para o bot do Telegram: desligar o aviso nos Ajustes para de
    # escutar o celular na hora.
    telegram_bot.reconcile(session)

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
        blocks={k: motivo for k, (motivo, _) in browser.active_blocks().items()},
        manual_hold=browser.manual_hold,
    )


@router.post("/browser/start", response_model=BrowserStatus)
async def start_browser(offscreen: bool = False):
    await browser.start(offscreen=offscreen)
    await bus.status_changed()
    return _browser_status()


@router.post("/browser/offscreen", response_model=BrowserStatus)
async def toggle_offscreen(offscreen: bool, session: Session = Depends(get_session)):
    """Esconde a janela do Chrome, ou traz de volta. Vale na hora e fica salvo.

    Substitui o antigo interruptor de headless, que era um interruptor de
    DETECÇÃO disfarçado de conveniência: medimos que, em headless, o Chrome
    anunciava `Sec-CH-UA: "HeadlessChrome"` em toda requisição. Agora o
    navegador é sempre o Chrome real; isto só decide se a janela aparece. O
    login sobrevive à troca — o perfil é persistente.

    Grava o ajuste junto: é o mesmo interruptor dos Ajustes, e os dois não podem
    discordar sobre o que vale na próxima abertura.
    """
    set_setting(session, "browser_offscreen", offscreen)
    session.commit()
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
async def unblock_browser(
    platform: str = "*", session: Session = Depends(get_session)
):
    """Fecha o disjuntor depois de um desafio.

    Só VOCÊ chama isto, e só depois de abrir a plataforma e resolver o que ela
    pediu. O app nunca se libera sozinho: tentar de novo contra um bloqueio
    ativo é exatamente como um captcha vira uma conta suspensa.

    Sem argumento libera TUDO, que é o que o botão da barra sempre significou.
    Com uma plataforma, libera só a dela — assim resolver o captcha da Upwork
    não declara, de brinde, que o problema da Workana também acabou.
    """
    browser.unblock(platform)
    # Um poller que parou por causa do bloqueio volta a rodar. Ele já pula
    # sozinho enquanto o disjuntor está aberto, mas pode ter sido derrubado
    # entre um ciclo e outro.
    poller.supervisor.reconcile(session)
    onde = "" if platform == "*" else f" ({platform})"
    await bus.log(f"Bloqueio liberado por você{onde}. A automação pode voltar.")
    await bus.status_changed()
    return _browser_status()


@router.get("/platforms/{platform}/health", response_model=SourceHealthOut)
async def source_health(platform: str):
    """A fonte de leads desta plataforma consegue funcionar agora?

    Existe para o Lucas poder testar sem disparar uma busca inteira — e, quando
    a Upwork tiver duas fontes, para dizer POR QUAL delas a busca está indo. Um
    "não achou nada" com a via errada ativa é indepurável sem isto.
    """
    try:
        fonte = leads_service.get_source(platform)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc

    saude = await fonte.healthcheck()
    return SourceHealthOut(
        platform=platform,
        source=getattr(fonte, "source_name", platform),
        ok=saude.ok,
        detail=saude.detail,
        mode=saude.mode,
        uses_browser=bool(getattr(fonte, "uses_browser", True)),
        min_poll_seconds=int(getattr(fonte, "min_poll_seconds", 0)),
    )


@router.get("/browser/logged_in")
async def check_login(platform: str = "workana", session: Session = Depends(get_session)):
    """Confere se a sessão ainda vale, sem fazer uma busca inteira."""
    if not browser.is_running:
        await browser.start(offscreen=bool(get_setting(session, "browser_offscreen")))

    # O adapter que sabe checar a própria sessão tem a palavra. O Contra é o
    # caso: o HTML que ele SERVE é a página de log-in mesmo com sessão ativa, e
    # só o JavaScript troca pela conta — a checagem genérica abaixo, que olha o
    # marcador de deslogado logo após o `goto`, diria "deslogado" sempre.
    adapter = leads_service.ADAPTERS.get(platform)
    checar = getattr(adapter, "is_logged_in", None)
    if callable(checar):
        return {"platform": platform, "logged_in": await checar()}

    sel = selectors.load(platform)
    ok = await browser.is_logged_in(
        sel.get("search_urls")["default"], sel.get("meta", "logged_out_marker")
    )
    return {"platform": platform, "logged_in": ok}


@router.get("/status", response_model=StatusOut)
def read_status(session: Session = Depends(get_session)):
    fila = queue_service.queued(session)

    return StatusOut(
        browser=_browser_status(),
        queue_draining=queue_service.drainer.running,
        queue_size=len(fila),
        sent_today=queue_service.sent_today(session),
        max_per_day=int(get_setting(session, "queue_max_per_day")),
        # "Alguma plataforma com busca automática ligada". Era `get_setting` do
        # global, que deixou de existir para esta chave — lê-lo aqui diria
        # sempre "desligado", que é a informação errada de um jeito silencioso.
        polling_enabled=any(
            bool(get_platform_setting(session, p.name, "polling_enabled"))
            for p in session.exec(select(Platform).where(Platform.active)).all()
        ),
        polling_running=poller.supervisor.running(),
        ai_enabled=bool(get_setting(session, "ai_enabled")),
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
    return {"rescored": leads_service.rescore_all(session)}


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
