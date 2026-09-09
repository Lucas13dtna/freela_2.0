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

E o desfecho não depende mais só de você lembrar: `sweep_auto_lost` assume a
derrota das propostas que passaram do prazo sem notícia. Ninguém volta para
marcar "Perdi" numa proposta de dois meses atrás, e enquanto elas ficavam
pendentes para sempre a taxa de vitória era otimista por omissão.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session, select

from freela.db.models import Lead, Proposal, ProposalStatus
from freela.db.session import get_setting
from freela.services import outbox
from freela.services.naming import client_display_name

WON = "won"
LOST = "lost"


@dataclass
class SentProposal:
    id: int
    lead_title: str
    lead_url: str
    author: str
    bid_amount: float
    sent_at: datetime | None
    replied_at: datetime | None
    #: A moeda CONGELADA no enfileiramento. Sem ela a UI escreveria "R$"
    #: num valor em dolar, que nao quebra nada e engana quem le.
    currency: str = "BRL"


@dataclass
class DecidedProposal:
    """Uma proposta que já teve desfecho — o histórico.

    Irmã de `SentProposal`, mas com o que só existe depois da decisão. Não é a
    mesma dataclass porque as duas listas respondem perguntas diferentes: "no
    ar" é uma caixa de entrada que você quer esvaziar, o histórico é um registro
    que só cresce.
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
    #: A moeda CONGELADA no enfileiramento. Sem ela a UI escreveria "R$"
    #: num valor em dolar, que nao quebra nada e engana quem le.
    currency: str = "BRL"


def _lead_of(session: Session, p: Proposal) -> Lead | None:
    return session.get(Lead, p.lead_id)


def _titulo(lead: Lead | None) -> str:
    return lead.title if lead else "(lead removido)"


def _proposal_view(session: Session, p: Proposal) -> SentProposal:
    lead = _lead_of(session, p)
    return SentProposal(
        id=p.id,  # type: ignore[arg-type]
        lead_title=_titulo(lead),
        lead_url=lead.url if lead else "",
        author=client_display_name(lead.author) if lead else "",
        bid_amount=p.bid_amount,
        sent_at=p.sent_at,
        replied_at=p.replied_at,
        currency=p.currency or "BRL",
    )


def _decided_view(session: Session, p: Proposal) -> DecidedProposal:
    lead = _lead_of(session, p)
    return DecidedProposal(
        id=p.id,  # type: ignore[arg-type]
        lead_title=_titulo(lead),
        lead_url=lead.url if lead else "",
        author=client_display_name(lead.author) if lead else "",
        bid_amount=p.bid_amount,
        won_amount=p.won_amount,
        sent_at=p.sent_at,
        replied_at=p.replied_at,
        outcome=p.outcome or "",
        outcome_at=p.outcome_at,
        outcome_auto=bool(p.outcome_auto),
        score_at_send=p.score_at_send,
        currency=p.currency or "BRL",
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


def mark_lost(session: Session, proposal_id: int, auto: bool = False) -> Proposal | None:
    """A proposta não deu.

    `auto=True` quando foi a varredura que assumiu, não você. A distinção fica
    no banco porque é ela que permite mostrar o selo no card e separar, no
    funil, o que você confirmou do que o app deduziu.
    """
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None
    p.outcome = LOST
    p.outcome_at = datetime.now()
    p.outcome_auto = auto
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def sweep_auto_lost(session: Session, now: datetime | None = None) -> int:
    """Assume a derrota das propostas que passaram do prazo. Devolve quantas.

    Dois prazos, porque são duas situações diferentes: silêncio total é morte
    anunciada, enquanto uma conversa em andamento merece prazo maior — e a
    contagem, nesse caso, parte da ÚLTIMA resposta, não do envio. Uma
    negociação que respondeu ontem não pode morrer por causa do dia do envio.

    Só toca em proposta com `sent_at` preenchido: sem relógio não há como
    afirmar que o prazo passou, e assumir seria inventar um fato.

    É idempotente — o filtro `outcome IS NULL` garante que uma segunda passada
    não reescreve nada.
    """
    if not get_setting(session, "auto_lost_enabled"):
        return 0

    dias_sem_resposta = int(get_setting(session, "auto_lost_after_days") or 0)
    dias_com_resposta = int(get_setting(session, "auto_lost_after_days_replied") or 0)
    if dias_sem_resposta <= 0 and dias_com_resposta <= 0:
        return 0

    agora = now or datetime.now()
    candidatas = session.exec(
        select(Proposal).where(
            Proposal.status == ProposalStatus.SENT,
            Proposal.outcome.is_(None),  # type: ignore[union-attr]
            Proposal.sent_at.is_not(None),  # type: ignore[union-attr]
        )
    ).all()

    marcadas = 0
    for p in candidatas:
        if p.replied_at is not None:
            marco, prazo = p.replied_at, dias_com_resposta
        else:
            marco, prazo = p.sent_at, dias_sem_resposta
        if prazo <= 0 or marco is None:
            continue
        if agora - marco < timedelta(days=prazo):
            continue

        p.outcome = LOST
        p.outcome_at = agora
        p.outcome_auto = True
        session.add(p)
        marcadas += 1

    if marcadas:
        session.commit()
    return marcadas


def decided(
    session: Session, outcome: str, limit: int = 50
) -> list[DecidedProposal]:
    """O histórico: propostas que já tiveram desfecho, da mais recente à mais antiga.

    Tem `limit` porque, ao contrário de "no ar", esta lista só cresce — e uma
    tela que carrega 400 propostas para mostrar as 20 primeiras é uma tela que
    fica lenta sozinha com o tempo.
    """
    proposals = session.exec(
        select(Proposal)
        .where(Proposal.outcome == outcome)
        .order_by(
            Proposal.outcome_at.desc(),  # type: ignore[union-attr]
            Proposal.id.desc(),  # type: ignore[union-attr]
        )
        .limit(limit)
    ).all()
    return [_decided_view(session, p) for p in proposals]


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

    É também o caminho da REVERSÃO: uma proposta perdida (inclusive uma que a
    varredura enterrou) vira ganha aqui, sem tratamento especial — o desfecho
    anterior é simplesmente sobrescrito, e `outcome_auto` volta a falso porque
    agora quem decidiu foi você. O contrário não existe: uma ganha não volta
    atrás, porque o contrato já saiu para a Metrics com chave de idempotência e
    o contrato de ingestão não tem evento de retratação.
    """
    p = session.get(Proposal, proposal_id)
    if p is None:
        return None

    agora = datetime.now()
    p.outcome = WON
    p.outcome_at = agora
    p.outcome_auto = False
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
