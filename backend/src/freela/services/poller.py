"""Varre a listagem de tempos em tempos e avisa quando aparece coisa boa.

É o resto de um recurso que estava pela metade desde o começo: o evento de lead
quente existia, o Flutter já o tratava, e `polling_enabled` já aparecia nos
Ajustes — só faltava alguém disparar. Este módulo é esse alguém.

Molde direto do `QueueDrainer`, e pelo mesmo motivo dele: **o ritmo é metade do
disfarce**. Um poll a cada 10,00 minutos cravados é um relógio, e nenhum
disfarce de navegador sobrevive a um relógio.

O ritmo aqui é mais frouxo do que o desenho original previa, e a razão é um
achado do reconhecimento da Upwork (06/09/2026): a posição na lista do cliente é
decidida por um **leilão de Connects**, não pela ordem de chegada. Correr por
segundos não compra nada, e ainda entrega o padrão de "superhuman velocity" que
a plataforma bane. Detectar cedo continua valendo — o leilão fecha —, mas a
janela é de minutos e horas.
"""

from __future__ import annotations

import asyncio
import logging
import random
from datetime import datetime, timedelta

from sqlmodel import Session, select

from freela.api.events import bus
from freela.browser import BusyElsewhere, browser
from freela.db.models import Lead, LeadStatus, Platform
from freela.db.session import (
    get_engine,
    get_platform_setting,
    get_setting,
    platform_by_name,
)
from freela.platforms.base import ChallengeDetected, NotLoggedIn, SearchFilters
from freela.services import leads as leads_service
from freela.services import telegram

log = logging.getLogger("freela.poller")

#: Piso absoluto do intervalo, em segundos. Nenhum ajuste desce disto — um
#: campo mal preenchido nos Ajustes não pode virar uma varredura por segundo.
PISO_ABSOLUTO_SEGUNDOS = 60


