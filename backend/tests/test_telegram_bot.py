"""Propostas pelo celular: o bot do Telegram.

O que importa proteger:
- só o chat conectado é atendido (o bot é público no Telegram);
- nada é enfileirado sem o "Enviar agora" — e com as mesmas regras do PC;
- o que você monta no cartão (valor, texto, portfólios, anexos) é o que vai
  para a fila.
"""

from __future__ import annotations

import pytest
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Lead, Platform, PortfolioItem, Proposal, ProposalStatus
from freela.db.session import set_setting
from freela.services import ai, telegram, telegram_bot
from freela.services import leads as leads_service
from freela.services import queue as queue_service
from freela.services.telegram_bot import TelegramBot, _numero

MEU_CHAT = "42"


@pytest.fixture
def engine():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.add(Platform(name="contra", fee_percent=0.0, currency="USD"))
        s.commit()
        set_setting(s, "telegram_enabled", True)
        set_setting(s, "telegram_bot_token", "123:tok")
        set_setting(s, "telegram_chat_id", MEU_CHAT)
        s.commit()
    return engine


@pytest.fixture
def bot(engine):
    return TelegramBot(sessao=lambda: Session(engine))


@pytest.fixture
def api(monkeypatch):
    """A Bot API trocada por um gravador."""
    feitas: list[tuple[str, dict]] = []

    async def falso(token, metodo, payload=None, timeout=None):
        feitas.append((metodo, payload or {}))
        if metodo == "sendMessage":
            return {"message_id": len(feitas)}
        return True

    monkeypatch.setattr(telegram, "_call", falso)
    return feitas


@pytest.fixture
def fila(monkeypatch):
    """O escoamento da fila trocado por um espião — nada abre navegador."""

    class Drainer:
        running = False
        starts = 0

        def start(self):
            Drainer.starts += 1
            Drainer.running = True

    d = Drainer()
    monkeypatch.setattr(queue_service, "drainer", d)
    return d


def _lead(engine, *, plataforma=1, titulo="Vídeo explicativo para SaaS") -> int:
    with Session(engine) as s:
        lead = Lead(
            platform_id=plataforma,
            external_id=f"x-{titulo}",
            title=titulo,
            url="https://www.workana.com/job/x",
            description="Precisamos de um vídeo explicativo animado de 60s.",
            budget_raw="R$ 1.000 - 3.000",
            score=80,
        )
        s.add(lead)
        s.commit()
        s.refresh(lead)
        return lead.id


def _peca(engine, label, ref, kind="portfolio", plataforma=1) -> int:
    with Session(engine) as s:
        p = PortfolioItem(label=label, external_ref=ref, kind=kind, platform_id=plataforma)
        s.add(p)
        s.commit()
        s.refresh(p)
        return p.id


def _toque(dado: str, chat: str = MEU_CHAT, card: int = 7) -> dict:
    return {
        "callback_query": {
            "id": "cb",
            "data": dado,
            "message": {"message_id": card, "chat": {"id": int(chat)}},
        }
    }


def _texto(texto: str, chat: str = MEU_CHAT) -> dict:
    return {"message": {"chat": {"id": int(chat)}, "text": texto}}


def _metodos(api):
    return [m for m, _ in api]


class TestSoOMeuChat:
    async def test_toque_de_outro_chat_e_ignorado(self, bot, api, engine):
        lead = _lead(engine)
        await bot.handle(_toque(f"l:{lead}", chat="999"))
        assert api == []

    async def test_mensagem_de_outro_chat_e_ignorada(self, bot, api):
        await bot.handle(_texto("/novos", chat="999"))
        assert api == []


class TestCartao:
    async def test_abrir_manda_o_cartao_com_os_botoes(self, bot, api, engine):
        lead = _lead(engine)
        await bot.handle(_toque(f"l:{lead}"))
        envio = [p for m, p in api if m == "sendMessage"][0]
        assert "Vídeo explicativo para SaaS" in envio["text"]
        dados = [b["callback_data"] for linha in envio["reply_markup"]["inline_keyboard"] for b in linha]
        assert {f"a:{lead}", f"d:{lead}", f"p:{lead}", f"v:{lead}", f"s:{lead}"} <= set(dados)

    async def test_contra_nao_tem_valor(self, bot, api, engine):
        lead = _lead(engine, plataforma=2)
        texto, botoes = bot.cartao(lead)
        dados = [b["callback_data"] for linha in botoes for b in linha]
        assert f"v:{lead}" not in dados
        assert "Valor:" not in texto

    async def test_ja_na_fila_nao_oferece_enviar(self, bot, engine):
        lead = _lead(engine)
        with Session(engine) as s:
            s.add(Proposal(lead_id=lead, bid_amount=500, message="m", status=ProposalStatus.QUEUED))
            s.commit()
        texto, botoes = bot.cartao(lead)
        assert "Na fila" in texto
        assert all(not b["callback_data"].startswith("s:") for linha in botoes for b in linha)


