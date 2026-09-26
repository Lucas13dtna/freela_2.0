"""Serviço de leads: busca, deduplica e persiste.

O v1 não persistia leads — a lista vivia só na memória da UI e sumia ao trocar
de aba. Sem persistência não há como saber o que é NOVO, e sem isso não há
polling nem notificação. É a peça que destrava a alavanca nº1 (chegar cedo).
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta

from sqlalchemy import func
from sqlmodel import Session, select

from freela.api.events import bus
from freela.db.models import Lead, LeadStatus, Platform, Proposal
from freela.db.session import platform_by_name
from freela.platforms.base import LeadRaw, SearchFilters
from freela.platforms.contra import ContraAdapter
from freela.platforms.upwork import UpworkAdapter
from freela.platforms.workana import WorkanaAdapter
from freela.services.scoring import ScoreInput, score_lead
from freela.services.strategy import build_score_config

log = logging.getLogger("freela.leads")

ADAPTERS = {
    "workana": WorkanaAdapter(),
    "upwork": UpworkAdapter(),
    "contra": ContraAdapter(),
}


def get_adapter(platform: str):
    adapter = ADAPTERS.get(platform)
    if adapter is None:
        raise LookupError(f"plataforma sem adapter: {platform!r}")
    return adapter


def get_source(platform: str):
    """A fonte de leads ATIVA desta plataforma.

    Relida a cada chamada, e não guardada, porque `ADAPTERS` é um singleton de
    módulo: guardar a escolha faria uma troca de fonte nos Ajustes só valer no
    próximo restart do backend. "Mudei o ajuste e nada aconteceu" é o modo de
    falha que este app já pagou caro (ver `_migrate_queue_pacing`).

    Uma plataforma com um caminho só de descoberta é a própria fonte; uma com
    mais de um implementa `source()` e escolhe lá dentro.
    """
    adapter = get_adapter(platform)
    escolher = getattr(adapter, "source", None)
    return escolher() if callable(escolher) else adapter


async def ensure_full_description(session: Session, lead: Lead, force: bool = False) -> bool:
    """Captura a descrição COMPLETA da página do projeto (o card traz só um
    trecho). É o que o v1 fazia em `get_description_workana`: abre o link e lê
    o bloco expandido.

    Sob demanda — chamada antes de analisar/redigir com a IA — para não abrir
    60 páginas a cada busca. Idempotente: se já foi capturada, não repete
    (a menos de `force`). Retorna se enriqueceu agora.
    """
    if lead.detail_fetched and not force:
        return False
    if not lead.url:
        return False

    platform = session.get(Platform, lead.platform_id)
    adapter = get_adapter(platform.name if platform else "workana")

    # Sem `ensure_started` aqui: `browser.session()`, dentro do adapter, já sobe
    # o navegador se preciso — e é o único caminho que respeita o lock global e
    # o disjuntor de bloqueio.
    detail = await adapter.fetch_detail(lead.url)
    texto = (detail.description or "").strip()
    # Veio vazio (ex.: sessão expirou e a página não renderizou o briefing):
    # NÃO marca como capturado, para permitir nova tentativa após o login.
    if not texto:
        return False
    # Fica com o texto mais rico entre o da listagem e o da página.
    if len(texto) >= len(lead.description or ""):
        lead.description = texto
    lead.detail_fetched = True
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return True


def _apply_raw(lead: Lead, raw: LeadRaw) -> Lead:
    """Copia os campos voláteis do scrape para o registro persistido.

    Título, orçamento e descrição não mudam, mas nº de propostas concorrentes
    muda o tempo todo — e é componente do score.
    """
    lead.title = raw.title
    # Não sobrescreve a descrição COMPLETA (capturada da página do projeto) com
    # o trecho truncado da listagem num re-scrape.
    if not lead.detail_fetched:
        lead.description = raw.description
    lead.url = raw.url
    lead.author = raw.author
    lead.budget_raw = raw.budget_raw
    lead.budget_min = raw.budget_min
    lead.budget_max = raw.budget_max
    lead.budget_hourly = raw.budget_hourly
    # Vazio = "não sei", e aí a moeda da plataforma vale. Sobrescrever com ""
    # apagaria uma moeda correta lida antes.
    if raw.currency:
        lead.currency = raw.currency
    lead.bids_count = raw.bids_count
    lead.posted_at = raw.posted_at
    lead.skills = raw.skills
    # Marca a presença nesta varredura: é o que o descarte por idade lê.
    lead.last_seen_at = datetime.now()
    lead.client_rating = raw.client_rating
    lead.client_projects_posted = raw.client_projects_posted
    lead.client_projects_paid = raw.client_projects_paid
    lead.client_paid_percent = raw.client_paid_percent
    lead.client_country = raw.client_country
    return lead


def rescore(lead: Lead, cfg) -> Lead:
    """Recalcula o score. Roda a cada busca porque a concorrência e o frescor
    mudam o tempo todo — um lead ótimo às 9h pode estar saturado às 15h."""
    score, breakdown = score_lead(
        ScoreInput(
            title=lead.title,
            description=lead.description,
            skills=lead.skills,
            budget_min=lead.budget_min,
            budget_max=lead.budget_max,
            bids_count=lead.bids_count,
            posted_at=lead.posted_at,
            client_rating=lead.client_rating,
            client_paid_percent=lead.client_paid_percent,
            client_projects_posted=lead.client_projects_posted,
        ),
        cfg,
    )
    lead.score = score
    lead.score_breakdown = breakdown
    return lead


async def search_and_store(
    session: Session,
    platform: str,
    filters: SearchFilters,
    origem: str = "manual",
    lead_ttl: timedelta | None = None,
) -> tuple[list[Lead], int]:
    """Busca na plataforma e sincroniza com o banco.

    Devolve (todos_os_leads_visíveis, quantos_eram_novos).

    `origem="poll"` muda a higiene: em vez de apagar tudo que não veio nesta
    varredura, descarta só o que não é visto há `lead_ttl`. Ver
    `_discard_untouched`.
    """
    adapter = get_adapter(platform)
    platform_row = platform_by_name(session, platform)

    await bus.search_progress(platform, "buscando")
    raws = await adapter.search(filters)
    await bus.search_progress(platform, "encontrados", count=len(raws))

    # QUEM JÁ CONHECÍAMOS, antes de qualquer descarte.
    #
    # É o que define "novo" de um jeito imune ao `_discard_untouched` logo
    # abaixo: na busca manual ele APAGA todo lead intocado, e o laço os recria —
    # então "foi criado nesta varredura" marcaria a lista inteira como nova.
    # "O external_id não existia antes" é a pergunta certa, e ela vale igual no
    # poll (onde nada é apagado) e na busca manual.
    conhecidos = {
        item.external_id
        for item in session.exec(
            select(Lead).where(Lead.platform_id == platform_row.id)
        ).all()
    }

    # Cada busca REFLETE o que está aberto agora. Leads "novos" que você não
    # tocou (não viraram proposta) são descartados antes de raspar de novo —
    # assim projetos que fecharam desde a última busca não ficam como fantasmas.
    # Sobrevivem: os que viraram proposta (pipeline) e os dispensados (status
    # diferente de "novo", que a deduplicação abaixo pula).
    _discard_untouched(
        session, platform_row.id, older_than=lead_ttl if origem == "poll" else None
    )

    # A configuração é montada uma vez por busca: ela depende do histórico e do
    # ritmo em relação à meta do mês, que não mudam entre um card e outro.
    # DESTA plataforma: os fatores de concorrência mudam por onde a proposta
    # custa. Uma busca é sempre de uma plataforma só, então aqui o nome é certo.
    cfg = build_score_config(session, platform)

    leads: list[Lead] = []
    new_count = 0

    # LIMPA o destaque da varredura anterior, ANTES de marcar os desta.
    #
    # É o que faz "novo" significar "desde a última vez que você olhou" em vez
    # de "novo algum dia": os destaques de agora se dispersam pela ordem de
    # pontuação normal, e só o que acabou de chegar sobe.
    for antigo in session.exec(
        select(Lead).where(
            Lead.platform_id == platform_row.id,
            Lead.is_new_batch == True,  # noqa: E712
        )
    ).all():
        antigo.is_new_batch = False
        session.add(antigo)

    for raw in raws:
        # Deduplica pelo external_id (o slug da URL), não pelo título. O v1 usava
        # o título e por isso confundia homônimos e reapresentava renomeados.
        existing = session.exec(
            select(Lead).where(
                Lead.platform_id == platform_row.id,
                Lead.external_id == raw.external_id,
            )
        ).first()

        if existing is None:
            lead = _apply_raw(
                Lead(
                    platform_id=platform_row.id,
                    external_id=raw.external_id,
                    currency=platform_row.currency,
                ),
                raw,
            )
            lead.is_new_batch = raw.external_id not in conhecidos
            # Já candidatado na plataforma? Então nasce marcado como aplicado.
            if raw.already_applied:
                lead.status = LeadStatus.APPLIED
            rescore(lead, cfg)
            session.add(lead)
            new_count += 1
        else:
            # Nunca ressuscita um lead dispensado — o v1 fazia isso, e projetos
            # que você recusou voltavam a aparecer.
            if existing.status != LeadStatus.DISMISSED:
                _apply_raw(existing, raw)
                # REDE DE SEGURANÇA: se a Workana mostra que já nos candidatamos
                # (botão "Ir para as mensagens"), marca como aplicado — mesmo que
                # o nosso registro tenha perdido isso (envio interrompido,
                # candidatura feita à mão). É o que impede projetos já em
                # andamento de reaparecerem na busca.
                if raw.already_applied:
                    existing.status = LeadStatus.APPLIED
                rescore(existing, cfg)
                session.add(existing)
            lead = existing

        leads.append(lead)

    session.commit()
    for lead in leads:
        session.refresh(lead)

    log.info("%s: %d leads (%d novos)", platform, len(leads), new_count)
    await bus.search_progress(platform, "concluido", total=len(leads), new=new_count)
    return leads, new_count


def _discard_untouched(
    session: Session, platform_id: int, older_than: timedelta | None = None
) -> None:
    """Apaga os leads 'novos' que não viraram proposta.

    É o que impede o acúmulo de projetos fechados. Um lead só merece persistir
    depois que você age sobre ele (enfileira/envia) ou o dispensa — antes disso,
    é só um resultado de busca, descartável.

    `older_than=None` (o default) mantém o descarte AGRESSIVO, e é o certo para
    a busca manual: ela varre a listagem inteira, então o que não veio de fato
    fechou.

    O poller precisa do contrário. Ele varre UMA página; com o descarte
    agressivo, cada ciclo apagaria tudo o que só aparece nas páginas 2 e 3 e a
    lista encolheria sozinha a cada dez minutos — e, pior, cada lead
    reapareceria com `id` e `first_seen_at` novos, o que faria toda notificação
    de lead quente repetir e quebraria qualquer diálogo aberto na tela.
    """
    stmt = select(Lead).where(
        Lead.platform_id == platform_id,
        Lead.status == LeadStatus.NEW,
    )
    if older_than is not None:
        limite = datetime.now() - older_than
        # `last_seen_at` nulo só existe em lead anterior à migração; o backfill
        # cuida disso, e aqui a coalescência evita descartar por engano.
        stmt = stmt.where(
            func.coalesce(Lead.last_seen_at, Lead.first_seen_at) < limite  # type: ignore[arg-type]
        )
    candidatos = session.exec(stmt).all()
    for lead in candidatos:
        # Preserva qualquer lead que já tenha proposta (na fila, enviada, falha
        # ou cancelada) — apagá-lo deixaria a referência órfã e quebraria a tela
        # da fila. Só os verdadeiramente intocados são descartados.
        tem_proposta = session.exec(
            select(Proposal).where(Proposal.lead_id == lead.id)
        ).first()
        if tem_proposta is None:
            session.delete(lead)
    session.commit()


def rescore_all(session: Session) -> int:
    """Repontua todos os leads visíveis. Devolve quantos.

    UM config POR PLATAFORMA, e não um só para todos: os fatores de
    concorrência variam por plataforma desde 09/09/2026, e repontuar tudo com o
    config da Workana devolveria os leads da Upwork ao ranking antigo — em
    silêncio. Montado sob demanda e reaproveitado, porque `build_score_config`
    relê os léxicos inteiros e refazer isso por lead seria caro à toa.

    Vive aqui, e não na rota, porque roda em DOIS lugares: no botão "Repontuar"
    e na abertura do app. Duas cópias divergiriam na primeira vez que alguém
    mexesse em uma delas — e a que divergisse silenciosamente seria a da
    abertura, que ninguém olha.
    """
    from freela.db.models import Platform

    cfgs: dict[str, object] = {}
    afetados = visible_leads(session)
    for lead in afetados:
        plataforma = session.get(Platform, lead.platform_id)
        nome = plataforma.name if plataforma else ""
        if nome not in cfgs:
            cfgs[nome] = build_score_config(session, nome or None)
        rescore(lead, cfgs[nome])  # type: ignore[arg-type]
        session.add(lead)
    session.commit()
    return len(afetados)


def visible_leads(session: Session, min_score: int = 0) -> list[Lead]:
    """Os leads que a tela principal mostra: nem dispensados, nem já aplicados."""
    stmt = (
        select(Lead)
        .where(Lead.status == LeadStatus.NEW, Lead.score >= min_score)
        # Os da varredura mais recente PRIMEIRO, e o resto por pontuação.
        #
        # Sem isto, um lead novo com score 60 nasceria no meio da lista e você
        # só o veria rolando — o destaque diria "olhe para mim" num lugar onde
        # ninguém olha.
        .order_by(
            Lead.is_new_batch.desc(),  # type: ignore[union-attr]
            Lead.score.desc(),  # type: ignore[union-attr]
            Lead.first_seen_at.desc(),  # type: ignore[union-attr]
        )
    )
    return list(session.exec(stmt).all())


def dismiss(session: Session, lead_id: int) -> Lead | None:
    lead = session.get(Lead, lead_id)
    if lead is None:
        return None
    lead.status = LeadStatus.DISMISSED
    lead.dismissed_at = datetime.now()
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return lead