class LeadPoller:
    """Um poller por plataforma. Roda enquanto `polling_enabled` estiver ligado."""

    def __init__(self, platform: str) -> None:
        self.platform = platform
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def start(self) -> None:
        if self.running:
            return
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())
        log.info("poller da %s ligado", self.platform)

    def stop(self) -> None:
        self._stop.set()

    async def wait_stopped(self) -> None:
        self.stop()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=10)
            except (TimeoutError, asyncio.CancelledError):
                self._task.cancel()

    async def _sleep_interruptivel(self, segundos: float) -> None:
        """Espera, mas acorda na hora se alguém pedir para parar."""
        try:
            await asyncio.wait_for(self._stop.wait(), timeout=segundos)
        except TimeoutError:
            pass

    # ------------------------------------------------------------------

    def _usa_navegador(self) -> bool:
        """A fonte ativa passa pelo navegador? Na dúvida, assume que sim.

        O default conservador importa: tratar uma fonte de navegador como se
        não fosse a faria ignorar o disjuntor e insistir contra um bloqueio
        ativo, que é como um captcha vira conta suspensa.
        """
        try:
            return bool(leads_service.get_source(self.platform).uses_browser)
        except Exception:
            return True

    def _cfg(self, session: Session, chave: str, padrao=None):
        valor = get_platform_setting(session, self.platform, chave)
        return padrao if valor is None else valor

    def _intervalo(self, session: Session) -> float:
        """SORTEADO em torno do configurado, nunca abaixo do piso.

        Mesmo raciocínio do `Pacing.proximo_intervalo`: um evento perfeitamente
        periódico é a assinatura, não o volume.
        """
        base = float(self._cfg(session, "polling_interval_minutes", 15) or 15) * 60
        sorteado = random.uniform(base * 0.7, base * 1.3)
        # O piso vem da FONTE: raspar o site pede cautela que uma API oficial
        # não pede. `PISO_ABSOLUTO_SEGUNDOS` é a rede embaixo de tudo, para o
        # caso de uma fonte declarar um piso irresponsável.
        piso = max(PISO_ABSOLUTO_SEGUNDOS, self._piso_da_fonte())
        return max(piso, sorteado)

    def _piso_da_fonte(self) -> int:
        try:
            return int(leads_service.get_source(self.platform).min_poll_seconds)
        except Exception:
            return PISO_ABSOLUTO_SEGUNDOS

    def _dentro_da_janela(self, session: Session, agora: datetime) -> bool:
        """A pausa noturna. Sem janela configurada, roda o dia todo.

        Existe para a Upwork: "spending Connects at all hours without a break" é
        gatilho documentado de revisão manual. A fila de ENVIO não tem janela —
        aquela saiu a pedido do Lucas, e o motivo continua válido: o que entra
        na fila é para ser enviado. Buscar é outra coisa.
        """
        inicio = self._cfg(session, "poll_hour_start")
        fim = self._cfg(session, "poll_hour_end")
        if inicio is None or fim is None:
            return True
        inicio, fim = int(inicio), int(fim)
        if inicio == fim:
            return True
        if inicio < fim:
            return inicio <= agora.hour < fim
        # Janela que atravessa a meia-noite (ex.: 22h às 6h).
        return agora.hour >= inicio or agora.hour < fim

    async def _loop(self) -> None:
        # Não varre no instante do start: o app ainda está subindo, e abrir o
        # Chrome junto com a janela do Flutter deixa a abertura pesada e
        # barulhenta. Sorteado também porque "varre exatamente ao abrir o app" é
        # um padrão tão reconhecível quanto um intervalo fixo.
        await self._sleep_interruptivel(random.uniform(30, 90))

        while not self._stop.is_set():
            espera = 15 * 60.0
            try:
                with Session(get_engine()) as session:
                    espera = self._intervalo(session)
                    if not self._cfg(session, "polling_enabled", False):
                        # Desligado no meio do caminho: o supervisor derruba a
                        # task, mas até lá não custa nada checar.
                        break
                    if not self._dentro_da_janela(session, datetime.now()):
                        await self._sleep_interruptivel(espera)
                        continue
                    # O disjuntor só vale para quem passa pelo navegador: uma
                    # fonte de API não tem como ser barrada por um captcha, e
                    # pará-la por causa dele seria perder leads à toa.
                    if self._usa_navegador() and browser.blocked_for(self.platform):
                        log.info(
                            "poller da %s pulou o ciclo: %s",
                            self.platform,
                            browser.block_reason_for(self.platform),
                        )
                        await self._sleep_interruptivel(espera)
                        continue

                await self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # nunca deixar o poller morrer em silêncio
                log.exception("ciclo do poller da %s falhou", self.platform)

            await self._sleep_interruptivel(espera)

        log.info("poller da %s parado", self.platform)

    async def _tick(self) -> None:
        """Um ciclo: varre, guarda, avisa.

        Sessões separadas por etapa, e não uma só aberta o ciclo inteiro,
        porque a varredura demora segundos e uma sessão aberta durante ela
        prenderia o SQLite sem necessidade.
        """
        inicio = datetime.now()

        with Session(get_engine()) as session:
            paginas = int(self._cfg(session, "poll_pages", 1) or 1)
            ttl_horas = float(self._cfg(session, "lead_ttl_hours", 6) or 6)
            escondido = bool(get_setting(session, "browser_offscreen"))

        # Sobe o navegador JÁ COM o ajuste de janela. Sem isto, `ensure_started`
        # (chamado lá dentro por `session_pages`) usa o `_offscreen` interno,
        # que é False até alguém dizer o contrário — e uma varredura automática
        # abriria uma janela do Chrome na cara do Lucas a cada ciclo, mesmo com
        # "esconder a janela" ligado nos Ajustes. Medido em 07/09/2026.
        if self._usa_navegador():
            await browser.ensure_started(offscreen=escondido)

        try:
            with Session(get_engine()) as session:
                await leads_service.search_and_store(
                    session,
                    self.platform,
                    # UMA página, não três: poll é frescor, não cobertura. A
                    # página 1 ordenada por recência já contém, por definição,
                    # tudo que apareceu desde o ciclo anterior.
                    SearchFilters(pages=paginas, impatient=True),
                    origem="poll",
                    lead_ttl=timedelta(hours=ttl_horas),
                )
        except BusyElsewhere:
            log.debug("poller da %s: navegador ocupado, fica para o próximo", self.platform)
            return
        except NotLoggedIn as exc:
            # Não abre disjuntor: sessão caída se resolve logando, e insistir
            # não piora nada. Avisa e segue — a UI já sabe tratar isto.
            await bus.log(f"Sessão expirada na {exc.platform}.", level="error")
            return
        except ChallengeDetected as exc:
            # Desafio se resolve PARANDO. Abre o disjuntor da plataforma; o
            # próximo ciclo vai pular sozinho enquanto durar.
            browser.block(
                f"desafio da {exc.platform} ({exc.evidence})", platform=exc.key
            )
            await bus.log(f"BLOQUEIO: {exc}", level="error")
            await bus.status_changed()
            return

        with Session(get_engine()) as session:
            await self._avisar_quentes(session, desde=inicio)

        # SEMPRE que o ciclo completa, e não só quando houve lead quente.
        #
        # Isto já foi condicionado ao que o ciclo tinha achado, e o bug estava
        # em confundir duas
        # perguntas diferentes: "apareceu algo digno de AVISO?" (que depende de
        # `notify_min_score`) e "a LISTA mudou?" (que não depende). Um projeto
        # novo com score abaixo do limiar dava `novos == 0`, o evento não saía,
        # e a lista na tela ficava velha até o Lucas trocar de aba.
        #
        # E a lista muda em todo ciclo mesmo sem lead novo: `search_and_store`
        # repontua tudo (frescor e concorrência mudam o tempo todo) e descarta o
        # que não aparece há horas. Uma mensagem de WebSocket a cada 15 minutos
        # não custa nada perto de uma tela desatualizada.
        await bus.leads_changed()

    async def _avisar_quentes(self, session: Session, desde: datetime) -> int:
        """UMA notificação com o resumo do que apareceu NESTE ciclo.

        O critério é `first_seen_at >= desde` — o instante em que este ciclo
        começou —, e não `status == NEW`. A diferença decide se a notificação
        serve para alguma coisa: com o critério de status, todo lead acima do
        limiar renotificaria a cada ciclo até você agir, e uma notificação que
        repete de 15 em 15 minutos é uma notificação que se desliga.

        Uma só, e não uma por lead: cinco notificações seguidas não são cinco
        avisos, são um aviso e quatro interrupções.
        """
        limiar = int(self._cfg(session, "notify_min_score", 75) or 75)
        plataforma = platform_by_name(session, self.platform)

        quentes = session.exec(
            select(Lead)
            .where(
                Lead.platform_id == plataforma.id,
                Lead.status == LeadStatus.NEW,
                Lead.first_seen_at >= desde,  # type: ignore[operator]
                Lead.score >= limiar,
            )
            .order_by(Lead.score.desc())  # type: ignore[union-attr]
        ).all()

        if not quentes:
            return 0

        melhor = quentes[0]
        await bus.hot_leads(
            platform=self.platform,
            count=len(quentes),
            best_title=melhor.title,
            best_score=melhor.score,
        )
        # O mesmo aviso no celular, se o Telegram estiver configurado. Nunca
        # levanta: um aviso que não sai não derruba a varredura.
        await telegram.notify_hot_leads(session, self.platform, quentes)
        return len(quentes)


