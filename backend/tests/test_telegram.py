"""Aviso de projetos novos no celular, pelo Telegram.

Protege três coisas: o aviso só sai configurado, uma falha dele nunca derruba o
poller, e o token do bot nunca aparece em texto de erro (o log do backend é
exibido no painel do app).
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead, Platform
from freela.db.session import get_setting, set_setting
from freela.services import telegram
from freela.services.poller import LeadPoller

TOKEN = "123456:SEGREDO-do-bot"


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.commit()
        yield s


@pytest.fixture
def chamadas(monkeypatch):
    """Troca a Bot API por um gravador. `respostas[metodo]` define o retorno."""
    feitas: list[tuple[str, dict]] = []
    respostas: dict[str, object] = {}

    async def falso(token, metodo, payload=None):
        feitas.append((metodo, payload or {}))
        r = respostas.get(metodo, True)
        if isinstance(r, Exception):
            raise r
        return r

    monkeypatch.setattr(telegram, "_call", falso)
    feitas_e_respostas = type("Bot", (), {"feitas": feitas, "respostas": respostas})
    return feitas_e_respostas


def _configura(session, chat_id="42"):
    set_setting(session, "telegram_enabled", True)
    set_setting(session, "telegram_bot_token", TOKEN)
    set_setting(session, "telegram_chat_id", chat_id)
    session.commit()


def _lead(session, *, score=80, titulo="Vídeo explicativo <SaaS> & cia", n=0) -> Lead:
    lead = Lead(
        platform_id=1,
        external_id=f"lead-{n}-{score}",
        title=titulo,
        url=f"https://www.workana.com/job/lead-{n}",
        budget_raw="R$ 300 - 600",
        score=score,
        first_seen_at=datetime.now(),
    )
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return lead


class TestMensagem:
    def test_escapa_html_do_titulo(self, session):
        texto = telegram.hot_leads_text("workana", [_lead(session)])
        assert "&lt;SaaS&gt; &amp; cia" in texto
        assert "<SaaS>" not in texto

    def test_leva_nota_link_e_orcamento(self, session):
        texto = telegram.hot_leads_text("workana", [_lead(session, score=88)])
        assert texto.startswith("<b>Workana: 1 projeto novo</b>")
        assert "<b>88</b>" in texto
        assert 'href="https://www.workana.com/job/lead-0"' in texto
        assert "R$ 300 - 600" in texto

    def test_corta_em_cinco_e_conta_o_resto(self, session):
        leads = [_lead(session, n=i) for i in range(8)]
        texto = telegram.hot_leads_text("workana", leads)
        assert "8 projetos novos" in texto
        assert texto.count("<a href") == 5
        assert "+3 no app" in texto


class TestAviso:
    async def test_desligado_nao_chama_o_telegram(self, session, chamadas):
        set_setting(session, "telegram_bot_token", TOKEN)
        set_setting(session, "telegram_chat_id", "42")
        session.commit()
        assert await telegram.notify_hot_leads(session, "workana", [_lead(session)]) is False
        assert chamadas.feitas == []

    async def test_sem_chat_nao_chama_o_telegram(self, session, chamadas):
        _configura(session, chat_id="")
        assert await telegram.notify_hot_leads(session, "workana", [_lead(session)]) is False
        assert chamadas.feitas == []

    async def test_configurado_manda_para_o_chat(self, session, chamadas):
        _configura(session)
        assert await telegram.notify_hot_leads(session, "workana", [_lead(session)]) is True
        metodo, payload = chamadas.feitas[0]
        assert metodo == "sendMessage"
        assert payload["chat_id"] == "42"
        assert payload["parse_mode"] == "HTML"

    async def test_falha_nao_levanta(self, session, chamadas):
        _configura(session)
        chamadas.respostas["sendMessage"] = RuntimeError("rede caiu")
        assert await telegram.notify_hot_leads(session, "workana", [_lead(session)]) is False


class TestPoller:
    async def test_ciclo_com_lead_quente_avisa_no_celular(self, session, chamadas, monkeypatch):
        _configura(session)
        set_setting(session, "notify_min_score", 75)
        session.commit()
        inicio = datetime.now() - timedelta(seconds=1)
        _lead(session, score=90)

        async def nada(**kw):
            return None

        monkeypatch.setattr("freela.services.poller.bus.hot_leads", nada)
        assert await LeadPoller("workana")._avisar_quentes(session, desde=inicio) == 1
        assert [m for m, _ in chamadas.feitas] == ["sendMessage"]

    async def test_telegram_fora_do_ar_nao_derruba_o_ciclo(self, session, chamadas, monkeypatch):
        _configura(session)
        set_setting(session, "notify_min_score", 75)
        session.commit()
        chamadas.respostas["sendMessage"] = telegram.TelegramError("fora do ar")
        inicio = datetime.now() - timedelta(seconds=1)
        _lead(session, score=90)

        async def nada(**kw):
            return None

        monkeypatch.setattr("freela.services.poller.bus.hot_leads", nada)
        assert await LeadPoller("workana")._avisar_quentes(session, desde=inicio) == 1


class TestConectar:
    async def test_descobre_e_guarda_o_chat(self, session, chamadas):
        set_setting(session, "telegram_bot_token", TOKEN)
        session.commit()
        chamadas.respostas["getUpdates"] = [
            {"message": {"chat": {"id": -100, "type": "group"}}},
            {"message": {"chat": {"id": 777, "type": "private"}}},
        ]
        assert await telegram.connect_and_test(session) == "777"
        assert get_setting(session, "telegram_chat_id") == "777"
        assert chamadas.feitas[-1][1]["chat_id"] == "777"

    async def test_sem_mensagem_pede_o_start(self, session, chamadas):
        set_setting(session, "telegram_bot_token", TOKEN)
        session.commit()
        chamadas.respostas["getUpdates"] = []
        with pytest.raises(telegram.TelegramError, match="/start"):
            await telegram.connect_and_test(session)

    async def test_usa_o_chat_salvo_quando_nao_ha_o_que_descobrir(self, session, chamadas):
        _configura(session, chat_id="42")
        chamadas.respostas["getUpdates"] = []
        assert await telegram.connect_and_test(session) == "42"

    async def test_sem_token_explica(self, session, chamadas):
        with pytest.raises(telegram.TelegramError, match="token"):
            await telegram.connect_and_test(session)


class TestToken:
    def test_limpo_tira_o_token(self):
        msg = telegram._limpo(f"erro em https://api.telegram.org/bot{TOKEN}/sendMessage", TOKEN)
        assert TOKEN not in msg

    async def test_erro_de_rede_nao_vaza_o_token(self, monkeypatch):
        import httpx

        class Cliente:
            def __init__(self, *a, **k):
                pass

            async def __aenter__(self):
                return self

            async def __aexit__(self, *a):
                return False

            async def post(self, url, json=None, timeout=None):
                raise httpx.ConnectError(f"falhou {url}")

        monkeypatch.setattr(telegram.httpx, "AsyncClient", Cliente)
        monkeypatch.setattr(telegram, "_cliente", None)
        with pytest.raises(telegram.TelegramError) as exc:
            await telegram._call(TOKEN, "sendMessage", {})
        assert TOKEN not in str(exc.value)
        assert exc.value.__cause__ is None


class TestConexao:
    """Um cliente reaproveitado, e uma segunda chance quando a conexão cai."""

    def _cliente(self, monkeypatch, respostas):
        import httpx

        chamadas = []

        class Cliente:
            is_closed = False

            def __init__(self, *a, **k):
                pass

            async def post(self, url, json=None, timeout=None):
                chamadas.append(url)
                r = respostas.pop(0)
                if isinstance(r, Exception):
                    raise r
                return httpx.Response(200, json={"ok": True, "result": r})

        monkeypatch.setattr(telegram.httpx, "AsyncClient", Cliente)
        monkeypatch.setattr(telegram, "_cliente", None)
        monkeypatch.setattr(telegram.asyncio, "sleep", _sem_espera)
        return chamadas

    async def test_conexao_que_cai_tenta_de_novo_uma_vez(self, monkeypatch):
        import httpx

        chamadas = self._cliente(monkeypatch, [httpx.RemoteProtocolError("caiu"), {"message_id": 1}])
        assert await telegram._call(TOKEN, "sendMessage", {}) == {"message_id": 1}
        assert len(chamadas) == 2

    async def test_timeout_de_leitura_nao_repete(self, monkeypatch):
        """O Telegram pode ter recebido: repetir duplicaria a mensagem."""
        import httpx

        chamadas = self._cliente(monkeypatch, [httpx.ReadTimeout("lento"), {"message_id": 1}])
        with pytest.raises(telegram.TelegramError):
            await telegram._call(TOKEN, "sendMessage", {})
        assert len(chamadas) == 1

    async def test_o_cliente_e_reaproveitado(self, monkeypatch):
        self._cliente(monkeypatch, [True, True])
        await telegram._call(TOKEN, "answerCallbackQuery", {})
        primeiro = telegram._cliente
        await telegram._call(TOKEN, "editMessageText", {})
        assert telegram._cliente is primeiro


def test_tamanho_visivel_ignora_tags_e_conta_emoji_como_dois():
    assert telegram.tamanho_visivel('<b>a</b> &amp; <a href="x">b</a>') == len("a & b")
    assert telegram.tamanho_visivel("✅") == 1
    assert telegram.tamanho_visivel("🚀") == 2


async def _sem_espera(_):
    return None
