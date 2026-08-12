"""O desfecho das propostas enviadas.

Este app termina em **proposta enviada e resolvida**: respondeu, ganhou ou
perdeu. O que vem DEPOIS de fechar — produção, entrega, parcelas, financeiro —
é da **MoveSet Metrics**, um app separado que recebe o contrato pela API de
ingestão (ver `services/outbox.py`).

Não há mais um kanban aqui. O que sobrou é uma lista de propostas no ar, que
vive dentro da tela da Fila: enquanto o desfecho não é registrado, a proposta
continua sendo assunto da máquina de propostas. Uma tela inteira só para isso
era mais navegação do que informação.

Cada transição grava a SUA data — nada é sobrescrito. É o que mantém o funil de
[[analytics]] mensurável.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlmodel import Session, select

from freela.db.models import Lead, Proposal, ProposalStatus
from freela.services import outbox
from freela.services.naming import client_display_name


@dataclass
class SentProposal:
    id: int
    lead_title: str
    lead_url: str
    author: str
    bid_amount: float
    sent_at: datetime | None
    replied_at: datetime | None


def _proposal_view(session: Session, p: Proposal) -> SentProposal:
    lead = session.get(Lead, p.lead_id)
    return SentProposal(
        id=p.id,  # type: ignore[arg-type]
        lead_title=lead.title if lead else "(lead removido)",
        lead_url=lead.url if lead else "",
        author=client_display_name(lead.author) if lead else "",
        bid_amount=p.bid_amount,
        sent_at=p.sent_at,
        replied_at=p.replied_at,
    )


def sent_awaiting_outcome(session: Session) -> list[SentProposal]:
    """As propostas que estão no ar: enviadas e ainda sem desfecho.

    Quem já respondeu vem primeiro — é onde há conversa acontecendo e onde um
    "ganhei" está mais perto.
    """
    enviadas = session.exec(
        select(Proposal).where(
            Proposal.status == ProposalStatus.SENT,
            Proposal.outcome.is_(None),  # type: ignore[union-attr]
        )
    ).all()
    views = [_proposal_view(session, p) for p in enviadas]
    # Duas ordenações estáveis em vez de uma chave composta, porque a chave
    # composta precisava de `-datetime.timestamp()` para inverter a data — e
    # `datetime.min.timestamp()` levanta `OSError: [Errno 22]` no Windows. O
    # fallback que existia para o caso "proposta enviada sem data" era, ele
    # próprio, o que derrubava a rota `/sent` nesse caso. E como a UI esconde a
    # seção inteira quando `/sent` falha, o sintoma seria "as propostas no ar
    # sumiram", sem erro nenhum na tela.
    views.sort(key=lambda x: x.replied_at or x.sent_at or datetime.min, reverse=True)
    views.sort(key=lambda x: x.replied_at is None)
    return views


# ----------------------------------------------------------------------
# Transições
# ----------------------------------------------------------------------


def mark_replied(session: Session, proposal_id: int) -> Proposal | None:
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None
    p.replied_at = p.replied_at or datetime.now()
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def mark_lost(session: Session, proposal_id: int) -> Proposal | None:
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None
    p.outcome = "lost"
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def mark_won(
    session: Session,
    proposal_id: int,
    budget: float | None = None,
    deadline: datetime | None = None,
) -> Proposal | None:
    """A proposta virou contrato.

    Duas coisas acontecem, **na mesma transação**:

    1. A proposta é marcada como ganha, guardando o valor fechado. O Lucas
       renegocia antes de assinar, então esse valor costuma diferir do proposto
       — e é o fechado que vale.
    2. O contrato é enfileirado para a MoveSet Metrics.

    Estarem na mesma transação é o que garante que jamais exista um contrato
    fechado sem o evento correspondente (ou o inverso). A Metrics não precisa
    estar rodando: o evento espera na fila.
    """
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None

    agora = datetime.now()
    p.outcome = "won"
    p.replied_at = p.replied_at or agora
    p.won_amount = budget if budget is not None else p.bid_amount
    p.won_at = agora
    session.add(p)
    session.flush()

    payload = outbox.build_deal_payload(session, p)
    if deadline is not None:
        payload["dates"]["deadline"] = deadline.isoformat()
    outbox.enqueue(
        session,
        payload,
        # Deriva do FATO e do instante em que ele ocorreu — fixo a partir daqui.
        # Uma chave recalculada a cada tentativa não protegeria de nada.
        idempotency_key=f"freela_copilot:proposal:{proposal_id}:won:{agora.isoformat()}",
    )

    session.commit()
    session.refresh(p)
    return p


def update_proposal(
    session: Session, proposal_id: int, bid_amount: float | None = None
) -> Proposal | None:
    """Corrige o valor de uma proposta já enviada (só registro; não reenvia)."""
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None
    if bid_amount is not None:
        p.bid_amount = bid_amount
    session.add(p)
    session.commit()
    session.refresh(p)
    return p
