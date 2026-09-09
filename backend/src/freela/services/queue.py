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
from freela.db.models import (
    Lead,
    LeadStatus,
    Platform,
    Proposal,
    ProposalStatus,
    SentMode,
)
from freela.db.session import (
    get_engine,
    get_platform_setting,
    get_setting,
    set_setting,
)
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
    payment_mode: str = "project",
    project_duration: str = "",
    boost_connects: int = 0,
    rate_increase_every: str = "",
    rate_increase_percent: str = "",
) -> Proposal:
    """Coloca uma proposta na fila. Idempotente por lead.

    Tudo que entra aqui é para ser enviado. Já houve um estado intermediário —
    a janela de veto do preparo automático —, e ele saiu junto com o recurso em
    08/09/2026: sem ninguém para produzi-lo, um estado a mais só tornava o
    escoamento mais difícil de entender.
    """
    lead = session.get(Lead, lead_id)
    if lead is None:
        raise LookupError(f"lead {lead_id} não existe")

    # Guarda contra envio duplicado — inclusive se você clicar duas vezes.
    ja = session.exec(
        select(Proposal).where(
            Proposal.lead_id == lead_id,
            Proposal.status.in_(  # type: ignore[union-attr]
                [
                    ProposalStatus.QUEUED,
                    ProposalStatus.SENDING,
                    ProposalStatus.SENT,
                ]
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
        # CONGELADA aqui, como `score_at_send`: daqui a um ano o lead pode ter
        # sumido e a plataforma pode ter mudado de moeda, e ainda assim tem que
        # dar para dizer em que moeda ESTE número era.
        currency=lead.currency or "BRL",
        message=message,
        portfolio_refs=portfolio_refs or [],
        attachment_names=attachment_names or [],
        status=ProposalStatus.QUEUED,
        payment_mode=payment_mode,
        project_duration=project_duration,
        boost_connects=boost_connects,
        rate_increase_every=rate_increase_every,
        rate_increase_percent=rate_increase_percent,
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
                [
                    ProposalStatus.QUEUED,
                    ProposalStatus.SENDING,
                    ProposalStatus.FAILED,
                ]
            )
        )
        .order_by(Proposal.queued_at)  # type: ignore[arg-type]
    )
    return list(session.exec(stmt).all())


def update_draft(
    session: Session,
    proposal_id: int,
    *,
    bid_amount: float | None = None,
    message: str | None = None,
    portfolio_refs: list[str] | None = None,
    attachment_names: list[str] | None = None,
    payment_mode: str | None = None,
    project_duration: str | None = None,
    boost_connects: int | None = None,
    rate_increase_every: str | None = None,
    rate_increase_percent: str | None = None,
) -> Proposal | None:
    """Edita uma proposta que ainda NÃO saiu.

    A fila escoa devagar, de propósito: uma proposta enfileirada de manhã pode
    sair à tarde. Sem isto, uma frase ruim custa cancelar e refazer tudo — o
    valor, os portfólios, os anexos — por causa de uma linha.

    Só QUEUED. Depois de `SENDING` não há o que editar (o navegador já está
    preenchendo o formulário), e depois de `SENT` o texto que o cliente recebeu
    é um FATO: reescrevê-lo aqui faria o histórico mentir sobre o que foi
    enviado. Para corrigir o VALOR registrado de uma enviada existe
    `followup.update_proposal`, que é outra operação com outro significado.
    """
    p = session.get(Proposal, proposal_id)
    if p is None or p.status != ProposalStatus.QUEUED:
        return None

    if bid_amount is not None:
        if bid_amount < 0:
            raise ValueError("o valor da proposta não pode ser negativo")
        p.bid_amount = bid_amount
    if message is not None:
        p.message = message
    if portfolio_refs is not None:
        p.portfolio_refs = list(portfolio_refs)
    if attachment_names is not None:
        p.attachment_names = list(attachment_names)
    if payment_mode is not None:
        p.payment_mode = payment_mode
    if project_duration is not None:
        p.project_duration = project_duration
    if boost_connects is not None:
        if boost_connects < 0:
            raise ValueError("o lance de boost não pode ser negativo")
        p.boost_connects = boost_connects
    if rate_increase_every is not None:
        p.rate_increase_every = rate_increase_every
    if rate_increase_percent is not None:
        p.rate_increase_percent = rate_increase_percent

    session.add(p)
    session.commit()
    session.refresh(p)
    return p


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


def _enviadas_hoje(session: Session, platform: str | None = None) -> list[Proposal]:
    """As propostas que SAÍRAM hoje, opcionalmente de uma plataforma só."""
    hoje = datetime.now().date()
    stmt = select(Proposal).where(Proposal.status == ProposalStatus.SENT)
    if platform:
        stmt = (
            stmt.join(Lead, Lead.id == Proposal.lead_id)  # type: ignore[arg-type]
            .join(Platform, Platform.id == Lead.platform_id)  # type: ignore[arg-type]
            .where(Platform.name == platform)
        )
    return [p for p in session.exec(stmt).all() if p.sent_at and p.sent_at.date() == hoje]


