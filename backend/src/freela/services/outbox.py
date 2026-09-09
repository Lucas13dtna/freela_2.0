"""Entrega de eventos para a MoveSet Metrics.

Este é o único ponto do Freela Copilot que conhece a existência da Metrics, e a
conversa é de mão única: empurramos contratos fechados, nunca lemos nada de
volta. Se a Metrics não existir, não estiver rodando, ou a chave estiver errada,
**nada aqui quebra o app** — os eventos ficam na fila e o Lucas segue enviando
propostas.

O contrato está em `MOVESET_METRICS/docs/INTEGRATION.md`.
"""

from __future__ import annotations

import logging
from datetime import datetime

import httpx
from sqlmodel import Session, select

from freela.db.models import DealSource, Lead, OutboxEvent, Proposal
from freela.db.session import get_setting
from freela.services.naming import client_display_name
from freela.services.strategy import platform_of

log = logging.getLogger("freela.outbox")

#: Erros que retry NÃO conserta: o payload está errado ou a chave não vale.
#: Reenviar para sempre travaria todos os eventos posteriores na fila — a fila é
#: ordenada, e um evento defeituoso no topo bloqueia o resto.
_DEFINITIVOS = {400, 401, 403, 404, 422}


def build_deal_payload(session: Session, proposal: Proposal) -> dict:
    """Monta o payload de contrato fechado a partir da proposta ganha.

    A plataforma sai do LEAD, não de uma constante. Era `"workana"` literal em
    três lugares, o que estava certo enquanto havia uma plataforma só e viraria
    mentira silenciosa com duas: um contrato fechado na Upwork chegaria à
    MoveSet Metrics carimbado como Workana, e a comissão sairia errada.

    Para todo contrato da Workana o payload sai **byte a byte igual** ao de
    antes — é o que garante que nenhum dos contratos já entregues reingira.
    """
    lead = session.get(Lead, proposal.lead_id)
    quando = proposal.won_at or datetime.now()

    plataforma = ""
    if lead is not None:
        plataforma = platform_of(session, lead)
    # O default é Workana porque todo lead que já existe é dela — e porque a FK
    # pode não resolver (lead apagado). Chutar a plataforma nova aqui carimbaria
    # errado justamente o histórico.
    plataforma = plataforma or DealSource.WORKANA.value

    payload: dict = {
        "source_app": "freela_copilot",
        "external_id": f"proposal:{proposal.id}",
        "title": lead.title if lead else "Contrato",
        "amount": proposal.won_amount or proposal.bid_amount,
        "source": plataforma,
        # A moeda do valor. Sem ela, a Metrics somaria dólar com real.
        "currency": proposal.currency or "BRL",
        "status": "hired",
        "dates": {"hired_at": quando.isoformat()},
        # Bagagem que a Metrics guarda sem precisar de coluna própria. É o que
        # permite responder depois "leads saturados fecham menos?" sem que este
        # app tenha de manter analytics nenhuma.
        "meta": {
            "bid_amount": proposal.bid_amount,
            "score_at_send": proposal.score_at_send,
            "bids_at_send": proposal.bids_at_send,
            "sent_mode": proposal.sent_mode.value,
            "sent_at": proposal.sent_at.isoformat() if proposal.sent_at else None,
            "replied_at": proposal.replied_at.isoformat() if proposal.replied_at else None,
            "lead_url": lead.url if lead else None,
        },
    }
    if lead and lead.author:
        payload["client"] = {
            "name": client_display_name(lead.author),
            # A chave de dedup usa o nome CRU: normalizar aqui faria um reenvio
            # depois de a Workana mudar a caixa parecer outro cliente.
            "external_client_id": f"{plataforma}:{lead.author}",
            "origin_platform": plataforma,
        }
    if lead and lead.description:
        payload["briefing"] = lead.description
    return payload


def enqueue(
    session: Session,
    payload: dict,
    idempotency_key: str,
    endpoint: str = "/ingest/deal",
) -> OutboxEvent:
    """Enfileira um evento. **Não faz commit** — de propósito.

    O commit é de quem chamou, para que o evento e o fato de negócio entrem na
    MESMA transação. É isso que impede um contrato fechado sem evento (ou o
    contrário) se algo falhar no meio.
    """
    ev = OutboxEvent(endpoint=endpoint, payload=payload, idempotency_key=idempotency_key)
    session.add(ev)
    return ev


def pending_count(session: Session) -> int:
    return len(
        session.exec(select(OutboxEvent).where(OutboxEvent.sent_at.is_(None))).all()  # type: ignore[union-attr]
    )


def _config(session: Session) -> tuple[str, str]:
    base = str(get_setting(session, "metrics_base_url") or "").rstrip("/")
    chave = str(get_setting(session, "metrics_api_key") or "")
    return base, chave


async def flush(session: Session, limit: int = 20) -> dict:
    """Tenta entregar os eventos pendentes. Devolve um resumo para a UI.

    Ordena por `id`: o contrato precisa chegar antes de qualquer evento
    posterior sobre ele.
    """
    base, chave = _config(session)
    if not base or not chave:
        return {"sent": 0, "failed": 0, "pending": pending_count(session),
                "skipped": "integração não configurada"}

    pendentes = session.exec(
        select(OutboxEvent)
        .where(OutboxEvent.sent_at.is_(None))  # type: ignore[union-attr]
        .order_by(OutboxEvent.id)  # type: ignore[arg-type]
        .limit(limit)
    ).all()
    if not pendentes:
        return {"sent": 0, "failed": 0, "pending": 0}

    enviados = falhas = 0
    async with httpx.AsyncClient(timeout=10) as http:
        for ev in pendentes:
            corpo = {**ev.payload, "idempotency_key": ev.idempotency_key}
            try:
                r = await http.post(
                    f"{base}{ev.endpoint}", json=corpo, headers={"X-Api-Key": chave}
                )
            except httpx.RequestError as exc:
                # Metrics fechada. Não é erro nosso: para a rodada e tenta
                # depois, sem gastar tentativas nos eventos seguintes.
                ev.last_error = f"sem conexão: {exc}"
                ev.attempts += 1
                session.add(ev)
                falhas += 1
                break

            if r.status_code == 200:
                ev.sent_at = datetime.now()
                enviados += 1
            elif r.status_code in _DEFINITIVOS:
                # Retry não conserta. Marca como resolvido COM o erro registrado
                # e segue — senão este evento trava a fila para sempre.
                ev.last_error = f"{r.status_code}: {r.text[:200]}"
                ev.sent_at = datetime.now()
                falhas += 1
                log.warning("evento %s descartado: %s", ev.id, ev.last_error)
            else:
                ev.last_error = f"{r.status_code}: {r.text[:200]}"
                ev.attempts += 1
                falhas += 1
                session.add(ev)
                break  # 5xx: a Metrics está mal, não adianta insistir agora
            session.add(ev)

    session.commit()
    return {"sent": enviados, "failed": falhas, "pending": pending_count(session)}