class TestPortfolios:
    async def test_marca_e_desmarca(self, bot, api, engine):
        lead = _lead(engine)
        peca = _peca(engine, "Explainer SaaS", "3")
        await bot.handle(_toque(f"pt:{lead}:{peca}"))
        assert bot._rascunho(lead).portfolios == ["3"]
        await bot.handle(_toque(f"pt:{lead}:{peca}"))
        assert bot._rascunho(lead).portfolios == []

    async def test_anexo_vai_pelo_nome_do_arquivo(self, bot, api, engine):
        lead = _lead(engine)
        peca = _peca(engine, "apresentacao_saas.pdf", "apresentacao_saas.pdf", kind="attachment")
        await bot.handle(_toque(f"pt:{lead}:{peca}"))
        assert bot._rascunho(lead).anexos == ["apresentacao_saas.pdf"]

    async def test_respeita_o_teto_do_contra(self, bot, api, engine):
        lead = _lead(engine, plataforma=2)
        pecas = [_peca(engine, f"P{i}", f"P{i}", plataforma=2) for i in range(4)]
        for p in pecas:
            await bot.handle(_toque(f"pt:{lead}:{p}"))
        assert len(bot._rascunho(lead).portfolios) == 3

    async def test_peca_de_outra_plataforma_nao_entra(self, bot, api, engine):
        lead = _lead(engine)
        peca = _peca(engine, "Do Contra", "C1", plataforma=2)
        await bot.handle(_toque(f"pt:{lead}:{peca}"))
        assert bot._rascunho(lead).portfolios == []


class TestValorETexto:
    async def test_valor_respondido_entra_no_rascunho(self, bot, api, engine):
        lead = _lead(engine)
        await bot.handle(_toque(f"v:{lead}"))
        await bot.handle(_texto("R$ 1.200"))
        assert bot._rascunho(lead).valor == 1200
        assert "editMessageText" in _metodos(api)

    async def test_valor_invalido_continua_esperando(self, bot, api, engine):
        lead = _lead(engine)
        await bot.handle(_toque(f"v:{lead}"))
        await bot.handle(_texto("caro"))
        await bot.handle(_texto("800"))
        assert bot._rascunho(lead).valor == 800

    async def test_texto_respondido_substitui_a_proposta(self, bot, api, engine):
        lead = _lead(engine)
        await bot.handle(_toque(f"t:{lead}"))
        await bot.handle(_texto("Olá! Faço o seu vídeo."))
        assert bot._rascunho(lead).texto == "Olá! Faço o seu vídeo."

    @pytest.mark.parametrize(
        ("bruto", "esperado"),
        [("450", 450), ("R$ 1.200", 1200), ("1200,50", 1200.5), ("1.234,56", 1234.56), ("2.5", 2.5), ("x", None)],
    )
    def test_numero(self, bruto, esperado):
        assert _numero(bruto) == esperado