def sent_today(session: Session, platform: str | None = None) -> int:
    """Quantas saíram hoje. Sem `platform`, todas — é o número da barra de status.

    O teto diário passou a ser consultado POR PLATAFORMA (ver `_pode_enviar`), e
    a contagem tinha de acompanhar: com um número só, um teto de 5 gasto em
    cinco propostas da Workana pararia a Upwork pelo resto do dia — o inverso
    do que um limite por plataforma existe para fazer.
    """
    return len(_enviadas_hoje(session, platform))


def connects_today(session: Session, platform: str) -> int:
    """Connects gastos hoje NESTA plataforma.

    Só faz sentido onde a proposta custa. A Workana grava `connects_spent = 1`
    fixo porque lá a conexão é barata e sem teto; somá-la a qualquer coisa
    daria um número sem significado.
    """
    return sum(p.connects_spent or 0 for p in _enviadas_hoje(session, platform))


def _teto_atingido(session: Session, platform: str) -> str | None:
    """Esta plataforma já gastou o que podia hoje? Devolve o MOTIVO, ou `None`.

    Dois tetos, e eles medem coisas diferentes:

      * **propostas por dia** (`queue_max_per_day`) — o freio anti-banimento.
        Volume é sinal por si só, independente de qualquer disfarce.
      * **connects por dia** (`connects_budget_per_day`) — o freio de CAIXA, e
        só existe onde a proposta custa. Um teto de propostas não é um teto de
        connects: o custo varia por vaga (9 na que medimos; a Upwork cobra de 2
        a 16 conforme o orçamento do projeto), então "2 propostas" pode ser 8 ou
        32 connects. Na Workana ele fica em zero e nunca barra nada — lá a
        conexão é barata, e `connects_spent` é gravado como 1 fixo.

    Zero significa SEM LIMITE nos dois, como sempre significou aqui.

    Devolve o motivo em vez de um booleano porque ele vai para o painel de
    atividade: "a fila parou" sem dizer qual teto foi atingido manda o Lucas
    conferir os dois.
    """
    teto = int(get_platform_setting(session, platform, "queue_max_per_day") or 0)
    if teto > 0:
        enviadas = sent_today(session, platform)
        if enviadas >= teto:
            return (
                f"{platform}: teto diário atingido ({enviadas}/{teto} propostas). "
                "A fila dela para por hoje."
            )

    orcamento = int(get_platform_setting(session, platform, "connects_budget_per_day") or 0)
    if orcamento > 0:
        gastos = connects_today(session, platform)
        if gastos >= orcamento:
            return (
                f"{platform}: orçamento de connects do dia esgotado "
                f"({gastos}/{orcamento}). A fila dela para por hoje."
            )
    return None


def connects_restantes(session: Session, platform: str) -> int:
    """Quantos connects ainda cabem hoje. 0 = sem orçamento configurado.

    Zero é ambíguo de propósito e o chamador sabe ler: o portão só é aplicado
    quando há orçamento, e "sem orçamento" e "sobrou zero" nunca coexistem —
    `_teto_atingido` já teria barrado o segundo caso antes de chegar aqui.
    """
    orcamento = int(get_platform_setting(session, platform, "connects_budget_per_day") or 0)
    if orcamento <= 0:
        return 0
    return max(0, orcamento - connects_today(session, platform))


