"""A IA sai só pelo plano Claude: nunca pela API paga, nem com chave salva."""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead
from freela.db.session import set_setting
from freela.services import ai, claude_plan


@pytest.fixture
def engine(monkeypatch):
    eng = create_engine("sqlite://")
    SQLModel.metadata.create_all(eng)
    with Session(eng) as s:
        set_setting(s, "ai_enabled", True)
        set_setting(s, "ai_draft_max_chars", 0)
        s.add(Lead(id=1, platform_id=1, external_id="x", title="Vídeo",
                   description="Somos um SaaS.", url="https://exemplo/x"))
        s.commit()
    monkeypatch.setattr(ai, "get_engine", lambda: eng)
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    return eng


def _com_plano(monkeypatch):
    monkeypatch.setattr(claude_plan, "find_cli", lambda override="": "claude.exe")
    monkeypatch.setattr(claude_plan, "logged_in", lambda cli: True)


def test_sem_plano_nem_chave_explica(engine):
    with Session(engine) as s:
        assert ai.source(s) is None
        assert "claude auth login" in ai.unavailable_reason(s)


def test_plano_logado_e_a_origem(engine, monkeypatch):
    _com_plano(monkeypatch)
    with Session(engine) as s:
        assert ai.source(s) == "plan"
        assert ai.is_available(s)


def _com_chave_salva(engine, monkeypatch):
    """Uma chave antiga no banco E no ambiente: nenhuma das duas pode ser usada."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ambiente")
    with Session(engine) as s:
        set_setting(s, "ai_api_key", "sk-banco")
        s.commit()


def test_com_chave_mas_sem_plano_a_ia_fica_indisponivel(engine, monkeypatch):
    _com_chave_salva(engine, monkeypatch)
    with Session(engine) as s:
        assert ai.source(s) is None
        assert not ai.is_available(s)
        assert "nunca a API paga" in ai.unavailable_reason(s)


def test_plano_desligado_nos_ajustes_nao_abre_a_api(engine, monkeypatch):
    _com_plano(monkeypatch)
    _com_chave_salva(engine, monkeypatch)
    with Session(engine) as s:
        set_setting(s, "ai_use_plan", False)
        s.commit()
        assert ai.source(s) == "plan"


def test_redacao_pelo_plano(engine, monkeypatch):
    _com_plano(monkeypatch)
    monkeypatch.setattr(claude_plan, "stream_text", lambda *a: iter(["pelo ", "plano"]))
    assert "".join(ai.draft_proposal_stream(1, 1500.0)) == "pelo plano"


def test_plano_falhou_com_chave_nao_cai_na_api(engine, monkeypatch):
    _com_plano(monkeypatch)
    _com_chave_salva(engine, monkeypatch)

    def falha(*_a):
        raise claude_plan.PlanFailed("limite da janela de 5h")
        yield  # pragma: no cover — vira gerador

    monkeypatch.setattr(claude_plan, "stream_text", falha)
    with pytest.raises(ai.AiUnavailable, match="limite da janela de 5h"):
        "".join(ai.draft_proposal_stream(1, 1500.0))


def test_o_modulo_nao_tem_caminho_para_a_api():
    assert not hasattr(ai, "api_key")
    assert not hasattr(ai, "_client")
    assert not hasattr(ai, "_analise_pela_api")


def test_plano_falhou_sem_chave_diz_o_motivo(engine, monkeypatch):
    _com_plano(monkeypatch)

    def falha(*_a):
        raise claude_plan.PlanFailed("login vencido")
        yield  # pragma: no cover

    monkeypatch.setattr(claude_plan, "stream_text", falha)
    with pytest.raises(ai.AiUnavailable, match="login vencido"):
        "".join(ai.draft_proposal_stream(1, 1500.0))


def test_analise_pelo_plano(engine, monkeypatch):
    _com_plano(monkeypatch)
    vistos = {}

    def run_json(cli, model, system, prompt, schema):
        vistos["schema"] = schema
        return {
            "suggested_portfolio_refs": [], "suggested_attachment_suffix": "",
            "summary": "Um vídeo de 60s.", "red_flags": [], "service_type": "Explicativo",
            "budget_realism": "realista", "score_adjustment": 3,
        }

    monkeypatch.setattr(claude_plan, "run_json", run_json)
    with Session(engine) as s:
        analise = ai.analyze_briefing(s, s.get(Lead, 1))
    assert analise.summary == "Um vídeo de 60s."
    assert vistos["schema"] is ai._ANALYSIS_SCHEMA


def test_falha_do_resultado_do_cli():
    ok = {"type": "result", "subtype": "success", "is_error": False, "terminal_reason": "completed"}
    assert claude_plan._falha_do_resultado(ok) is None
    erro = {"type": "result", "is_error": True, "terminal_reason": "api_error",
            "result": "Claude AI usage limit reached", "api_error_status": 429}
    assert "usage limit" in claude_plan._falha_do_resultado(erro)


def test_chave_da_api_nao_vaza_para_o_cli(monkeypatch):
    """Com a chave no ambiente, o Claude Code cobraria a API, não o plano."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-segredo")
    assert "ANTHROPIC_API_KEY" not in claude_plan._env()
