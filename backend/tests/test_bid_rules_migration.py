"""A remoção única da regra de preço "Locução / Narração"."""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Setting
from freela.db.session import _remove_locucao_bid_rule


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _rules(session) -> list[dict]:
    row = session.get(Setting, "bid_rules")
    return row.value if row else []


def _seed(session, regras):
    session.add(Setting(key="bid_rules", value=regras))
    session.commit()


_COM_LOCUCAO = [
    {"name": "Locução / Narração", "match_any": ["locução"], "amount": 300.0},
    {"name": "Explicativo / SaaS / B2B", "match_any": ["saas"], "amount": 1500.0},
]


def test_remove_a_regra_de_locucao(session):
    _seed(session, _COM_LOCUCAO)
    _remove_locucao_bid_rule(session)
    session.commit()

    nomes = [r["name"] for r in _rules(session)]
    assert "Locução / Narração" not in nomes
    assert "Explicativo / SaaS / B2B" in nomes  # o resto fica intacto


def test_e_idempotente_e_nao_reverte(session):
    _seed(session, _COM_LOCUCAO)
    _remove_locucao_bid_rule(session)
    session.commit()

    # O usuário recria a regra à mão; o marcador impede a migração de removê-la
    # de novo — ela roda uma vez só.
    row = session.get(Setting, "bid_rules")
    row.value = _COM_LOCUCAO
    session.add(row)
    session.commit()

    _remove_locucao_bid_rule(session)
    session.commit()
    assert "Locução / Narração" in [r["name"] for r in _rules(session)]


def test_sem_a_regra_e_no_op(session):
    _seed(session, [{"name": "Explicativo / SaaS / B2B", "match_any": ["saas"], "amount": 1500.0}])
    _remove_locucao_bid_rule(session)
    session.commit()
    assert len(_rules(session)) == 1
