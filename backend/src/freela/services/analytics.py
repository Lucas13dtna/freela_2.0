"""Funil de conversão e win-rate.

Isto é o que o v1 NUNCA pôde medir: ele sobrescrevia a data a cada transição,
então não dava para saber quantas propostas viraram resposta, nem quantas
respostas viraram contrato. Aqui cada momento tem sua data (`sent_at`,
`replied_at`) e o desfecho é registrado (`outcome`), então o funil é real.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlmodel import Session, select

from freela.db.models import Proposal, ProposalStatus


@dataclass(slots=True)
class Funnel:
    sent: int = 0  # propostas enviadas
    replied: int = 0  # clientes que responderam
    won: int = 0  # viraram contrato
    lost: int = 0  # não deram
    pending: int = 0  # ainda sem desfecho

    @property
    def reply_rate(self) -> float:
        return 100.0 * self.replied / self.sent if self.sent else 0.0

    @property
    def win_rate(self) -> float:
        return 100.0 * self.won / self.sent if self.sent else 0.0

    #: Win-rate entre as que JÁ tiveram desfecho (exclui as ainda pendentes) —
    #: um número mais justo enquanto muitas propostas estão no ar.
    @property
    def win_rate_decided(self) -> float:
        decididas = self.won + self.lost
        return 100.0 * self.won / decididas if decididas else 0.0


@dataclass(slots=True)
class AnalyticsData:
    funnel: Funnel = field(default_factory=Funnel)


def funnel(session: Session) -> Funnel:
    enviadas = session.exec(
        select(Proposal).where(Proposal.status == ProposalStatus.SENT)
    ).all()

    f = Funnel()
    f.sent = len(enviadas)
    for p in enviadas:
        if p.replied_at is not None:
            f.replied += 1
        if p.outcome == "won":
            f.won += 1
        elif p.outcome == "lost":
            f.lost += 1
        else:
            f.pending += 1
    return f


def analytics(session: Session) -> AnalyticsData:
    return AnalyticsData(funnel=funnel(session))
