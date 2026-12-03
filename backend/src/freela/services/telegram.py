"""Aviso de projetos novos no CELULAR, por um bot do Telegram.

É o mesmo aviso da notificação do Windows (`bus.hot_leads`), com o mesmo
critério (`notify_min_score`, projetos que apareceram NESTE ciclo do poller), só
que chega no telefone — para quando você não está na frente do PC. Sai do
backend, então vale com a janela do app minimizada ou escondida.

Como liga: você cria um bot no @BotFather, cola o token nos Ajustes, manda
/start para o bot e toca "Conectar e testar". O backend lê no `getUpdates` quem
falou com o bot e guarda esse chat_id — só esse chat recebe.

**O token vai na URL da API do Telegram** (`/bot<token>/sendMessage`). Duas
consequências tratadas aqui:

- o httpx registra a URL de cada requisição em nível INFO, e o log do backend
  aparece no painel do app — então o logger dele sobe para WARNING;
- mensagens de erro do httpx também carregam a URL — `_limpo` tira o token
  antes de qualquer texto de erro sair deste módulo.

Nunca levanta exceção para o poller: um aviso que não sai não pode derrubar a
varredura. Só a rota de teste vê os erros, para explicar o que falta.
"""

from __future__ import annotations

import asyncio
import html
import logging
import re
from collections.abc import Sequence

import httpx
from sqlmodel import Session

from freela.db.models import Lead
from freela.db.session import get_setting, set_setting

log = logging.getLogger("freela.telegram")

# Ver o docstring: sem isto, cada aviso escreveria o token no log do app.
logging.getLogger("httpx").setLevel(logging.WARNING)

API = "https://api.telegram.org"
TIMEOUT_S = 15

#: Quantos projetos entram na mensagem. O resto vira "+N".
MAX_LEADS = 5

_ROTULOS = {"workana": "Workana", "upwork": "Upwork", "contra": "Contra"}


class TelegramError(Exception):
    """Falha que a tela de Ajustes mostra como está — já sem o token."""


def _limpo(texto: str, token: str) -> str:
    return texto.replace(token, "<token>") if token else texto


def _token(session: Session) -> str:
    return str(get_setting(session, "telegram_bot_token") or "").strip()


def _chat_id(session: Session) -> str:
    return str(get_setting(session, "telegram_chat_id") or "").strip()


def configured(session: Session) -> bool:
    return bool(
        get_setting(session, "telegram_enabled") and _token(session) and _chat_id(session)
    )


# --------------------------------------------------------------------------
# API do Telegram
# --------------------------------------------------------------------------


#: Um cliente só, reaproveitado. Abrir um por chamada custava DNS + TCP + TLS
#: até a api.telegram.org a cada toque — e um toque no cartão faz duas
#: chamadas (tirar o "carregando" do botão e reescrever o cartão). Preso ao
#: laço que o criou: um cliente do httpx não atravessa event loops.
_cliente: httpx.AsyncClient | None = None
_cliente_laco: asyncio.AbstractEventLoop | None = None

#: Falhas em que o pedido comprovadamente NÃO chegou a ser processado — dá
#: para repetir sem risco de mensagem duplicada. Um timeout de leitura não
#: entra: o Telegram pode ter recebido.
_REPETIVEIS = (httpx.ConnectError, httpx.ConnectTimeout, httpx.RemoteProtocolError)


def _http() -> httpx.AsyncClient:
    global _cliente, _cliente_laco
    laco = asyncio.get_running_loop()
    if _cliente is None or _cliente_laco is not laco or getattr(_cliente, "is_closed", False):
        _cliente = httpx.AsyncClient(timeout=TIMEOUT_S)
        _cliente_laco = laco
    return _cliente


async def _call(
    token: str, metodo: str, payload: dict | None = None, timeout: float = TIMEOUT_S
) -> dict:
    """Uma chamada à Bot API. Devolve `result`; erro vira `TelegramError`."""
    url = f"{API}/bot{token}/{metodo}"
    try:
        try:
            r = await _http().post(url, json=payload or {}, timeout=timeout)
        except _REPETIVEIS:
            # Conexão do pool que o servidor já tinha fechado, ou um soluço de
            # rede: uma segunda tentativa, numa conexão nova, quase sempre passa.
            await asyncio.sleep(0.5)
            r = await _http().post(url, json=payload or {}, timeout=timeout)
    except httpx.HTTPError as exc:
        raise TelegramError(
            _limpo(f"sem conexão com o Telegram ({type(exc).__name__})", token)
        ) from None
    try:
        dados = r.json()
    except ValueError:
        dados = {}
    if r.status_code == 401 or r.status_code == 404:
        raise TelegramError("Token inválido. Confira o que o @BotFather te deu.")
    if not dados.get("ok"):
        motivo = dados.get("description") or f"HTTP {r.status_code}"
        raise TelegramError(_limpo(f"o Telegram recusou: {motivo}", token))
    return dados.get("result")


async def send(
    token: str, chat_id: str, texto: str, botoes: list[list[dict]] | None = None
) -> dict:
    """Manda uma mensagem. `botoes` = linhas de botões inline (`InlineKeyboard`)."""
    payload: dict = {
        "chat_id": chat_id,
        "text": texto,
        "parse_mode": "HTML",
        # A prévia do link da Workana ocupa a tela inteira do celular.
        "link_preview_options": {"is_disabled": True},
    }
    if botoes:
        payload["reply_markup"] = {"inline_keyboard": botoes}
    return await _call(token, "sendMessage", payload)


