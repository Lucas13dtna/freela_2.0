"""O funil de propostas, separado por plataforma (24/09/2026).

Pedido depois do primeiro envio real no Contra: a taxa de vitória somada não
diz nada útil quando a Workana envia muito e barato e o Contra é grátis e
recém-começado. O total continua existindo; cada plataforma ganha o seu.
"""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlmodel.pool import StaticPool

from freela.db.models import Lead, Platform, Proposal, ProposalStatus
from freela.db.session import get_session
from freela.services import analytics


@pytest.fixture
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        for nome in ("workana", "upwork", "contra"):
            s.add(Platform(name=nome))
        s.commit()
        yield s


def _enviar(session, platform_id: int, n: int, outcome: str | None = None, **kw):
    for i in range(n):
        lead = Lead(platform_id=platform_id, external_id=f"{platform_id}-{outcome}-{i}",
                    title="x")
        session.add(lead)
        session.commit()
        session.refresh(lead)
        session.add(
            Proposal(lead_id=lead.id, bid_amount=1, message="m",
                     status=ProposalStatus.SENT, outcome=outcome, **kw)
        )
    session.commit()


@pytest.fixture
def historico(session):
    # Workana: 10 enviadas, 2 ganhas, 5 perdidas. Contra: 1 enviada, sem desfecho.
    _enviar(session, 1, 2, "won")
    _enviar(session, 1, 5, "lost")
    _enviar(session, 1, 3)
    _enviar(session, 3, 1)
    # Na fila, não enviada: não entra em funil nenhum.
    lead = Lead(platform_id=3, external_id="fila", title="x")
    session.add(lead)
    session.commit()
    session.refresh(lead)
    session.add(Proposal(lead_id=lead.id, bid_amount=1, message="m",
                         status=ProposalStatus.QUEUED))
    session.commit()
    return session


class TestFunil:
    def test_cada_plataforma_so_conta_as_suas(self, historico):
        w = analytics.funnel(historico, "workana")
        c = analytics.funnel(historico, "contra")
        assert (w.sent, w.won, w.lost, w.pending) == (10, 2, 5, 3)
        assert (c.sent, c.won, c.lost, c.pending) == (1, 0, 0, 1)

    def test_o_total_e_a_soma(self, historico):
        total = analytics.funnel(historico)
        assert total.sent == 11 and total.won == 2

    def test_plataforma_sem_envio(self, historico):
        assert analytics.funnel(historico, "upwork").sent == 0


class TestRota:
    def test_sent_traz_o_funil_de_quem_enviou(self, historico):
        # Só o router, sem o app real: o `lifespan` dele chama `init_db()` no
        # banco de PRODUÇÃO (ver `test_platform_settings.py`).
        from fastapi import FastAPI

        from freela.api.routes import router

        app = FastAPI()
        app.include_router(router)
        app.dependency_overrides[get_session] = lambda: historico
        dados = TestClient(app).get("/sent").json()

        por = dados["funnels_by_platform"]
        # A Upwork não enviou nada: fica de fora, em vez de uma faixa de zeros.
        assert set(por) == {"workana", "contra"}
        assert por["workana"]["won"] == 2
        assert por["workana"]["win_rate_decided"] == round(100 * 2 / 7, 1)
        assert por["contra"]["pending"] == 1
        assert dados["funnel"]["sent"] == 11