class TestEnvio:
    async def test_enviar_pede_confirmacao_antes(self, bot, api, engine, fila):
        lead = _lead(engine)
        r = bot._rascunho(lead)
        r.valor, r.texto = 900, "Minha proposta."
        await bot.handle(_toque(f"s:{lead}"))
        with Session(engine) as s:
            assert s.exec(select(Proposal)).all() == []
        edicao = [p for m, p in api if m == "editMessageText"][-1]
        dados = [b["callback_data"] for linha in edicao["reply_markup"]["inline_keyboard"] for b in linha]
        assert f"ok:{lead}" in dados
        assert fila.starts == 0

    async def test_confirmar_enfileira_o_que_foi_montado_e_liga_a_fila(
        self, bot, api, engine, fila, monkeypatch
    ):
        monkeypatch.setattr(bot, "_solta", lambda coro: coro.close())
        lead = _lead(engine)
        peca = _peca(engine, "Explainer", "2")
        anexo = _peca(engine, "deck.pdf", "deck.pdf", kind="attachment")
        await bot.handle(_toque(f"pt:{lead}:{peca}"))
        await bot.handle(_toque(f"pt:{lead}:{anexo}"))
        r = bot._rascunho(lead)
        r.valor, r.texto = 1500, "Minha proposta."

        await bot.handle(_toque(f"ok:{lead}"))

        with Session(engine) as s:
            p = s.exec(select(Proposal)).one()
        assert p.status == ProposalStatus.QUEUED
        assert p.bid_amount == 1500
        assert p.message == "Minha proposta."
        assert list(p.portfolio_refs) == ["2"]
        assert list(p.attachment_names) == ["deck.pdf"]
        assert fila.starts == 1

    async def test_sem_valor_nao_enfileira(self, bot, api, engine, fila):
        lead = _lead(engine)
        r = bot._rascunho(lead)
        r.valor, r.texto = None, "Minha proposta."
        await bot.handle(_toque(f"ok:{lead}"))
        with Session(engine) as s:
            assert s.exec(select(Proposal)).all() == []
        assert "Defina o valor" in bot._rascunho(lead).erro

    async def test_contra_enfileira_sem_valor(self, bot, api, engine, fila, monkeypatch):
        monkeypatch.setattr(bot, "_solta", lambda coro: coro.close())
        lead = _lead(engine, plataforma=2)
        bot._rascunho(lead).texto = "Hi! I'd love to help."
        await bot.handle(_toque(f"ok:{lead}"))
        with Session(engine) as s:
            assert s.exec(select(Proposal)).one().bid_amount == 0

    async def test_texto_acima_do_limite_nao_enfileira(self, bot, api, engine, fila):
        lead = _lead(engine, plataforma=2)  # Contra: editor de 1500
        bot._rascunho(lead).texto = "a" * 2000
        await bot.handle(_toque(f"ok:{lead}"))
        with Session(engine) as s:
            assert s.exec(select(Proposal)).all() == []

    async def test_avisa_quando_a_proposta_sai(self, bot, api, engine):
        lead = _lead(engine)
        with Session(engine) as s:
            p = Proposal(lead_id=lead, bid_amount=500, message="m", status=ProposalStatus.SENT)
            s.add(p)
            s.commit()
            pid = p.id
        await bot._vigiar("tok", MEU_CHAT, pid, intervalo=0)
        assert "Proposta enviada" in [p for m, p in api if m == "sendMessage"][-1]["text"]

    async def test_avisa_quando_a_fila_para_antes(self, bot, api, engine, fila):
        lead = _lead(engine)
        with Session(engine) as s:
            p = Proposal(lead_id=lead, bid_amount=500, message="m", status=ProposalStatus.QUEUED)
            s.add(p)
            s.commit()
            pid = p.id
        fila.running = False
        await bot._vigiar("tok", MEU_CHAT, pid, intervalo=0)
        assert "A fila parou" in [p for m, p in api if m == "sendMessage"][-1]["text"]


class TestAvisoDoEnvioNaoSePerde:
    """23/11/2026: a proposta saiu, e o "✅ enviada" nunca chegou."""

    async def test_vigia_nasce_mesmo_se_o_cartao_falhar(self, bot, api, engine, fila, monkeypatch):
        soltas = []
        monkeypatch.setattr(bot, "_solta", lambda coro: soltas.append(coro))

        async def cartao_quebrado(*a, **k):
            raise telegram.TelegramError("Bad Request: can't parse entities")

        monkeypatch.setattr(bot, "_atualizar", cartao_quebrado)
        lead = _lead(engine)
        r = bot._rascunho(lead)
        r.valor, r.texto = 900, "Minha proposta."
        await bot._enviar("tok", MEU_CHAT, 7, lead)  # e não levanta mais
        assert len(soltas) == 1
        soltas[0].close()
        assert fila.starts == 1  # o cartão quebrado não segura a fila

    async def test_checagem_que_falha_nao_mata_o_vigia(self, bot, api, engine):
        lead = _lead(engine)
        with Session(engine) as s:
            p = Proposal(lead_id=lead, bid_amount=500, message="m", status=ProposalStatus.SENT)
            s.add(p)
            s.commit()
            pid = p.id

        original, falhas = bot._sessao, [1]

        def sessao_instavel():
            if falhas:
                falhas.pop()
                raise RuntimeError("database is locked")
            return original()

        bot._sessao = sessao_instavel
        await bot._vigiar("tok", MEU_CHAT, pid, intervalo=0)
        assert "Proposta enviada" in [p for m, p in api if m == "sendMessage"][-1]["text"]

    async def test_aviso_insiste_quando_o_telegram_oscila(self, bot, monkeypatch):
        tentativas = []

        async def instavel(token, chat, texto, botoes=None):
            tentativas.append(texto)
            if len(tentativas) < 3:
                raise telegram.TelegramError("sem conexão com o Telegram")
            return {}

        async def sem_espera(_):
            return None

        monkeypatch.setattr(telegram, "send", instavel)
        monkeypatch.setattr(telegram_bot.asyncio, "sleep", sem_espera)
        await bot._avisar("tok", MEU_CHAT, "✅ enviada")
        assert len(tentativas) == 3


