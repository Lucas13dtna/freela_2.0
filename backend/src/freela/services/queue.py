"""A fila de propostas.

O desenho central do app. Você triaga vários leads rápido — olha, define o
preço, enfileira — e o app escoa a fila sozinho enquanto você faz outra coisa.

Separa a **decisão** (rápida, humana, em lote) da **execução** (lenta, mecânica,
serial). No modelo anterior, cada proposta era um ciclo `preparar → esperar o
navegador → revisar → enviar`, e VOCÊ era o gargalo: 20 leads, 20 esperas.

Três invariantes que o v1 não tinha:

1. **Falha é um estado, não um sumiço.** O v1 mostrava "Proposal Failed." e
   engolia a causa. Aqui o erro real é gravado e dá para tentar de novo.
2. **Nunca envia duas vezes.** Nem se você enfileirar o mesmo lead duas vezes,
   nem se o app reiniciar no meio do escoamento.
3. **O escoamento é pausável.** Um botão para a fila na hora.
"""

from __future__ import annotations

import asyncio
import logging
import random
from dataclasses import dataclass
from datetime import datetime, timedelta

from sqlmodel import Session, select

from freela.api.events import bus
from freela.db.models import Lead, LeadStatus, Proposal, ProposalStatus, SentMode
from freela.db.session import get_engine, get_setting
from freela.platforms.base import ChallengeDetected, ProposalDraft
from freela.services.leads import get_adapter

log = logging.getLogger("freela.queue")


class QueueBusy(Exception):
    """A fila já está escoando."""


class Enqueued(Exception):
    """Este lead já está na fila ou já foi enviado."""


def enqueue(
    session: Session,
    lead_id: int,
    bid_amount: float,
    message: str,
    portfolio_refs: list[str] | None = None,
    attachment_names: list[str] | None = None,
    mode: SentMode = SentMode.MANUAL,
) -> Proposal:
    """Coloca uma proposta na fila. Idempotente por lead."""
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"lead {lead_id} não existe")

    # Guarda contra envio duplicado — inclusive se você clicar duas vezes.
    ja = session.exec(
        select(Proposal).where(
            Proposal.lead_id == lead_id,
            Proposal.status.in_(  # type: ignore[union-attr]
                [ProposalStatus.QUEUED, ProposalStatus.SENDING, ProposalStatus.SENT]
            ),
        )
    ).first()
    if ja is not None:
        raise Enqueued(
            f"este lead já está na fila ({ja.status.value})"
            if ja.status != ProposalStatus.SENT
            else "você já enviou proposta para este lead"
        )

    proposal = Proposal(
        lead_id=lead_id,
        bid_amount=bid_amount,
        message=message,
        portfolio_refs=portfolio_refs or [],
        attachment_names=attachment_names or [],
        status=ProposalStatus.QUEUED,
        sent_mode=mode,
        score_at_send=lead.score,
    )
    session.add(proposal)
    session.commit()
    session.refresh(proposal)

    log.info("enfileirado: lead %s por R$ %.0f", lead_id, bid_amount)
    return proposal


def queued(session: Session) -> list[Proposal]:
    stmt = (
        select(Proposal)
        .where(
            Proposal.status.in_(  # type: ignore[union-attr]
                [ProposalStatus.QUEUED, ProposalStatus.SENDING, ProposalStatus.FAILED]
            )
        )
        .order_by(Proposal.queued_at)  # type: ignore[arg-type]
    )
    return list(session.exec(stmt).all())


