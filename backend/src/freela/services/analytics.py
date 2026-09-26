"""Funil de conversão e win-rate.

Isto é o que o v1 NUNCA pôde medir: ele sobrescrevia a data a cada transição,
então não dava para saber quantas propostas viraram resposta, nem quantas
respostas viraram contrato. Aqui cada momento tem sua data (`sent_at`,
`replied_at`, `outcome_at`) e o desfecho é registrado (`outcome`), então o funil
é real.

O que fazia o número mentir não era a conta, era o denominador: propostas
abandonadas ficavam pendentes para sempre porque ninguém volta para marcar
"Perdi", e `win_rate_decided` só divide pelas decididas. Com a varredura de
`followup.sweep_auto_lost`, elas viram derrota sozinhas — e `lost_auto` guarda
quantas foram assumidas assim.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from sqlmodel import Session, select

from freela.db.models import Lead, Platform, Proposal, ProposalStatus


@dataclass(slots=True)
class Funnel:
    sent: int = 0  # propostas enviadas
    replied: int = 0  # clientes que responderam
    won: int = 0  # viraram contrato
    lost: int = 0  # não deram
    pending: int = 0  # ainda sem desfecho
    #: Quantas das `lost` foram assumidas pela varredura em vez de confirmadas
    #: por você. Não muda conta nenhuma — existe para a UI poder dizer de onde
    #: veio o número. Uma taxa que melhora porque o app deduziu derrotas precisa
    #: admitir isso na cara, senão vira um número que se explica sozinho errado.
    lost_auto: int = 0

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
class ConnectsEconomics:
    """O que custa ganhar um contrato, em connects — e o que ele rende.

    Só faz sentido onde a proposta CUSTA. A Workana grava `connects_spent = 1`
    fixo porque lá a conexão é barata e sem teto; somá-la a isto daria um
    número sem significado, e por isso a métrica é sempre por plataforma.

    O denominador são os CONTRATOS GANHOS, e o numerador são os connects
    gastos INTEIROS — inclusive nas propostas perdidas. É o que torna o número um custo
    de aquisição de verdade: contar só a proposta vencedora diria "9 connects"
    quando o custo real de chegar lá foi noventa.
    """

    platform: str = ""
    sent: int = 0
    won: int = 0
    connects: int = 0
    #: Receita RENEGOCIADA dos contratos ganhos (`won_amount`), não o valor
    #: proposto — é o que de fato entrou.
    revenue: float = 0.0
    currency: str = "USD"

    @property
    def connects_per_win(self) -> float | None:
        """`None` enquanto não houve nenhuma vitória.

        Zero seria uma mentira agradável ("custa nada ganhar"), e é justamente
        o estado inicial: connects gastos e nenhum contrato ainda.
        """
        return self.connects / self.won if self.won else None

    @property
    def revenue_per_win(self) -> float | None:
        return self.revenue / self.won if self.won else None


@dataclass(slots=True)
class AnalyticsData:
    funnel: Funnel = field(default_factory=Funnel)


def funnel(session: Session, platform: str | None = None) -> Funnel:
    """O funil de todas as plataformas, ou de uma só.

    Por plataforma porque as taxas não se somam com sentido: a Workana envia
    muito e barato, o Contra é grátis, a Upwork custa connects — uma taxa de
    vitória misturada não diz onde vale a pena insistir.
    """
    stmt = select(Proposal).where(Proposal.status == ProposalStatus.SENT)
    if platform:
        stmt = (
            stmt.join(Lead, Lead.id == Proposal.lead_id)  # type: ignore[arg-type]
            .join(Platform, Platform.id == Lead.platform_id)  # type: ignore[arg-type]
            .where(Platform.name == platform)
        )
    enviadas = session.exec(stmt).all()

    f = Funnel()
    f.sent = len(enviadas)
    for p in enviadas:
        if p.replied_at is not None:
            f.replied += 1
        if p.outcome == "won":
            f.won += 1
        elif p.outcome == "lost":
            f.lost += 1
            if p.outcome_auto:
                f.lost_auto += 1
        else:
            f.pending += 1
    return f


def connects_economics(session: Session, platform: str) -> ConnectsEconomics:
    """A economia das propostas desta plataforma, do envio ao contrato.

    Tudo já está no banco do Freelas: `connects_spent` por proposta, o desfecho
    e o `won_amount`. Não precisa da MoveSet Metrics — e não poderia usá-la: o
    outbox só produz evento em `mark_won`, então lá só existem as propostas que
    VIRARAM contrato. Sem o denominador, não há taxa.
    """

    plat = session.exec(select(Platform).where(Platform.name == platform)).first()
    if plat is None:
        return ConnectsEconomics(platform=platform)

    enviadas = session.exec(
        select(Proposal)
        .join(Lead, Lead.id == Proposal.lead_id)  # type: ignore[arg-type]
        .where(Proposal.status == ProposalStatus.SENT, Lead.platform_id == plat.id)
    ).all()

    dados = ConnectsEconomics(
        platform=platform,
        currency=plat.currency or "USD",
        sent=len(enviadas),
    )
    for p in enviadas:
        dados.connects += p.connects_spent or 0
        if p.outcome == "won":
            dados.won += 1
            dados.revenue += p.won_amount or p.bid_amount or 0.0
    return dados


def analytics(session: Session) -> AnalyticsData:
    return AnalyticsData(funnel=funnel(session))