class TestIA:
    async def test_analise_pre_marca_as_sugestoes(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)

        async def sem_navegador(session, lead, force=False):
            return False

        monkeypatch.setattr(leads_service, "ensure_full_description", sem_navegador)
        monkeypatch.setattr(ai, "is_available", lambda s: True)
        monkeypatch.setattr(
            ai,
            "analyze_briefing",
            lambda s, lead: ai.BriefingAnalysis(
                service_type="explicativo",
                budget_realism="ok",
                suggested_portfolio_refs=["1", "4"],
                suggested_attachment_names=["deck.pdf"],
                summary="Vídeo de 60s.",
            ),
        )
        await bot._analisar("tok", MEU_CHAT, 7, lead)
        r = bot._rascunho(lead)
        assert r.portfolios == ["1", "4"]
        assert r.anexos == ["deck.pdf"]
        assert r.ocupado is None and r.erro is None

    async def test_redacao_troca_o_texto(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)
        monkeypatch.setattr(ai, "draft_proposal_stream", lambda lid, valor, extra: iter(["Olá, ", "tudo bem?"]))
        await bot._redigir("tok", MEU_CHAT, 7, lead)
        r = bot._rascunho(lead)
        assert r.texto == "Olá, tudo bem?"
        assert r.redigido

    async def test_falha_da_ia_aparece_no_cartao(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)

        def falha(*a):
            raise ai.AiUnavailable("sem plano nem chave")

        monkeypatch.setattr(ai, "draft_proposal_stream", falha)
        await bot._redigir("tok", MEU_CHAT, 7, lead)
        assert "sem plano nem chave" in bot._rascunho(lead).erro


def test_aviso_traz_um_botao_por_projeto(engine):
    with Session(engine):
        leads = [Lead(id=i, platform_id=1, external_id=str(i), title=f"T{i}", score=80) for i in range(1, 8)]
    botoes = telegram.hot_leads_buttons(leads)
    assert len(botoes) == telegram.MAX_LEADS
    assert botoes[0][0]["callback_data"] == "l:1"


def test_o_modulo_expoe_um_bot_unico():
    assert isinstance(telegram_bot.bot, TelegramBot)