class PollerSupervisor:
    """Liga e desliga os pollers conforme os Ajustes.

    Dirigido pelo SETTING, não por uma rota `start/stop`. `polling_enabled` já
    existe, já é editável e já aparece em `/status`; um segundo par de botões
    poderia divergir dele — que é exatamente o problema que
    `_migrate_queue_pacing` documenta ter acontecido com `queue_autodrain`.
    """

    def __init__(self) -> None:
        self._pollers: dict[str, LeadPoller] = {}

    def reconcile(self, session: Session) -> None:
        """Alinha os pollers rodando com o que está configurado. Idempotente."""
        from freela.services.leads import ADAPTERS

        for plataforma in session.exec(select(Platform).where(Platform.active)).all():
            nome = plataforma.name
            # Sem adapter não há o que varrer. A tabela `platforms` tem linhas
            # que são só RÓTULOS para o financeiro — "contra", "direct" —, e
            # elas herdavam o `polling_enabled` global: ligar a busca automática
            # subia um poller para cada uma, e todo ciclo morria em
            # `LookupError: plataforma sem adapter`.
            #
            # A herança acabou (`config.PLATFORM_EXCLUSIVE`, 08/09/2026), mas a
            # guarda fica: um override gravado à mão numa linha sem adapter
            # derrubaria o ciclo do mesmo jeito.
            if nome not in ADAPTERS:
                continue
            ligado = bool(get_platform_setting(session, nome, "polling_enabled"))
            poller = self._pollers.get(nome)

            if ligado and (poller is None or not poller.running):
                poller = poller or LeadPoller(nome)
                self._pollers[nome] = poller
                poller.start()
            elif not ligado and poller is not None and poller.running:
                poller.stop()
                log.info("poller da %s desligado", nome)

    def running(self) -> dict[str, bool]:
        return {nome: p.running for nome, p in self._pollers.items()}

    async def stop_all(self) -> None:
        for poller in self._pollers.values():
            await poller.wait_stopped()


supervisor = PollerSupervisor()