def cancel(session: Session, proposal_id: int) -> Proposal | None:
    p = session.get(Proposal, proposal_id)
    if p is None or p.status == ProposalStatus.SENT:
        return None
    p.status = ProposalStatus.CANCELLED
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def retry(session: Session, proposal_id: int) -> Proposal | None:
    """Devolve uma proposta falha para a fila."""
    p = session.get(Proposal, proposal_id)
    if p is None or p.status != ProposalStatus.FAILED:
        return None
    p.status = ProposalStatus.QUEUED
    p.error = None
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def mark_sent_manually(session: Session, proposal_id: int) -> Proposal | None:
    """Você enviou esta proposta À MÃO na Workana. O app para de contá-la como
    pendente.

    Existe por um caso REAL (12/08/2026): a Workana pediu o CAPTCHA no meio do
    envio, o Lucas marcou e clicou em "Enviar orçamento" ele mesmo — a proposta
    FOI —, mas o app tinha devolvido o item para `QUEUED` e não havia como
    dizer a ele que já tinha ido. Isso não é cosmético: ao liberar o disjuntor,
    a fila reenviaria a mesma proposta, gastando outra conexão e mandando duas
    mensagens ao mesmo cliente.

    Faz exatamente o que um envio bem-sucedido faz — inclusive tirar o lead de
    "novos" —, com uma diferença registrada no `error`: quem confirmou foi você,
    não a plataforma. `connects_spent=1` porque a conexão foi gasta do mesmo
    jeito; é assim que o teto diário e o custo continuam batendo com a realidade.
    """
    p = session.get(Proposal, proposal_id)
    if p is None or p.status == ProposalStatus.SENT:
        return None

    p.status = ProposalStatus.SENT
    p.sent_at = datetime.now()
    p.connects_spent = p.connects_spent or 1
    p.error = None
    session.add(p)

    lead = session.get(Lead, p.lead_id)
    if lead is not None:
        lead.status = LeadStatus.APPLIED
        session.add(lead)

    session.commit()
    session.refresh(p)
    return p


def recover_orphaned_sends(session: Session) -> int:
    """Resolve propostas presas em 'sending' de um envio interrompido.

    Se o backend fecha (ou trava) no meio de um envio, a proposta fica em
    'sending' para sempre e o lead nunca vira 'aplicado'. No próximo start,
    marcamos essas órfãs como falha COM AVISO — nunca reenviamos automático,
    porque não dá para saber se a proposta chegou a ir. A rede de segurança da
    busca (marcador 'já aplicado' da Workana) resolve o status do lead depois.
    """
    orfas = session.exec(
        select(Proposal).where(Proposal.status == ProposalStatus.SENDING)
    ).all()
    for p in orfas:
        p.status = ProposalStatus.FAILED
        p.error = (
            "Envio interrompido (o app fechou durante o envio). Confira na "
            "Workana se a proposta foi enviada ANTES de tentar de novo — pode "
            "já ter ido."
        )
        session.add(p)
    if orfas:
        session.commit()
    return len(orfas)


def sent_today(session: Session) -> int:
    hoje = datetime.now().date()
    enviadas = session.exec(
        select(Proposal).where(Proposal.status == ProposalStatus.SENT)
    ).all()
    return sum(1 for p in enviadas if p.sent_at and p.sent_at.date() == hoje)


@dataclass(slots=True)
class Pacing:
    """O ritmo de escoamento, lido do banco uma vez por execução."""

    intervalo_min: float
    intervalo_max: float
    teto_diario: int
    pausa_longa_a_cada: int

    @classmethod
    def load(cls, session: Session) -> Pacing:
        lo = float(get_setting(session, "queue_interval_min_seconds") or 180)
        hi = float(get_setting(session, "queue_interval_max_seconds") or 480)
        return cls(
            intervalo_min=lo,
            intervalo_max=max(lo, hi),
            teto_diario=int(get_setting(session, "queue_max_per_day") or 0),
            pausa_longa_a_cada=int(get_setting(session, "queue_long_pause_every") or 0),
        )

    def proximo_intervalo(self) -> float:
        """SORTEADO, nunca constante.

        É o ponto da mudança inteira: um envio a cada 30,00 segundos é um
        relógio, e nenhum disfarce de navegador sobrevive a um relógio.
        """
        return random.uniform(self.intervalo_min, self.intervalo_max)

    def pausa_longa(self) -> float:
        """O café, o almoço, a reunião. Toda agenda real tem buracos."""
        return random.uniform(15 * 60, 40 * 60)