class TestTodoToqueTemResposta:
    """23/11/2026: botões que "às vezes falhavam" sem nada mudar na tela.

    Uma exceção num toque só ia para o log do backend; o celular ficava sem
    resposta nenhuma. Agora toda falha aparece lá — no alerta do botão, no
    cartão ou numa mensagem.
    """

    async def test_falha_antes_de_responder_vira_alerta(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)

        async def quebrado(*a, **k):
            raise RuntimeError("database is locked")

        monkeypatch.setattr(bot, "_confirmar", quebrado)
        await bot.handle(_toque(f"s:{lead}"))
        respostas = [p for m, p in api if m == "answerCallbackQuery"]
        # `s` responde antes de agir; a falha aparece então no cartão.
        assert len(respostas) == 1
        cartao = [p for m, p in api if m == "editMessageText"][-1]
        assert "database is locked" in cartao["text"]

    async def test_falha_sem_resposta_ainda_usa_o_alerta(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)

        def quebrado(*a, **k):
            raise RuntimeError("sem banco")

        monkeypatch.setattr(bot, "_problema", quebrado)
        await bot.handle(_toque(f"ok:{lead}"))
        resposta = [p for m, p in api if m == "answerCallbackQuery"][-1]
        assert resposta["show_alert"] is True
        assert "sem banco" in resposta["text"]

    async def test_cartao_que_nao_edita_vira_mensagem(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)
        bot._rascunho(lead)
        original = telegram._call

        async def edicao_quebrada(token, metodo, payload=None, timeout=None):
            if metodo == "editMessageText":
                raise telegram.TelegramError("o Telegram recusou: Bad Request: algo novo")
            return await original(token, metodo, payload, timeout)

        monkeypatch.setattr(telegram, "_call", edicao_quebrada)
        await bot.handle(_toque(f"c:{lead}"))
        assert any("Não deu" in p.get("text", "") for m, p in api if m == "sendMessage")

    async def test_cartao_apagado_volta_como_cartao_novo(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)
        original = telegram._call

        async def sumiu(token, metodo, payload=None, timeout=None):
            if metodo == "editMessageText":
                raise telegram.TelegramError("o Telegram recusou: Bad Request: message to edit not found")
            return await original(token, metodo, payload, timeout)

        monkeypatch.setattr(telegram, "_call", sumiu)
        await bot.handle(_toque(f"c:{lead}"))
        novo = [p for m, p in api if m == "sendMessage"][-1]
        assert "Vídeo explicativo" in novo["text"]
        assert novo["reply_markup"]["inline_keyboard"]

    async def test_analise_nunca_deixa_o_projeto_preso_em_espere(
        self, bot, api, engine, monkeypatch
    ):
        lead = _lead(engine)

        async def cartao_quebrado(*a, **k):
            raise telegram.TelegramError("sem conexão com o Telegram")

        monkeypatch.setattr(bot, "_atualizar", cartao_quebrado)
        monkeypatch.setattr(ai, "is_available", lambda s: False)
        monkeypatch.setattr(ai, "unavailable_reason", lambda s: "sem IA")
        await bot._analisar("tok", MEU_CHAT, 7, lead)
        assert bot._rascunho(lead).ocupado is None

    async def test_mensagem_que_falha_responde(self, bot, api, engine, monkeypatch):
        async def quebrado(*a, **k):
            raise RuntimeError("sem banco")

        monkeypatch.setattr(bot, "_novos", quebrado)
        await bot.handle(_texto("/novos"))
        assert "sem banco" in [p for m, p in api if m == "sendMessage"][-1]["text"]


class TestEnvioVisivel:
    async def test_enviar_agora_confirma_no_botao_e_no_cartao(self, bot, api, engine, fila, monkeypatch):
        monkeypatch.setattr(bot, "_solta", lambda coro: coro.close())
        lead = _lead(engine)
        r = bot._rascunho(lead)
        r.valor, r.texto = 900, "Minha proposta."
        await bot.handle(_toque(f"ok:{lead}"))
        assert "Na fila" in [p for m, p in api if m == "answerCallbackQuery"][-1]["text"]
        cartao = [p for m, p in api if m == "editMessageText"][-1]
        assert "Na fila" in cartao["text"]

    async def test_bloqueio_aparece_como_alerta(self, bot, api, engine, fila):
        lead = _lead(engine)
        bot._rascunho(lead).valor = None
        await bot.handle(_toque(f"ok:{lead}"))
        resposta = [p for m, p in api if m == "answerCallbackQuery"][-1]
        assert resposta["show_alert"] is True and "Defina o valor" in resposta["text"]

    async def test_cartao_acompanha_o_envio(self, bot, api, engine, monkeypatch):
        """Na fila → enviando → enviada, no PRÓPRIO cartão."""
        from datetime import datetime

        lead = _lead(engine)
        bot._rascunho(lead)
        with Session(engine) as s:
            p = Proposal(lead_id=lead, bid_amount=500, message="m", status=ProposalStatus.QUEUED)
            s.add(p)
            s.commit()
            pid = p.id

        passos = iter([ProposalStatus.SENDING, ProposalStatus.SENT])

        async def avanca(_):
            with Session(engine) as s:
                p = s.get(Proposal, pid)
                p.status = next(passos)
                if p.status == ProposalStatus.SENT:
                    p.sent_at = datetime(2026, 11, 23, 16, 10)
                s.add(p)
                s.commit()

        monkeypatch.setattr(telegram_bot.asyncio, "sleep", avanca)
        await bot._vigiar("tok", MEU_CHAT, pid, card=7)
        cartoes = [p["text"] for m, p in api if m == "editMessageText"]
        assert any("Enviando agora" in t for t in cartoes)
        assert "Proposta enviada às 16:10" in cartoes[-1]
        assert "Proposta enviada" in [p for m, p in api if m == "sendMessage"][-1]["text"]

    async def test_falha_do_envio_volta_ao_cartao_com_o_motivo(self, bot, api, engine, monkeypatch):
        lead = _lead(engine)
        bot._rascunho(lead)
        with Session(engine) as s:
            p = Proposal(
                lead_id=lead, bid_amount=500, message="m",
                status=ProposalStatus.FAILED, error="captcha na página",
            )
            s.add(p)
            s.commit()
            pid = p.id
        await bot._vigiar("tok", MEU_CHAT, pid, card=7, intervalo=0)
        cartao = [p for m, p in api if m == "editMessageText"][-1]
        assert "captcha na página" in cartao["text"]
        dados = [b["callback_data"] for linha in cartao["reply_markup"]["inline_keyboard"] for b in linha]
        assert f"s:{lead}" in dados  # dá para tentar de novo pelo celular


