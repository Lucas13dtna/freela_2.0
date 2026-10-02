"""O tamanho da proposta redigida pela IA.

Até 02/10/2026 o limite morava no texto livre das orientações ("no máximo 700
caracteres") e o modelo o ignorava: propostas de 750 a 1.150 caracteres. Na
Upwork e no Contra nem chegava, porque as orientações delas eram outras. E a
última linha do prompt dizia "curta (um ou dois parágrafos)" — e, no Contra,
"no máximo 1300", contradizendo o limite.

Só a montagem de strings: nunca chama a API.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead, Platform
from freela.db.session import set_platform_setting, set_setting
from freela.services.ai import _draft_prompt, draft_max_chars


@pytest.fixture
def mundo():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.add(Platform(id=2, name="upwork", currency="USD"))
        s.add(Platform(id=3, name="contra", currency="USD"))
        s.commit()
        yield s


def _lead(s: Session, platform_id: int) -> Lead:
    lead = Lead(platform_id=platform_id, external_id=f"x{platform_id}", title="t", description="d")
    s.add(lead)
    s.commit()
    return lead


def test_default_e_700(mundo):
    assert draft_max_chars(mundo, "workana") == 700


def test_a_plataforma_herda_o_global(mundo):
    set_setting(mundo, "ai_draft_max_chars", 500)
    assert draft_max_chars(mundo, "upwork") == 500


def test_o_override_da_plataforma_vence(mundo):
    set_setting(mundo, "ai_draft_max_chars", 500)
    set_platform_setting(mundo, "upwork", "ai_draft_max_chars", 900)
    assert draft_max_chars(mundo, "upwork") == 900
    assert draft_max_chars(mundo, "workana") == 500


def test_o_contra_nunca_passa_do_editor(mundo):
    set_platform_setting(mundo, "contra", "ai_draft_max_chars", 5000)
    assert draft_max_chars(mundo, "contra") == 1300
    set_platform_setting(mundo, "contra", "ai_draft_max_chars", 0)
    assert draft_max_chars(mundo, "contra") == 1300


def test_zero_e_sem_limite(mundo):
    set_setting(mundo, "ai_draft_max_chars", 0)
    assert draft_max_chars(mundo, "workana") == 0
    prompt = _draft_prompt(mundo, _lead(mundo, 1), 800.0, None)
    assert "TAMANHO" not in prompt
    assert "Curta (um ou dois parágrafos)." in prompt


def test_o_tamanho_e_a_ultima_instrucao(mundo):
    set_setting(mundo, "ai_draft_guidance", "seja direto")
    prompt = _draft_prompt(mundo, _lead(mundo, 1), 800.0, None)
    ultima = prompt.strip().splitlines()[-1]
    assert ultima.startswith("TAMANHO")
    assert "700 caracteres" in ultima
    # A frase vaga que competia com o limite saiu.
    assert "Curta (um ou dois parágrafos)" not in prompt


def test_o_contra_nao_contradiz_o_limite(mundo):
    set_platform_setting(mundo, "contra", "ai_draft_max_chars", 600)
    prompt = _draft_prompt(mundo, _lead(mundo, 3), 0.0, None)
    assert "600 caracteres" in prompt
    assert "1300" not in prompt