class QueueDrainer:
    """Escoa a fila, uma proposta por vez, no ritmo configurado.

    O ritmo NÃO é decoração: é metade do disfarce. A outra metade (o navegador)
    fica em `browser.py`, e sozinha não adianta — um Chrome perfeitamente
    indistinguível que envia propostas a cada 30 segundos cravados continua
    sendo obviamente um robô.

    Houve aqui uma janela de horário ("só envia entre 8h e 20h"). Saiu a pedido
    do Lucas: o que entra na fila é para ser enviado, e um freio que segura a
    fila pela metade até o dia seguinte contraria a única promessa dela. Os
    freios que ficam são o intervalo sorteado, a pausa longa e o teto diário.
    """

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            raise QueueBusy("a fila já está escoando")
        self._stop.clear()
        self._task = asyncio.create_task(self._drain())

    def stop(self) -> None:
        """O botão de pânico. Para a fila imediatamente."""
        self._stop.set()

    async def _sleep_interruptivel(self, segundos: float) -> None:
        """Espera, mas acorda na hora se você pedir para parar."""
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=segundos)
        except TimeoutError:
            pass

    async def _drain(self) -> None:
        from freela.browser import browser

        with Session(get_engine()) as session:
            ritmo = Pacing.load(session)
            offscreen = bool(get_setting(session, "browser_offscreen"))

        # Garante o navegador ANTES de tentar enviar. Sem isto, mandar a fila
        # logo após abrir o app (sem uma busca antes) quebrava com "navegador
        # não iniciado".
        await browser.ensure_started(offscreen=offscreen)

        await bus.log("Escoando a fila...")
        enviadas_nesta_rodada = 0

        while not self._stop.is_set():
            if browser.blocked:
                await bus.log(
                    f"A fila parou: {browser.block_reason}", level="error"
                )
                break

            with Session(get_engine()) as session:
                # teto <= 0 significa SEM LIMITE — envia quantas houver na fila.
                if ritmo.teto_diario > 0 and sent_today(session) >= ritmo.teto_diario:
                    await bus.log(
                        f"Teto diário atingido ({ritmo.teto_diario} propostas). "
                        "A fila para por hoje.",
                        level="warn",
                    )
                    break

                proximo = session.exec(
                    select(Proposal)
                    .where(Proposal.status == ProposalStatus.QUEUED)
                    .order_by(Proposal.queued_at)  # type: ignore[arg-type]
                ).first()

                if proximo is None:
                    break

                proposal_id = proximo.id

            bloqueado = await self._send_one(proposal_id)  # type: ignore[arg-type]
            await bus.emit("queue_changed")

            if bloqueado:
                # Desafio detectado. Parar É o tratamento: cada nova tentativa
                # contra um bloqueio ativo confirma o robô do outro lado.
                break
            if self._stop.is_set():
                break

            enviadas_nesta_rodada += 1
            if (
                ritmo.pausa_longa_a_cada > 0
                and enviadas_nesta_rodada % ritmo.pausa_longa_a_cada == 0
            ):
                pausa = ritmo.pausa_longa()
                await bus.log(f"Pausa longa: {pausa / 60:.0f} min.")
                await self._sleep_interruptivel(pausa)
            else:
                await self._sleep_interruptivel(ritmo.proximo_intervalo())

        await bus.log("Fila parada." if self._stop.is_set() else "Fila vazia.")
        await bus.emit("queue_changed")

    async def _send_one(self, proposal_id: int) -> bool:
        """Envia uma proposta. Devolve True se batemos num bloqueio.

        O retorno existe para que o laço saiba a diferença entre "esta proposta
        falhou" (segue para a próxima) e "a plataforma nos barrou" (para tudo).
        """
        with Session(get_engine()) as session:
            proposal = session.get(Proposal, proposal_id)
            if proposal is None or proposal.status != ProposalStatus.QUEUED:
                return False

            lead = session.get(Lead, proposal.lead_id)
            if lead is None:
                proposal.status = ProposalStatus.FAILED
                proposal.error = "o lead sumiu do banco"
                session.add(proposal)
                session.commit()
                return False

            proposal.status = ProposalStatus.SENDING
            proposal.attempts += 1
            session.add(proposal)
            session.commit()

            dados = (
                proposal.id,
                lead.url,
                lead.author,
                lead.title,
                proposal.bid_amount,
                proposal.message,
                list(proposal.portfolio_refs),
                list(proposal.attachment_names),
                lead.bids_count,
                lead.id,
            )

        (
            pid,
            url,
            author,
            title,
            amount,
            message,
            portfolio,
            attachments,
            bids,
            lead_id,
        ) = dados

        await bus.log(f"Enviando: {title[:50]} (R$ {amount:.0f})")

        erro: str | None = None
        ok = False
        connects = 0
        bloqueado = False
        try:
            adapter = get_adapter("workana")
            resultado = await adapter.send_proposal(
                ProposalDraft(
                    lead_url=url,
                    message=message,
                    bid_amount=amount,
                    client_name=author.split()[0] if author else "",
                    portfolio_refs=portfolio,
                    attachment_names=attachments,
                )
            )
            ok = resultado.ok
            connects = resultado.connects_spent
            if not ok:
                erro = resultado.message
        except ChallengeDetected as exc:
            # NÃO é uma falha desta proposta — é a plataforma nos barrando.
            # Tratar como falha comum faria a fila seguir para a próxima e
            # bater na mesma parede, o que é justamente como se transforma um
            # captcha em conta suspensa.
            bloqueado = True
            erro = str(exc)
            from freela.browser import browser

            evidencia = await browser.screenshot_evidence("envio")
            browser.block(f"desafio ao enviar proposta ({exc.evidence})")
            log.error("bloqueio detectado no envio da proposta %s: %s", pid, exc)
            await bus.log(
                f"BLOQUEIO: {exc}"
                + (f" Evidência: {evidencia}" if evidencia else ""),
                level="error",
            )
        except Exception as exc:  # a causa REAL é gravada, não engolida
            erro = f"{type(exc).__name__}: {exc}"
            log.exception("falha ao enviar proposta %s", pid)

        with Session(get_engine()) as session:
            proposal = session.get(Proposal, pid)
            if proposal is None:
                return bloqueado

            if bloqueado:
                # Volta para a FILA, não para "falhou": não foi a proposta que
                # deu errado, e ela precisa sair intacta quando o Lucas liberar.
                # Marcar como falha exigiria um "tentar de novo" manual em cada
                # item de uma fila que pode ter dezenas.
                proposal.status = ProposalStatus.QUEUED
                proposal.attempts = max(0, proposal.attempts - 1)
                proposal.error = None
                session.add(proposal)
                session.commit()
                return True

            if ok:
                proposal.status = ProposalStatus.SENT
                proposal.sent_at = datetime.now()
                proposal.bids_at_send = bids
                proposal.connects_spent = connects
                proposal.error = None

                # O lead sai da lista de "novos": você já se candidatou.
                lead = session.get(Lead, lead_id)
                if lead is not None:
                    lead.status = LeadStatus.APPLIED
                    session.add(lead)
            else:
                proposal.status = ProposalStatus.FAILED
                proposal.error = erro or "a Workana não confirmou o envio"

            session.add(proposal)
            session.commit()

        if ok:
            await bus.log(f"Proposta enviada: {title[:50]}")
        else:
            await bus.log(f"FALHOU: {title[:40]} — {erro}", level="error")
        return False


drainer = QueueDrainer()


def stale_queued(session: Session, hours: int = 24) -> list[Proposal]:
    """Propostas paradas na fila há muito tempo — provavelmente esquecidas."""
    limite = datetime.now() - timedelta(hours=hours)
    return [
        p
        for p in queued(session)
        if p.status == ProposalStatus.QUEUED and p.queued_at < limite
    ]