class TestCartaoCabeNoTelegram:
    async def test_texto_e_analise_longos_cabem(self, bot, engine):
        lead = _lead(engine)
        with Session(engine) as s:
            registro = s.get(Lead, lead)
            registro.ai_analysis = {"summary": "resumo " * 400, "red_flags": ["alerta " * 80] * 4}
            s.add(registro)
            s.commit()
        r = bot._rascunho(lead)
        r.texto = "🚀 proposta " * 400
        texto, botoes = bot.cartao(lead)
        assert telegram.tamanho_visivel(texto) <= telegram.LIMITE_MENSAGEM
        dados = [b["callback_data"] for linha in botoes for b in linha]
        assert f"full:{lead}" in dados


class TestAnexosPorGrupo:
    """No celular, os anexos vão só por GRUPO (o sufixo do nome), nunca
    arquivo por arquivo — 23/11/2026, a pedido do Lucas."""

    def _catalogo(self, engine):
        for nome in ("NVS_SAAS.mp4", "Lívia_REELS.mp4", "Omnidesk_SAAS.mp4", "solto.mp4"):
            _peca(engine, nome, nome, kind="attachment")

    async def test_menu_lista_so_os_grupos(self, bot, api, engine):
        self._catalogo(engine)
        lead = _lead(engine)
        await bot.handle(_toque(f"an:{lead}"))
        menu = [p for m, p in api if m == "editMessageText"][-1]
        rotulos = [b["text"] for linha in menu["reply_markup"]["inline_keyboard"] for b in linha]
        assert rotulos == ["▫️ SAAS (2)", "▫️ REELS (1)", "↩ Voltar"]

    async def test_grupo_marca_e_desmarca_todos_os_arquivos(self, bot, api, engine):
        self._catalogo(engine)
        lead = _lead(engine)
        await bot.handle(_toque(f"ag:{lead}:0"))
        assert bot._rascunho(lead).anexos == ["NVS_SAAS.mp4", "Omnidesk_SAAS.mp4"]
        menu = [p for m, p in api if m == "editMessageText"][-1]
        assert menu["reply_markup"]["inline_keyboard"][0][0]["text"] == "✅ SAAS (2)"
        await bot.handle(_toque(f"ag:{lead}:0"))
        assert bot._rascunho(lead).anexos == []

    async def test_cartao_mostra_os_grupos(self, bot, api, engine):
        self._catalogo(engine)
        lead = _lead(engine)
        await bot.handle(_toque(f"ag:{lead}:1"))
        texto, botoes = bot.cartao(lead)
        assert "<b>Anexos:</b> REELS (1)" in texto
        assert "Lívia_REELS.mp4" not in texto
        assert any(b["text"] == "📎 Anexos (1)" for linha in botoes for b in linha)

    async def test_grupo_vai_para_a_fila_como_arquivos(self, bot, api, engine, fila, monkeypatch):
        monkeypatch.setattr(bot, "_solta", lambda coro: coro.close())
        self._catalogo(engine)
        lead = _lead(engine)
        await bot.handle(_toque(f"ag:{lead}:0"))
        r = bot._rascunho(lead)
        r.valor, r.texto = 900, "Minha proposta."
        await bot.handle(_toque(f"ok:{lead}"))
        with Session(engine) as s:
            p = s.exec(select(Proposal)).one()
        assert list(p.attachment_names) == ["NVS_SAAS.mp4", "Omnidesk_SAAS.mp4"]

    async def test_grupo_que_sumiu_avisa(self, bot, api, engine):
        self._catalogo(engine)
        lead = _lead(engine)
        await bot.handle(_toque(f"ag:{lead}:9"))
        assert "Grupo não encontrado" in [p for m, p in api if m == "answerCallbackQuery"][-1]["text"]