async def edit(
    token: str, chat_id: str, message_id: int, texto: str,
    botoes: list[list[dict]] | None = None,
) -> None:
    """Reescreve uma mensagem já enviada — o cartão do projeto se atualiza no
    lugar em vez de empilhar uma mensagem nova a cada toque."""
    payload: dict = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": texto,
        "parse_mode": "HTML",
        "link_preview_options": {"is_disabled": True},
        "reply_markup": {"inline_keyboard": botoes or []},
    }
    try:
        await _call(token, "editMessageText", payload)
    except TelegramError as exc:
        # Tocar duas vezes no mesmo botão reescreve o mesmo texto, e o
        # Telegram recusa. Não é erro de verdade.
        if "message is not modified" not in str(exc):
            raise


#: O teto do Telegram para uma mensagem é 4096, contado no texto JÁ sem as
#: tags HTML e em unidades UTF-16 (um emoji conta 2). Com folga.
LIMITE_MENSAGEM = 4000


def tamanho_visivel(texto_html: str) -> int:
    """Quanto a mensagem ocupa no teto do Telegram (ver `LIMITE_MENSAGEM`)."""
    visivel = html.unescape(re.sub(r"<[^>]+>", "", texto_html))
    return len(visivel.encode("utf-16-le")) // 2


def botao(texto: str, dado: str) -> dict:
    """Um botão inline. O Telegram limita `callback_data` a 64 bytes."""
    assert len(dado.encode()) <= 64, dado
    return {"text": texto, "callback_data": dado}


async def discover_chat_id(token: str) -> str:
    """O chat de quem mandou mensagem para o bot por último.

    O bot é seu e recém-criado: a única pessoa que fala com ele é você. Pega o
    chat PRIVADO mais recente, para não cair num grupo se o bot for adicionado
    a um por engano.
    """
    updates = await _call(token, "getUpdates", {"allowed_updates": ["message"]})
    for upd in reversed(updates or []):
        chat = (upd.get("message") or {}).get("chat") or {}
        if chat.get("type") == "private" and chat.get("id") is not None:
            return str(chat["id"])
    raise TelegramError(
        "O bot ainda não recebeu mensagem sua. Abra o bot no Telegram, toque "
        "em Iniciar (ou mande /start) e tente de novo."
    )


# --------------------------------------------------------------------------
# Mensagens
# --------------------------------------------------------------------------


def hot_leads_text(platform: str, leads: Sequence[Lead]) -> str:
    """O resumo do ciclo: título, nota e orçamento de cada projeto, com link."""
    onde = _ROTULOS.get(platform, platform.capitalize())
    n = len(leads)
    cabeca = f"<b>{html.escape(onde)}: {n} projeto{'s' if n != 1 else ''} novo{'s' if n != 1 else ''}</b>"
    linhas = [cabeca, ""]
    for lead in leads[:MAX_LEADS]:
        titulo = html.escape(lead.title or "(sem título)")
        if lead.url:
            titulo = f'<a href="{html.escape(lead.url, quote=True)}">{titulo}</a>'
        linhas.append(f"<b>{int(lead.score or 0)}</b> · {titulo}")
        if lead.budget_raw:
            linhas.append(f"      {html.escape(lead.budget_raw)}")
    if n > MAX_LEADS:
        linhas.append(f"\n+{n - MAX_LEADS} no app")
    linhas.append("\nToque num projeto para analisar, redigir e enviar.")
    return "\n".join(linhas)


def hot_leads_buttons(leads: Sequence[Lead]) -> list[list[dict]]:
    """Um botão por projeto: abre o cartão dele (ver `telegram_bot`)."""
    linhas = []
    for lead in leads[:MAX_LEADS]:
        titulo = (lead.title or "(sem título)").strip()
        if len(titulo) > 40:
            titulo = titulo[:39] + "…"
        linhas.append([botao(f"{int(lead.score or 0)} · {titulo}", f"l:{lead.id}")])
    return linhas


async def notify_hot_leads(session: Session, platform: str, leads: Sequence[Lead]) -> bool:
    """Chamado pelo poller. Nunca levanta: devolve se o aviso saiu."""
    if not leads or not configured(session):
        return False
    token = _token(session)
    try:
        await send(
            token, _chat_id(session), hot_leads_text(platform, leads),
            hot_leads_buttons(leads),
        )
        return True
    except TelegramError as exc:
        log.warning("aviso no Telegram não saiu: %s", exc)
    except Exception as exc:  # o poller não pode morrer por causa do aviso
        log.warning("aviso no Telegram não saiu: %s", _limpo(repr(exc), token))
    return False


async def connect_and_test(session: Session) -> str:
    """Para o botão dos Ajustes: descobre o chat (se preciso) e manda um teste.

    Devolve o chat_id. Levanta `TelegramError` com o motivo para a tela.
    """
    token = _token(session)
    if not token:
        raise TelegramError("Cole o token do bot e salve antes de testar.")
    # Descobre SEMPRE primeiro: com um bot novo, o chat salvo pode ser de outro
    # bot. O salvo só serve de reserva — o `getUpdates` guarda só 24h, e depois
    # disso um bot já conectado não teria mais o que descobrir.
    salvo = _chat_id(session)
    try:
        chat_id = await discover_chat_id(token)
    except TelegramError:
        if not salvo:
            raise
        chat_id = salvo
    await send(
        token,
        chat_id,
        "<b>MoveSet Freelas conectado</b>\n"
        "Daqui em diante, os projetos novos acima do limiar de aviso chegam aqui. "
        "Toque num projeto do aviso para analisar, redigir com a IA, escolher "
        "portfólios e enviar.\n\n/novos — os melhores projetos abertos agora",
    )
    if chat_id != salvo:
        set_setting(session, "telegram_chat_id", chat_id)
        session.commit()
    return chat_id