def gravar_opcoes_aprendidas(
    session: Session, opcoes: dict[str, list[str]]
) -> list[str]:
    """Guarda o que o adapter leu dos dropdowns do site. Devolve o que mudou.

    As opções vivem em componentes Vue e não existem no DOM antes de alguém
    abrir o dropdown — nenhuma fixture as captura, e uma lista escrita de
    memória deixaria o campo em branco no formulário sem dizer por quê. Então
    o app lê do próprio site, e um rótulo que a Upwork mude conserta-se sozinho
    na passagem seguinte.

    Mora aqui, e não na rota de conferência onde nasceu, porque OS DOIS
    caminhos passam pelo formulário: quem escoa a fila direto, sem nunca clicar
    em "Conferir no site", tinha os dropdowns permanentemente vazios — um campo
    que só se preenche depois de um passo manual opcional não está entregue.
    """
    mudou: list[str] = []
    for chave, lidas in (opcoes or {}).items():
        if not lidas:
            continue  # ler nada é falha de leitura, não "a lista esvaziou"
        if list(get_setting(session, chave) or []) != lidas:
            set_setting(session, chave, lidas)
            mudou.append(chave)
            log.info("opções de %s atualizadas: %s", chave, lidas)
    if mudou:
        session.commit()
    return mudou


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
        # Um aviso por plataforma por rodada. Sem isto, o laço repetiria
        # "teto atingido" a cada volta enquanto ainda houvesse fila de outra.
        ja_avisadas: set[str] = set()

        while not self._stop.is_set():
            with Session(get_engine()) as session:
                # Plataformas barradas AGORA. Um desafio numa delas não pode
                # segurar as propostas das outras: antes daqui o laço fazia
                # `if browser.blocked: break`, e com duas plataformas isso
                # significava que um captcha da Upwork parava a fila da Workana
                # inteira. Pular o item e seguir para o próximo preserva a
                # promessa da fila ("o que entra é para ser enviado") sem deixar
                # uma plataforma sequestrar a outra.
                bloqueadas = {
                    plat.name
                    for plat in session.exec(select(Platform)).all()
                    if browser.blocked_for(plat.name)
                }
                # Os tetos são POR PLATAFORMA, e por isso não param mais a
                # fila inteira: a que estourou sai do laço, as outras seguem.
                #
                # Antes daqui o teto era global e lido com `get_setting`, apesar
                # de `queue_max_per_day` estar em `PLATFORM_OVERRIDABLE` desde
                # que os ajustes por plataforma nasceram — configurar "2 por dia"
                # na aba da Upwork não fazia nada, e nada na tela dizia isso.
                # Mesma família do `ai_profile`: o override existia no banco,
                # aparecia nos Ajustes, e nunca chegava a quem decide.
                esgotadas = set()
                for plat in session.exec(select(Platform)).all():
                    motivo = _teto_atingido(session, plat.name)
                    if motivo:
                        esgotadas.add(plat.name)
                        if plat.name not in ja_avisadas:
                            ja_avisadas.add(plat.name)
                            await bus.log(motivo, level="warn")

                fora = bloqueadas | esgotadas

                stmt = (
                    select(Proposal)
                    .join(Lead, Lead.id == Proposal.lead_id)  # type: ignore[arg-type]
                    .join(Platform, Platform.id == Lead.platform_id)  # type: ignore[arg-type]
                    .where(Proposal.status == ProposalStatus.QUEUED)
                    .order_by(Proposal.queued_at)  # type: ignore[arg-type]
                )
                if fora:
                    stmt = stmt.where(Platform.name.not_in(fora))  # type: ignore[union-attr]
                proximo = session.exec(stmt).first()

                if proximo is None:
                    # Distinguir "acabou" de "sobrou, mas está tudo barrado" —
                    # senão o Lucas lê "Fila vazia" com propostas ainda nela.
                    if bloqueadas:
                        await bus.log(
                            "A fila parou: nada a enviar fora de "
                            f"{', '.join(sorted(bloqueadas))} ({browser.block_reason}).",
                            level="error",
                        )
                    elif esgotadas:
                        await bus.log(
                            "A fila parou: o que sobrou é de plataforma que "
                            f"atingiu o teto de hoje ({', '.join(sorted(esgotadas))}).",
                            level="warn",
                        )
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

            # A plataforma do LEAD, não uma constante. Era `get_adapter("workana")`
            # cravado lá embaixo, e com isso uma proposta da Upwork seria enviada
            # pelo adapter da Workana — que abriria a URL errada e falharia de um
            # jeito difícil de ler.
            plataforma = session.get(Platform, lead.platform_id)
            nome_plataforma = plataforma.name if plataforma else "workana"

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
                nome_plataforma,
                proposal.payment_mode,
                proposal.project_duration,
                proposal.boost_connects,
                proposal.rate_increase_every,
                proposal.rate_increase_percent,
                # Quanto SOBROU do orçamento de connects de hoje nesta
                # plataforma. O adapter compara com o custo real da vaga, que só
                # o formulário sabe. Zero = sem orçamento configurado.
                connects_restantes(session, nome_plataforma),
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
            nome_plataforma,
            payment_mode,
            project_duration,
            boost_connects,
            rate_every,
            rate_percent,
            connects_sobrando,
        ) = dados

        await bus.log(f"Enviando: {title[:50]} (R$ {amount:.0f})")

        erro: str | None = None
        ok = False
        connects = 0
        bloqueado = False
        aprendidas: dict[str, list[str]] = {}
        try:
            adapter = get_adapter(nome_plataforma)
            resultado = await adapter.send_proposal(
                ProposalDraft(
                    lead_url=url,
                    message=message,
                    bid_amount=amount,
                    client_name=author.split()[0] if author else "",
                    portfolio_refs=portfolio,
                    attachment_names=attachments,
                    # Campos da Upwork. A Workana os ignora, e os defaults
                    # seguros do draft valem para quem nunca os preencheu.
                    payment_mode=payment_mode or "project",
                    duration=project_duration or "",
                    boost_connects=boost_connects or 0,
                    rate_increase_every=rate_every or "",
                    rate_increase_percent=rate_percent or "",
                    max_connects=connects_sobrando or 0,
                )
            )
            ok = resultado.ok
            connects = resultado.connects_spent
            aprendidas = resultado.discovered_options or {}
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
            browser.block(
                f"desafio ao enviar proposta ({exc.evidence})", platform=exc.key
            )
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
            # As opções aprendidas valem mesmo que ESTE envio tenha falhado —
            # elas descrevem o site, não a proposta. Antes de qualquer retorno
            # antecipado, portanto.
            gravar_opcoes_aprendidas(session, aprendidas)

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
                proposal.error = erro or f"a {nome_plataforma} não confirmou o envio"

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
