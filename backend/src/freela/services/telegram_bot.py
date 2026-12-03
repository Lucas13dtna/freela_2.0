"""Montar e enviar uma proposta PELO CELULAR, conversando com o bot do Telegram.

O aviso de projetos novos (`telegram.notify_hot_leads`) traz um botão por
projeto. Tocar nele abre o CARTÃO do projeto — uma mensagem que se reescreve no
lugar a cada toque — com o mesmo que o diálogo de enfileirar do PC oferece:

- **Analisar** — `ai.analyze_briefing` (abre o briefing completo antes, como a
  rota) e já pré-marca os portfólios e anexos que a IA sugeriu;
- **Redigir com IA** — `ai.draft_proposal_stream`, no valor do cartão;
- **Portfólios** — liga e desliga peça por peça;
- **Anexos** — por GRUPO (o sufixo do nome do arquivo: SAAS, REELS…), como
  os chips de grupo do diálogo do PC; nunca arquivo por arquivo;
- **Valor / Texto** — você responde com o número ou com o texto inteiro;
- **Enviar** — pede CONFIRMAÇÃO, enfileira e liga o escoamento da fila. Depois
  avisa aqui se a proposta saiu ou falhou.

Nada sai sem o seu "Enviar agora": é o mesmo human-in-the-loop do PC, só que
em outra tela.

**Só o SEU chat é atendido.** O bot é público no Telegram — qualquer um que
achar o usuário dele pode mandar mensagem. Tudo que não vem do `chat_id`
conectado nos Ajustes é ignorado em silêncio.

Como escuta: long polling (`getUpdates`), uma tarefa no laço do backend, ligada
e desligada por `reconcile` conforme os Ajustes — o mesmo modelo do
`PollerSupervisor`. O rascunho de cada projeto vive na memória: o backend
reiniciou, o cartão volta aos valores sugeridos (a análise da IA fica, porque
ela é gravada no lead).
"""

from __future__ import annotations

import asyncio
import contextlib
import html
import logging
from collections.abc import Callable
from dataclasses import dataclass, field

from sqlmodel import Session, select

from freela.api.events import bus
from freela.db.models import Lead, LeadStatus, Platform, PortfolioItem, Proposal, ProposalStatus
from freela.db.session import get_engine
from freela.services import ai, strategy, telegram
from freela.services.anexos import group_by_suffix
from freela.services import leads as leads_service
from freela.services import queue as queue_service
from freela.services.money import format_amount
from freela.services.templates import render_message

log = logging.getLogger("freela.telegram.bot")

#: O long polling segura a conexão até isto, em segundos, esperando novidade.
POLL_S = 50

#: Teto do texto da proposta mostrado no cartão. O limite do Telegram é 4096
#: para a mensagem INTEIRA; o resto do cartão cabe com folga no que sobra.
PREVIA_MAX = 2600

#: Plataformas que limitam portfólios por proposta (igual ao diálogo do PC).
TETO_PORTFOLIOS = {"upwork": 4, "contra": 3}

#: Plataformas cuja candidatura não leva valor (o Contra).
SEM_VALOR = {"contra"}

#: Marca do lugar da prévia no cartão, trocada depois de medir o resto.
_PREVIA = "\x00previa\x00"

#: Status de proposta que contam como "já está indo / já foi".
_ATIVAS = (ProposalStatus.QUEUED, ProposalStatus.SENDING, ProposalStatus.SENT)


@dataclass
class Rascunho:
    """O que você está montando para um projeto, entre um toque e outro."""

    lead_id: int
    valor: float | None
    texto: str
    portfolios: list[str] = field(default_factory=list)  # external_ref
    anexos: list[str] = field(default_factory=list)  # nomes de arquivo
    #: O que está rodando agora ("Analisando…"). Segura toques repetidos.
    ocupado: str | None = None
    #: Última falha da IA ou do envio, mostrada no cartão.
    erro: str | None = None
    redigido: bool = False


