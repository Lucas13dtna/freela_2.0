"""A linha do Contra deixa de ser só rótulo (24/09/2026).

Ela existia desde a fundação, semeada SEM moeda — e o default do modelo é BRL.
A moeda de um lead novo vem da linha da plataforma, então sem esta migração
toda vaga do Contra nasceria em reais com valores em dólar.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela import config
from freela.db.models import Platform, Template
from freela.db.session import (
    _migrate_contra,
    _seed_platforms,
    get_platform_setting,
    set_platform_setting,
)
from freela.services import templates


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        _seed_platforms(s)
        s.commit()
        yield s


def _contra(session) -> Platform:
    return session.exec(select(Platform).where(Platform.name == "contra")).one()


class TestALinhaDaPlataforma:
    def test_a_semente_antiga_nascia_em_reais(self, session):
        """O ponto de partida: é ISTO que a migração conserta."""
        assert _contra(session).currency == "BRL"

    def test_vira_dolar_sem_comissao(self, session):
        _migrate_contra(session)
        session.commit()
        linha = _contra(session)
        assert (linha.currency, linha.fee_percent) == ("USD", 0.0)


class TestAjustes:
    def test_ingles_sem_preco_nos_textos(self, session):
        _migrate_contra(session)
        session.commit()
        assert get_platform_setting(session, "contra", "proposal_language") == "en"
        guia = get_platform_setting(session, "contra", "ai_draft_guidance")
        assert "Do NOT mention price" in guia

    def test_tabelas_de_preco_vazias_e_nao_as_da_workana(self, session):
        """Sem override, o Contra herdaria as tabelas GLOBAIS — que estão em reais."""
        _migrate_contra(session)
        session.commit()
        assert get_platform_setting(session, "contra", "bid_amounts_by_tier") == {}

    def test_nao_atropela_o_que_ja_foi_ajustado(self, session):
        set_platform_setting(session, "contra", "proposal_language", "pt")
        set_platform_setting(session, "contra", "polling_interval_minutes", 42)
        session.commit()
        _migrate_contra(session)
        session.commit()
        assert get_platform_setting(session, "contra", "proposal_language") == "pt"
        assert get_platform_setting(session, "contra", "polling_interval_minutes") == 42

    def test_nao_toca_nas_outras_plataformas(self, session):
        _migrate_contra(session)
        session.commit()
        assert templates.language_for(session, "workana") == "pt"


class TestTemplate:
    def test_template_proprio_sem_frase_de_preco(self, session):
        _migrate_contra(session)
        session.commit()
        t = session.exec(
            select(Template).where(Template.platform_id == _contra(session).id)
        ).one()
        assert t.language == "en" and t.active
        assert t.body == config.CONTRA_TEMPLATE_EN
        assert "price" not in t.body.lower()

    def test_nao_duplica_nem_substitui_um_existente(self, session):
        session.add(
            Template(name="meu", platform_id=_contra(session).id, body="x", language="en")
        )
        session.commit()
        _migrate_contra(session)
        session.commit()
        todos = session.exec(
            select(Template).where(Template.platform_id == _contra(session).id)
        ).all()
        assert [t.body for t in todos] == ["x"]


class TestIdempotente:
    def test_rodar_duas_vezes_nao_muda_nada(self, session):
        _migrate_contra(session)
        session.commit()
        # Você troca a moeda à mão depois — a migração não pode desfazer.
        _contra(session).currency = "EUR"
        session.commit()
        _migrate_contra(session)
        session.commit()
        assert _contra(session).currency == "EUR"
        assert len(session.exec(select(Template)).all()) == 1
