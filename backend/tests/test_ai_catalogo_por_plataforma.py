"""O catálogo que a IA vê é o da PLATAFORMA DA VAGA — nada de fora.

Encontrado no primeiro envio real do Contra (24/09/2026). O catálogo levava as
peças das três plataformas, e a análise de uma vaga do Contra sugeriu
`["1", "3", "SaaS Animated Explainer | Vendi", ...]`: índices da Workana e um
título da Upwork. O diálogo os pré-marcou, e eles ocuparam o teto de 3
projetos do Contra — a candidatura travou com a seleção aberta. Anexos da
Workana também iam junto, para uma plataforma que não tem anexo.

Nenhuma chamada paga aqui: só o catálogo e o filtro, sobre um banco em memória.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Platform, PortfolioItem
from freela.db.session import _seed_platforms
from freela.services.ai import (
    BriefingAnalysis,
    _portfolio_catalog,
    _so_do_catalogo,
    _system_blocks,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        _seed_platforms(s)
        s.commit()
        ids = {p.name: p.id for p in s.exec(select(Platform)).all()}
        s.add_all(
            [
                PortfolioItem(label="Explicativo Vendi", external_ref="1",
                              platform_id=ids["workana"]),
                PortfolioItem(label="SaaS Animated Explainer | Vendi",
                              external_ref="SaaS Animated Explainer | Vendi",
                              platform_id=ids["upwork"]),
                PortfolioItem(label="NVS Tech Demo Video",
                              external_ref="NVS Tech Demo Video Demo video",
                              platform_id=ids["contra"]),
                PortfolioItem(label="Vendi_SAAS.mp4", kind="attachment",
                              platform_id=ids["workana"]),
            ]
        )
        s.commit()
        yield s


class TestCatalogo:
    def test_so_os_da_plataforma(self, session):
        portfolios, anexos = _portfolio_catalog(session, "contra")
        assert [p.external_ref for p in portfolios] == ["NVS Tech Demo Video Demo video"]
        assert anexos == []  # o Contra não tem anexos

    def test_a_workana_continua_com_os_dela(self, session):
        portfolios, anexos = _portfolio_catalog(session, "workana")
        assert [p.external_ref for p in portfolios] == ["1"]
        assert [a.label for a in anexos] == ["Vendi_SAAS.mp4"]

    def test_o_prompt_nao_mostra_pecas_de_fora(self, session):
        texto = _system_blocks(session, "contra")[0]["text"]
        assert "NVS Tech Demo Video" in texto
        assert "ref=1 " not in texto
        assert "Upwork" not in texto.split("CATÁLOGO")[1]
        assert "Vendi_SAAS.mp4" not in texto

    def test_sem_plataforma_mostra_tudo(self, session):
        """Compatibilidade: quem não diz a plataforma continua vendo o catálogo
        inteiro, como antes."""
        portfolios, _ = _portfolio_catalog(session)
        assert len(portfolios) == 3


class TestFiltroDaResposta:
    def test_descarta_o_que_nao_esta_no_catalogo(self, session):
        """Os refs REAIS da proposta #245, contra o catálogo do Contra."""
        analise = BriefingAnalysis(
            service_type="explicativo",
            budget_realism="realista",
            suggested_portfolio_refs=[
                "1",
                "3",
                "SaaS Animated Explainer | Vendi",
                "NVS Tech Demo Video Demo video",
            ],
            suggested_attachment_names=["Vendi_SAAS.mp4"],
        )
        _so_do_catalogo(analise, *_portfolio_catalog(session, "contra"))
        assert analise.suggested_portfolio_refs == ["NVS Tech Demo Video Demo video"]
        assert analise.suggested_attachment_names == []