class TelegramBot:
    def __init__(self, sessao: Callable[[], Session] | None = None) -> None:
        self._sessao = sessao or (lambda: Session(get_engine()))
        self._task: asyncio.Task | None = None
        self._offset = 0
        self._rascunhos: dict[int, Rascunho] = {}
        #: Esperando você digitar algo: {"tipo": "valor"|"texto", "lead": id, "card": msg_id}
        self._esperando: dict | None = None
        #: Tarefas soltas (análise, redação, vigia de envio) — guardadas para o
        #: coletor de lixo não as matar no meio.
        self._tarefas: set[asyncio.Task] = set()

    # ------------------------------------------------------------------
    # Liga / desliga
    # ------------------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._task is not None and not self._task.done()

    def reconcile(self, session: Session) -> None:
        """Liga se o Telegram está configurado e ligado; desliga se não."""
        if telegram.configured(session):
            if not self.running:
                self._task = asyncio.create_task(self._loop())
                log.info("bot do Telegram escutando")
        else:
            self.stop()

    def stop(self) -> None:
        if self._task is not None:
            self._task.cancel()
            self._task = None

    async def stop_and_wait(self) -> None:
        """Para e espera a tarefa morrer — antes de outro `getUpdates` (o
        "Conectar e testar"), que brigaria com o long polling deste."""
        task, self._task = self._task, None
        if task is not None:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    def _solta(self, coro) -> None:
        t = asyncio.create_task(coro)
        self._tarefas.add(t)
        t.add_done_callback(self._fim_da_tarefa)

    def _fim_da_tarefa(self, t: asyncio.Task) -> None:
        """Erro numa tarefa solta não pode sumir em silêncio.

        Sem isto, uma exceção no vigia do envio só virava um "Task exception
        was never retrieved" na coleta de lixo — e o aviso de "enviada"
        simplesmente não chegava, sem rastro (23/11/2026).
        """
        self._tarefas.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            log.error("tarefa do bot do Telegram falhou", exc_info=exc)
            try:
                asyncio.get_running_loop().create_task(
                    bus.log(f"Telegram: uma tarefa do bot falhou ({exc})", level="error")
                )
            except RuntimeError:
                pass

    # ------------------------------------------------------------------
    # Laço
    # ------------------------------------------------------------------

    def _credenciais(self) -> tuple[str, str]:
        with self._sessao() as s:
            return telegram._token(s), telegram._chat_id(s)

    async def _loop(self) -> None:
        espera = 5.0
        conflitos = 0
        while True:
            token, _ = self._credenciais()
            try:
                updates = await telegram._call(
                    token,
                    "getUpdates",
                    {
                        "offset": self._offset,
                        "timeout": POLL_S,
                        "allowed_updates": ["message", "callback_query"],
                    },
                    timeout=POLL_S + 15,
                )
                espera, conflitos = 5.0, 0
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                # Sem internet, Telegram fora, ou o "Conectar e testar" tomou o
                # getUpdates. Espera e tenta de novo, cada vez mais devagar.
                log.info("getUpdates falhou: %s", telegram._limpo(str(exc), token))
                # "Conflict": OUTRO programa está escutando o mesmo bot — um
                # segundo app aberto, ou um backend antigo que não fechou. Os
                # toques se dividem entre os dois ao acaso, e metade "falha".
                # Uma vez é o "Conectar e testar"; seguidas, não.
                if "Conflict" in str(exc):
                    conflitos += 1
                    if conflitos == 3:
                        await bus.log(
                            "Telegram: outro programa está escutando o mesmo bot "
                            "(um segundo MoveSet Freelas aberto?). Os botões do "
                            "celular vão falhar até ele fechar.",
                            level="error",
                        )
                await asyncio.sleep(espera)
                espera = min(espera * 2, 120)
                continue

            for upd in updates or []:
                self._offset = max(self._offset, int(upd.get("update_id", 0)) + 1)
                try:
                    await self.handle(upd)
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.exception("falha ao tratar update do Telegram")

    # ------------------------------------------------------------------
    # Entrada
    # ------------------------------------------------------------------

    async def handle(self, upd: dict) -> None:
        """Um update do Telegram. Público para os testes."""
        token, meu_chat = self._credenciais()
        if not token or not meu_chat:
            return

        cb = upd.get("callback_query")
        if cb:
            chat = str(((cb.get("message") or {}).get("chat") or {}).get("id", ""))
            if chat != meu_chat:
                return  # não é você: nem responde
            await self._callback(token, meu_chat, cb)
            return

        msg = upd.get("message")
        if msg:
            if str((msg.get("chat") or {}).get("id", "")) != meu_chat:
                return
            try:
                await self._mensagem(token, meu_chat, (msg.get("text") or "").strip())
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                motivo = self._motivo(token, exc)
                log.error("mensagem do Telegram falhou: %s", motivo, exc_info=exc)
                with contextlib.suppress(Exception):
                    await telegram.send(token, meu_chat, f"❗ Não deu: {html.escape(motivo)}")

    async def _responder(
        self, token: str, cb: dict, texto: str = "", alerta: bool = False
    ) -> None:
        """Tira o "carregando" do botão. Sem isto, ele gira até dar timeout.

        O Telegram aceita UMA resposta por toque: `_respondido` marca que ela
        já foi, para o tratamento de erro saber se ainda pode usar o alerta.
        """
        cb["_respondido"] = True
        try:
            await telegram._call(
                token, "answerCallbackQuery",
                {"callback_query_id": cb.get("id"), "text": texto[:190], "show_alert": alerta},
            )
        except Exception:
            pass

    @staticmethod
    def _motivo(token: str, exc: BaseException) -> str:
        return telegram._limpo(str(exc) or type(exc).__name__, token)

    async def _callback(self, token: str, chat: str, cb: dict) -> None:
        """Um toque num botão. Qualquer falha VIRA RESPOSTA no celular.

        Antes, uma exceção aqui só ia para o log do backend: o botão parava de
        girar (ou girava até o timeout) e nada mudava na tela — "o botão não
        funcionou", sem pista do porquê (23/11/2026).
        """
        try:
            await self._acao(token, chat, cb)
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            await self._falhou(token, chat, cb, exc)

    async def _falhou(self, token: str, chat: str, cb: dict, exc: Exception) -> None:
        motivo = self._motivo(token, exc)
        log.error("botão do Telegram falhou (%s): %s", cb.get("data"), motivo, exc_info=exc)
        with contextlib.suppress(Exception):
            await bus.log(f"Telegram: um botão falhou ({motivo})", level="error")
        if not cb.get("_respondido"):
            await self._responder(token, cb, f"Não deu: {motivo}", alerta=True)
        # Deixa o motivo no cartão — e, se nem o cartão der, numa mensagem.
        card = (cb.get("message") or {}).get("message_id")
        try:
            lead_id = int((cb.get("data") or "").split(":")[1])
        except (IndexError, ValueError):
            lead_id = None
        r = None
        if lead_id is not None:
            with contextlib.suppress(Exception):
                r = self._rascunho(lead_id)
        if r is not None:
            r.erro = f"Não deu: {motivo}"
            with contextlib.suppress(Exception):
                await self._atualizar(token, chat, card, lead_id)
                return
        with contextlib.suppress(Exception):
            await telegram.send(token, chat, f"❗ Não deu: {html.escape(motivo)}")

    async def _acao(self, token: str, chat: str, cb: dict) -> None:
        dado = cb.get("data") or ""
        card = (cb.get("message") or {}).get("message_id")
        partes = dado.split(":")
        acao = partes[0]
        try:
            lead_id = int(partes[1])
        except (IndexError, ValueError):
            await self._responder(token, cb)
            return

        r = self._rascunhos.get(lead_id)
        if r is not None and r.ocupado and acao not in ("c", "l"):
            await self._responder(token, cb, f"Espere: {r.ocupado.lower()}")
            return

        if acao == "l":  # abrir o cartão (mensagem nova)
            await self._responder(token, cb)
            await self._abrir(token, chat, lead_id)
        elif acao == "c":  # voltar ao cartão
            await self._responder(token, cb)
            await self._atualizar(token, chat, card, lead_id)
        elif acao == "a":
            await self._responder(token, cb, "Analisando…")
            self._solta(self._analisar(token, chat, card, lead_id))
        elif acao == "d":
            await self._responder(token, cb, "Redigindo…")
            self._solta(self._redigir(token, chat, card, lead_id))
        elif acao == "p":
            await self._responder(token, cb)
            await self._menu(token, chat, card, lead_id, "portfolio")
        elif acao == "an":
            await self._responder(token, cb)
            await self._menu_anexos(token, chat, card, lead_id)
        elif acao == "ag":
            aviso = self._alternar_grupo(lead_id, int(partes[2]))
            await self._responder(token, cb, aviso or "")
            await self._menu_anexos(token, chat, card, lead_id)
        elif acao == "pt":
            aviso = self._alternar(lead_id, int(partes[2]))
            await self._responder(token, cb, aviso or "")
            with self._sessao() as s:
                item = s.get(PortfolioItem, int(partes[2]))
                tipo = item.kind if item else "portfolio"
            # Um cartão antigo, de antes dos grupos, ainda tem botão de anexo
            # avulso: o toque vale, e o menu que volta já é o dos grupos.
            if tipo == "attachment":
                await self._menu_anexos(token, chat, card, lead_id)
            else:
                await self._menu(token, chat, card, lead_id, tipo)
        elif acao in ("v", "t"):
            await self._responder(token, cb)
            self._esperando = {"tipo": "valor" if acao == "v" else "texto", "lead": lead_id, "card": card}
            pedido = (
                "Mande o <b>valor</b> da proposta, só o número (ex.: 450)."
                if acao == "v"
                else "Mande o <b>texto inteiro</b> da proposta. Ele substitui o atual."
            )
            await telegram.send(token, chat, pedido)
        elif acao == "full":
            await self._responder(token, cb)
            r = self._rascunho(lead_id)
            for i in range(0, len(r.texto), 4000):
                await telegram.send(token, chat, html.escape(r.texto[i:i + 4000]))
        elif acao == "x":
            await self._responder(token, cb, "Dispensado")
            with self._sessao() as s:
                leads_service.dismiss(s, lead_id)
            await bus.leads_changed()
            self._rascunhos.pop(lead_id, None)
            await telegram.edit(token, chat, card, "Projeto dispensado.")
        elif acao == "s":
            await self._responder(token, cb)
            await self._confirmar(token, chat, card, lead_id)
        elif acao == "ok":
            await self._enviar(token, chat, card, lead_id, cb)
        else:
            await self._responder(token, cb)

    async def _mensagem(self, token: str, chat: str, texto: str) -> None:
        if texto.startswith("/novos"):
            await self._novos(token, chat)
            return

        esperando, self._esperando = self._esperando, None
        if esperando and not texto.startswith("/"):
            r = self._rascunho(esperando["lead"])
            if esperando["tipo"] == "valor":
                valor = _numero(texto)
                if valor is None or valor <= 0:
                    self._esperando = esperando  # continua esperando
                    await telegram.send(token, chat, "Não entendi o número. Mande só o valor, ex.: 450")
                    return
                r.valor = valor
                await telegram.send(token, chat, f"Valor: {html.escape(self._dinheiro(r.lead_id, valor))}")
            else:
                r.texto = texto
                r.redigido = True
                await telegram.send(token, chat, "Texto atualizado.")
            await self._atualizar(token, chat, esperando["card"], r.lead_id)
            return

        await telegram.send(
            token, chat,
            "Os avisos de projetos novos chegam aqui. Toque num projeto do aviso "
            "para analisar, redigir e enviar.\n\n/novos — os melhores projetos "
            "abertos agora",
        )

    # ------------------------------------------------------------------
    # Rascunho e cartão
    # ------------------------------------------------------------------

    def _rascunho(self, lead_id: int) -> Rascunho:
        r = self._rascunhos.get(lead_id)
        if r is not None:
            return r
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            if lead is None:
                raise LookupError("projeto não encontrado")
            plataforma = strategy.platform_of(s, lead)
            classe = strategy.classify_lead(s, lead)
            valor = None if plataforma in SEM_VALOR else strategy.price_for(s, lead, classe).amount
            r = Rascunho(lead_id=lead_id, valor=valor or None, texto=render_message(s, lead, classe))
            # Uma análise já feita (no PC ou aqui antes de reiniciar) volta.
            if lead.ai_analysis:
                r.portfolios = list(lead.ai_analysis.get("suggested_portfolio_refs") or [])
                r.anexos = list(lead.ai_analysis.get("suggested_attachment_names") or [])
        self._rascunhos[lead_id] = r
        return r

    def _dinheiro(self, lead_id: int, valor: float) -> str:
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            plat = s.get(Platform, lead.platform_id) if lead else None
            moeda = (lead.currency if lead else None) or (plat.currency if plat else "BRL")
        return format_amount(valor, moeda)

    def _situacao(self, s: Session, lead_id: int) -> Proposal | None:
        return s.exec(
            select(Proposal).where(
                Proposal.lead_id == lead_id,
                Proposal.status.in_(_ATIVAS),  # type: ignore[union-attr]
            )
        ).first()

    def cartao(self, lead_id: int) -> tuple[str, list[list[dict]]]:
        """O texto e os botões do cartão do projeto."""
        r = self._rascunho(lead_id)
        b = telegram.botao
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            if lead is None:
                return "Projeto não encontrado.", []
            plataforma = strategy.platform_of(s, lead)
            ja = self._situacao(s, lead_id)
            grupos = _grupos_de_anexos(s, lead.platform_id)
            pecas = {
                p.external_ref: p.label
                for p in s.exec(
                    select(PortfolioItem).where(
                        PortfolioItem.kind == "portfolio",
                        PortfolioItem.platform_id == lead.platform_id,
                    )
                ).all()
            }
            e = html.escape
            linhas = [f'<b><a href="{e(lead.url, quote=True)}">{e(lead.title or "(sem título)")}</a></b>']
            info = [f"nota {int(lead.score or 0)}"]
            if lead.budget_raw:
                info.append(e(lead.budget_raw))
            if lead.bids_count is not None:
                info.append(f"{lead.bids_count} propostas")
            linhas.append(" · ".join(info))
            if lead.status == LeadStatus.DISMISSED:
                linhas.append("<i>dispensado</i>")

            analise = lead.ai_analysis or {}
            if analise.get("summary"):
                linhas += ["", f"<b>Análise:</b> {e(_curto(analise['summary'], 700))}"]
                for alerta in (analise.get("red_flags") or [])[:4]:
                    linhas.append(f"⚠️ {e(_curto(str(alerta), 200))}")
            elif lead.description:
                trecho = lead.description.strip()
                if len(trecho) > 450:
                    trecho = trecho[:449] + "…"
                linhas += ["", e(trecho)]

            linhas.append("")
            if plataforma not in SEM_VALOR:
                valor = self._dinheiro(lead_id, r.valor) if r.valor else "—"
                linhas.append(f"<b>Valor:</b> {e(valor)}")
            nomes = [pecas.get(ref, ref) for ref in r.portfolios]
            linhas.append(f"<b>Portfólios ({len(nomes)}):</b> {e(', '.join(nomes)) or '—'}")
            if plataforma == "workana":
                linhas.append(f"<b>Anexos:</b> {e(_descrever_anexos(r.anexos, grupos))}")

            origem = "redigida" if r.redigido else "do template"
            linhas += ["", f"<b>Proposta ({origem}, {len(r.texto)} caracteres):</b>", _PREVIA]

            if r.ocupado:
                linhas += ["", f"⏳ <i>{e(r.ocupado)}</i>"]
            if r.erro:
                linhas += ["", f"❗ {e(r.erro)}"]
            if ja is not None:
                if ja.status == ProposalStatus.QUEUED:
                    linhas += ["", "📤 <b>Na fila.</b> Te aviso aqui quando sair."]
                elif ja.status == ProposalStatus.SENDING:
                    linhas += ["", "🚀 <b>Enviando agora…</b>"]
                else:
                    quando = f" às {ja.sent_at:%H:%M} de {ja.sent_at:%d/%m}" if ja.sent_at else ""
                    linhas += ["", f"✅ <b>Proposta enviada{quando}.</b>"]

            # A prévia do texto fica com o espaço que sobrar no teto do
            # Telegram. Uma mensagem acima dele é RECUSADA inteira — e o
            # cartão parava de responder a qualquer botão.
            sem_previa = "\n".join(linhas).replace(_PREVIA, "")
            espaco = min(PREVIA_MAX, telegram.LIMITE_MENSAGEM - telegram.tamanho_visivel(sem_previa) - 5)
            previa = r.texto
            unidades = previa.encode("utf-16-le")  # o Telegram conta assim
            cortado = len(unidades) // 2 > espaco
            if cortado:
                corte = unidades[: 2 * max(0, espaco - 1)]
                previa = corte.decode("utf-16-le", errors="ignore") + "…"
            texto = "\n".join(linhas).replace(_PREVIA, e(previa))
            if ja is not None:
                return texto, [[b("↻ Atualizar", f"c:{lead_id}")]]

        botoes = [
            [b("🔍 Analisar", f"a:{lead_id}"), b("✍️ Redigir com IA", f"d:{lead_id}")],
            [b(f"🖼 Portfólios ({len(r.portfolios)})", f"p:{lead_id}")]
            + (
                [b(f"📎 Anexos ({len(_marcados(r.anexos, grupos))})", f"an:{lead_id}")]
                if plataforma == "workana"
                else []
            ),
            ([b("💰 Valor", f"v:{lead_id}")] if plataforma not in SEM_VALOR else [])
            + [b("✏️ Texto", f"t:{lead_id}")],
        ]
        if cortado:
            botoes.append([b("📄 Ver texto inteiro", f"full:{lead_id}")])
        botoes.append([b("❌ Dispensar", f"x:{lead_id}"), b("🚀 Enviar", f"s:{lead_id}")])
        return texto, botoes

    async def _abrir(self, token: str, chat: str, lead_id: int) -> None:
        try:
            texto, botoes = self.cartao(lead_id)
        except LookupError:
            await telegram.send(token, chat, "Esse projeto não está mais no app.")
            return
        await telegram.send(token, chat, texto, botoes)

    async def _atualizar(self, token: str, chat: str, card: int | None, lead_id: int) -> None:
        try:
            texto, botoes = self.cartao(lead_id)
        except LookupError:
            texto, botoes = "Esse projeto não está mais no app.", []
        if card is None:
            await telegram.send(token, chat, texto, botoes)
            return
        try:
            await telegram.edit(token, chat, card, texto, botoes)
        except telegram.TelegramError as exc:
            # O cartão sumiu (você apagou a mensagem) ou não dá mais para
            # editar: um cartão novo, em vez de um botão que não responde.
            if "message to edit not found" in str(exc) or "can't be edited" in str(exc):
                await telegram.send(token, chat, texto, botoes)
            else:
                raise

    async def _mostrar(self, token: str, chat: str, card: int | None, lead_id: int) -> None:
        """`_atualizar` para as tarefas de fundo: NUNCA levanta.

        Uma análise que terminou não pode morrer calada porque a edição do
        cartão falhou — tenta um cartão novo e, se nem isso, registra.
        """
        try:
            await self._atualizar(token, chat, card, lead_id)
            return
        except Exception as exc:
            log.warning("cartão %s não atualizou: %s", card, self._motivo(token, exc))
        if card is not None:
            try:
                await self._atualizar(token, chat, None, lead_id)
                return
            except Exception as exc:
                log.warning("cartão novo também falhou: %s", self._motivo(token, exc))
        with contextlib.suppress(Exception):
            await bus.log("Telegram: o cartão do projeto não atualizou no celular.", level="error")

    # ------------------------------------------------------------------
    # Portfólios e anexos
    # ------------------------------------------------------------------

    def _alternar(self, lead_id: int, item_id: int) -> str | None:
        """Liga/desliga uma peça. Devolve um aviso se o teto da plataforma barrou."""
        r = self._rascunho(lead_id)
        with self._sessao() as s:
            item = s.get(PortfolioItem, item_id)
            lead = s.get(Lead, lead_id)
            if item is None or lead is None or item.platform_id != lead.platform_id:
                return "Peça não encontrada."
            plataforma = strategy.platform_of(s, lead)
        lista = r.portfolios if item.kind == "portfolio" else r.anexos
        ref = _ref(item)
        if ref in lista:
            lista.remove(ref)
            return None
        teto = TETO_PORTFOLIOS.get(plataforma) if item.kind == "portfolio" else None
        if teto is not None and len(lista) >= teto:
            return f"Máximo de {teto} na {plataforma.capitalize()}."
        lista.append(ref)
        return None

    def _grupos(self, lead_id: int) -> list[tuple[str, list[str]]]:
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            return _grupos_de_anexos(s, lead.platform_id) if lead else []

    def _alternar_grupo(self, lead_id: int, indice: int) -> str | None:
        """Marca o grupo INTEIRO (todos os arquivos do sufixo) ou desmarca."""
        r = self._rascunho(lead_id)
        grupos = self._grupos(lead_id)
        if not 0 <= indice < len(grupos):
            return "Grupo não encontrado. Abra os anexos de novo."
        _, nomes = grupos[indice]
        if all(n in r.anexos for n in nomes):
            r.anexos[:] = [n for n in r.anexos if n not in nomes]
        else:
            r.anexos.extend(n for n in nomes if n not in r.anexos)
        return None

    async def _menu_anexos(self, token: str, chat: str, card: int, lead_id: int) -> None:
        r = self._rascunho(lead_id)
        grupos = self._grupos(lead_id)
        if not grupos:
            texto = (
                "Nenhum grupo de anexos. Os grupos vêm do sufixo do nome do "
                "arquivo (ex.: Cliente_SAAS.mp4); sincronize nos Ajustes do app."
            )
        else:
            texto = "<b>Grupos de anexos</b> — toque para marcar ou desmarcar o grupo inteiro."
        botoes = []
        for i, (sufixo, nomes) in enumerate(grupos):
            marca = "✅" if all(n in r.anexos for n in nomes) else "▫️"
            botoes.append([telegram.botao(f"{marca} {sufixo} ({len(nomes)})", f"ag:{lead_id}:{i}")])
        botoes.append([telegram.botao("↩ Voltar", f"c:{lead_id}")])
        await telegram.edit(token, chat, card, texto, botoes)

    async def _menu(self, token: str, chat: str, card: int, lead_id: int, tipo: str) -> None:
        r = self._rascunho(lead_id)
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            itens = s.exec(
                select(PortfolioItem).where(
                    PortfolioItem.kind == tipo,
                    PortfolioItem.platform_id == (lead.platform_id if lead else -1),
                )
            ).all()
            itens = [(i.id, i.label, _ref(i)) for i in itens]
        escolhidos = r.portfolios if tipo == "portfolio" else r.anexos
        nome = "Portfólios" if tipo == "portfolio" else "Anexos"
        if not itens:
            texto = f"Nenhum item em {nome.lower()} para esta plataforma. Sincronize nos Ajustes do app."
        else:
            texto = f"<b>{nome}</b> — toque para marcar ou desmarcar."
        botoes = []
        for item_id, label, ref in itens:
            marca = "✅" if ref in escolhidos else "▫️"
            rotulo = label if len(label) <= 45 else label[:44] + "…"
            botoes.append([telegram.botao(f"{marca} {rotulo}", f"pt:{lead_id}:{item_id}")])
        botoes.append([telegram.botao("↩ Voltar", f"c:{lead_id}")])
        await telegram.edit(token, chat, card, texto, botoes)

    # ------------------------------------------------------------------
    # IA
    # ------------------------------------------------------------------

    async def _analisar(self, token: str, chat: str, card: int, lead_id: int) -> None:
        r = self._rascunho(lead_id)
        r.ocupado, r.erro = "Analisando o briefing (até 1 min)…", None
        try:
            # O ⏳ no cartão fica DENTRO do try: antes, uma falha ao mostrá-lo
            # pulava o `finally` e o projeto ficava preso em "Espere:
            # analisando…" para sempre — todo botão dele respondia só isso.
            await self._mostrar(token, chat, card, lead_id)
            # O briefing completo antes, como a rota `/analyze`: o card da
            # listagem traz só um trecho. Falhar aqui não impede a análise.
            with self._sessao() as s:
                lead = s.get(Lead, lead_id)
                try:
                    if lead and await leads_service.ensure_full_description(s, lead):
                        plat = s.get(Platform, lead.platform_id)
                        leads_service.rescore(
                            lead, strategy.build_score_config(s, plat.name if plat else None)
                        )
                        s.add(lead)
                        s.commit()
                except Exception as exc:
                    log.info("briefing completo indisponível para o lead %s: %s", lead_id, exc)

            def analisar() -> ai.BriefingAnalysis:
                with self._sessao() as s:
                    lead = s.get(Lead, lead_id)
                    if lead is None:
                        raise LookupError("projeto não encontrado")
                    if not ai.is_available(s):
                        raise ai.AiUnavailable(ai.unavailable_reason(s) or "IA indisponível.")
                    return ai.analyze_briefing(s, lead)

            analise = await asyncio.to_thread(analisar)
            # Como o diálogo do PC: a IA sugere, você confere.
            for ref in analise.suggested_portfolio_refs:
                if ref not in r.portfolios:
                    r.portfolios.append(ref)
            for nome in analise.suggested_attachment_names:
                if nome not in r.anexos:
                    r.anexos.append(nome)
            await bus.leads_changed()
        except Exception as exc:
            r.erro = f"A análise falhou: {exc}"
        finally:
            r.ocupado = None
        await self._mostrar(token, chat, card, lead_id)

    async def _redigir(self, token: str, chat: str, card: int, lead_id: int) -> None:
        r = self._rascunho(lead_id)
        r.ocupado, r.erro = "Redigindo com a IA (até 1 min)…", None
        try:
            await self._mostrar(token, chat, card, lead_id)  # ver `_analisar`
            valor = r.valor if r.valor else 600  # o mesmo padrão do diálogo
            texto = await asyncio.to_thread(
                lambda: "".join(ai.draft_proposal_stream(lead_id, valor, None))
            )
            if not texto.strip():
                raise ai.AiUnavailable("a IA devolveu um texto vazio")
            r.texto, r.redigido = texto.strip(), True
        except Exception as exc:
            r.erro = f"A redação falhou: {exc}"
        finally:
            r.ocupado = None
        await self._mostrar(token, chat, card, lead_id)

    # ------------------------------------------------------------------
    # Envio
    # ------------------------------------------------------------------

    def _problema(self, lead_id: int) -> str | None:
        """O que impede o envio — as mesmas regras do diálogo do PC."""
        r = self._rascunho(lead_id)
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            if lead is None:
                return "Esse projeto não está mais no app."
            plataforma = strategy.platform_of(s, lead)
            limite = ai.draft_max_chars(s, plataforma)
        if plataforma not in SEM_VALOR and not (r.valor and r.valor > 0):
            return "Defina o valor antes de enviar."
        if not r.texto.strip():
            return "A proposta está sem texto."
        if limite and len(r.texto) > limite:
            return (
                f"A proposta tem {len(r.texto)} caracteres; o limite aqui é {limite}. "
                "Redija de novo ou mande um texto mais curto."
            )
        teto = TETO_PORTFOLIOS.get(plataforma)
        if teto is not None and len(r.portfolios) > teto:
            return f"Máximo de {teto} portfólios na {plataforma.capitalize()}."
        return None

    async def _confirmar(self, token: str, chat: str, card: int, lead_id: int) -> None:
        problema = self._problema(lead_id)
        if problema:
            self._rascunho(lead_id).erro = problema
            await self._atualizar(token, chat, card, lead_id)
            return
        r = self._rascunho(lead_id)
        with self._sessao() as s:
            lead = s.get(Lead, lead_id)
            plataforma = strategy.platform_of(s, lead)
            grupos = _grupos_de_anexos(s, lead.platform_id)
            outras = len(
                s.exec(
                    select(Proposal).where(
                        Proposal.status == ProposalStatus.QUEUED, Proposal.lead_id != lead_id
                    )
                ).all()
            )
            titulo = lead.title if lead else ""
        partes = [f"Enviar a proposta para <b>{html.escape(titulo)}</b>"]
        if plataforma not in SEM_VALOR and r.valor:
            partes.append(f"por <b>{html.escape(self._dinheiro(lead_id, r.valor))}</b>")
        texto = " ".join(partes) + (
            f", com {len(r.portfolios)} portfólio(s)"
            + (
                f" e anexos {_descrever_anexos(r.anexos, grupos)}"
                if plataforma == "workana" and r.anexos
                else ""
            )
            + "?"
        )
        if outras:
            texto += (
                f"\n\nA fila tem mais {outras} proposta(s) esperando; "
                "elas também saem, no ritmo de sempre."
            )
        await telegram.edit(
            token, chat, card, texto,
            [[telegram.botao("✅ Enviar agora", f"ok:{lead_id}"), telegram.botao("↩ Voltar", f"c:{lead_id}")]],
        )

    async def _enviar(
        self, token: str, chat: str, card: int, lead_id: int, cb: dict | None = None
    ) -> None:
        async def responder(texto: str, alerta: bool = False) -> None:
            if cb is not None:
                await self._responder(token, cb, texto, alerta)

        problema = self._problema(lead_id)
        r = self._rascunho(lead_id)
        if problema:
            await responder(problema, alerta=True)
            r.erro = problema
            await self._mostrar(token, chat, card, lead_id)
            return
        try:
            with self._sessao() as s:
                proposta = queue_service.enqueue(
                    s,
                    lead_id=lead_id,
                    bid_amount=r.valor or 0,
                    message=r.texto,
                    portfolio_refs=list(r.portfolios),
                    attachment_names=list(r.anexos),
                )
                proposta_id = proposta.id
        except (queue_service.Enqueued, LookupError) as exc:
            await responder(str(exc), alerta=True)
            r.erro = str(exc)
            await self._mostrar(token, chat, card, lead_id)
            return

        # O vigia nasce ANTES de qualquer outra coisa que possa falhar. Ele
        # nascia depois de reescrever o cartão — e uma falha ali deixava a
        # proposta na fila, enviada, e o aviso de "enviada" sem ninguém para
        # mandá-lo (23/11/2026).
        self._solta(self._vigiar(token, chat, proposta_id, card=card))
        await responder("📤 Na fila. Te aviso aqui quando sair.")
        r.erro = None
        # O cartão mostra "Na fila" JÁ, antes de mexer no escoamento: é a
        # resposta visível ao toque, e não pode esperar nada.
        await self._mostrar(token, chat, card, lead_id)
        with contextlib.suppress(Exception):
            await bus.emit("queue_changed")
        if not queue_service.drainer.running:
            try:
                queue_service.drainer.start()
            except queue_service.QueueBusy:
                pass

    async def _vigiar(
        self, token: str, chat: str, proposta_id: int, card: int | None = None,
        intervalo: float = 5,
    ) -> None:
        """Acompanha a proposta até o fim: o cartão muda a cada passo (na fila
        → enviando → enviada) e o resultado chega também como mensagem nova,
        que é o que faz o celular apitar."""
        parada = 0
        visto = ProposalStatus.QUEUED  # o que o cartão já mostra
        prazo = asyncio.get_running_loop().time() + 3 * 3600
        while asyncio.get_running_loop().time() < prazo:
            await asyncio.sleep(intervalo)
            # Uma checagem que falha (o SQLite ocupado no instante em que a
            # fila grava o envio, por exemplo) não pode matar o vigia: tenta
            # de novo na próxima volta.
            try:
                with self._sessao() as s:
                    p = s.get(Proposal, proposta_id)
                    if p is None or p.status == ProposalStatus.CANCELLED:
                        if card is not None and p is not None:
                            await self._mostrar(token, chat, card, p.lead_id)
                        return
                    lead = s.get(Lead, p.lead_id)
                    titulo = html.escape((lead.title if lead else "")[:80])
                    status, erro, lead_id = p.status, p.error, p.lead_id
            except Exception as exc:
                log.warning("vigia da proposta %s: checagem falhou: %s", proposta_id, exc)
                continue
            if status != visto:
                visto = status
                if status == ProposalStatus.FAILED and lead_id in self._rascunhos:
                    self._rascunhos[lead_id].erro = f"O envio falhou: {erro or 'sem detalhe'}"
                if card is not None:
                    await self._mostrar(token, chat, card, lead_id)
            if status == ProposalStatus.SENT:
                await self._avisar(token, chat, f"✅ Proposta enviada: <b>{titulo}</b>")
                return
            if status == ProposalStatus.FAILED:
                await self._avisar(
                    token, chat,
                    f"❌ A proposta falhou: <b>{titulo}</b>\n{html.escape(erro or '')}\n"
                    "Dá para tentar de novo pela Fila, no PC.",
                )
                return
            # Na fila, mas a fila parou (bloqueio, teto do dia, alguém apertou
            # Parar): duas checagens seguidas para não confundir com o instante
            # entre uma proposta e outra.
            if status == ProposalStatus.QUEUED and not queue_service.drainer.running:
                parada += 1
                if parada >= 2:
                    await self._avisar(
                        token, chat,
                        f"⏸ A fila parou antes de enviar <b>{titulo}</b>. "
                        "Ela continua na fila — veja o motivo no PC.",
                    )
                    return
            else:
                parada = 0

    async def _avisar(self, token: str, chat: str, texto: str, tentativas: int = 4) -> None:
        """Manda um aviso insistindo: o resultado do envio é a mensagem que
        mais importa chegar, e uma oscilação de rede não pode engoli-la."""
        for i in range(tentativas):
            try:
                await telegram.send(token, chat, texto)
                return
            except Exception as exc:
                log.warning("aviso do Telegram falhou (tentativa %d): %s", i + 1, exc)
                await asyncio.sleep(min(5 * 2**i, 60))
        await bus.log("Telegram: o aviso do resultado do envio não saiu.", level="error")

    # ------------------------------------------------------------------
    # /novos
    # ------------------------------------------------------------------

    async def _novos(self, token: str, chat: str) -> None:
        with self._sessao() as s:
            leads = leads_service.visible_leads(s)
            leads = sorted(leads, key=lambda x: x.score or 0, reverse=True)[: telegram.MAX_LEADS * 2]
            dados = [(x.id, x.score, x.title) for x in leads]
        if not dados:
            await telegram.send(token, chat, "Nenhum projeto aberto agora.")
            return
        botoes = []
        for lead_id, score, titulo in dados:
            titulo = (titulo or "(sem título)").strip()
            if len(titulo) > 40:
                titulo = titulo[:39] + "…"
            botoes.append([telegram.botao(f"{int(score or 0)} · {titulo}", f"l:{lead_id}")])
        await telegram.send(token, chat, "<b>Melhores projetos abertos</b>", botoes)


