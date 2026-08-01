"""Higiene da lista de leads.

Cada busca reflete o que está ABERTO agora. Leads "novos" que você não tocou
são descartados antes de raspar de novo — assim projetos que fecharam desde a
última busca não ficam como fantasmas na lista.

Sobrevivem a uma nova busca:
- os que viraram proposta (fila / enviada / falha / cancelada) — pipeline;
- os que você dispensou — senão o lixo rejeitado volta toda vez.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Lead, LeadStatus, Platform, Proposal, ProposalStatus
from freela.services.leads import _discard_untouched


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.commit()
        yield s


def _lead(session, ext, status=LeadStatus.NEW):
    lead = Lead(
        platform_id=1,
        external_id=ext,
        title=f"Projeto {ext}",
        url=f"https://www.workana.com/job/{ext}",
        status=status,
    )
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return lead


def _ids(session):
    return {lead.external_id for lead in session.exec(select(Lead)).all()}


class TestDescarteDeIntocados:
    def test_lead_novo_intocado_e_descartado(self, session):
        _lead(session, "projeto-aberto-ontem")
        _discard_untouched(session, platform_id=1)
        assert "projeto-aberto-ontem" not in _ids(session)

    def test_lead_dispensado_sobrevive(self, session):
        # O lixo que você rejeitou não pode voltar na próxima busca.
        _lead(session, "projeto-ruim", status=LeadStatus.DISMISSED)
        _discard_untouched(session, platform_id=1)
        assert "projeto-ruim" in _ids(session)

    def test_lead_ja_aplicado_sobrevive(self, session):
        _lead(session, "projeto-ganho", status=LeadStatus.APPLIED)
        _discard_untouched(session, platform_id=1)
        assert "projeto-ganho" in _ids(session)

    def test_lead_com_proposta_na_fila_sobrevive(self, session):
        lead = _lead(session, "projeto-enfileirado")
        session.add(Proposal(lead_id=lead.id, bid_amount=1500, message="oi",
                             status=ProposalStatus.QUEUED))
        session.commit()
        _discard_untouched(session, platform_id=1)
        assert "projeto-enfileirado" in _ids(session)

    def test_lead_com_proposta_que_falhou_sobrevive(self, session):
        # Uma falha fica na fila para retry — a referência não pode ficar órfã.
        lead = _lead(session, "projeto-falhou")
        session.add(Proposal(lead_id=lead.id, bid_amount=1500, message="oi",
                             status=ProposalStatus.FAILED))
        session.commit()
        _discard_untouched(session, platform_id=1)
        assert "projeto-falhou" in _ids(session)

    def test_so_descarta_os_verdadeiramente_intocados(self, session):
        _lead(session, "intocado-1")
        _lead(session, "intocado-2")
        dispensado = _lead(session, "dispensado", status=LeadStatus.DISMISSED)
        aplicado = _lead(session, "aplicado", status=LeadStatus.APPLIED)

        _discard_untouched(session, platform_id=1)

        restantes = _ids(session)
        assert restantes == {"dispensado", "aplicado"}
        assert dispensado and aplicado  # ainda existem