def _grupos_de_anexos(s: Session, platform_id: int) -> list[tuple[str, list[str]]]:
    """Os grupos de anexos (sufixo → arquivos), na ordem do catálogo.

    Só os grupos: arquivo sem sufixo não é grupo que você criou, e fica fora
    do celular. A regra do sufixo é a de `anexos.py`, a mesma da tela e da IA.
    """
    nomes = [
        i.label
        for i in s.exec(
            select(PortfolioItem)
            .where(PortfolioItem.kind == "attachment", PortfolioItem.platform_id == platform_id)
            .order_by(PortfolioItem.id)
        ).all()
    ]
    return [(suf, arqs) for suf, arqs in group_by_suffix(nomes).items() if suf]


def _marcados(anexos: list[str], grupos: list[tuple[str, list[str]]]) -> list[str]:
    """Os grupos inteiros dentro da seleção."""
    return [suf for suf, nomes in grupos if nomes and all(n in anexos for n in nomes)]


def _descrever_anexos(anexos: list[str], grupos: list[tuple[str, list[str]]]) -> str:
    """"SAAS (3), REELS (4)" — a seleção contada em grupos, não em arquivos."""
    marcados = _marcados(anexos, grupos)
    cobertos = {n for suf, nomes in grupos if suf in marcados for n in nomes}
    tamanho = dict(grupos)
    partes = [f"{suf} ({len(tamanho[suf])})" for suf in marcados]
    soltos = [n for n in anexos if n not in cobertos]
    if soltos:
        partes.append(f"+{len(soltos)} arquivo(s) fora de grupo")
    return ", ".join(partes) or "—"


def _ref(item: PortfolioItem) -> str:
    """Como a proposta identifica a peça: portfólio pelo `external_ref` (índice
    na Workana, título na Upwork/Contra); anexo pelo NOME do arquivo — que é o
    que `attachment_names` e a análise da IA usam."""
    return item.external_ref if item.kind == "portfolio" else item.label


def _curto(texto: str, n: int) -> str:
    texto = texto.strip()
    return texto if len(texto) <= n else texto[: n - 1] + "…"


def _numero(texto: str) -> float | None:
    """ "450", "R$ 1.200", "1200,50" -> número. Ponto de milhar à brasileira."""
    limpo = "".join(c for c in texto if c.isdigit() or c in ".,")
    if not limpo:
        return None
    if "," in limpo:
        limpo = limpo.replace(".", "").replace(",", ".")
    elif limpo.count(".") == 1 and len(limpo.split(".")[1]) == 3:
        limpo = limpo.replace(".", "")  # "1.200" = mil e duzentos
    else:
        limpo = limpo.replace(".", "", max(0, limpo.count(".") - 1))
    try:
        return float(limpo)
    except ValueError:
        return None


bot = TelegramBot()
