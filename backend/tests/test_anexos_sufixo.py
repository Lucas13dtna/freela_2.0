"""Anexos da Workana por GRUPO — o sufixo do nome do arquivo (24/09/2026).

`NVS_SAAS.mp4` é do grupo SAAS; `Agenda360_SAAS_CAPTURAS.mp4`, do grupo
SAAS_CAPTURAS. O Lucas anexa um grupo inteiro com um clique, e a IA escolhe um
grupo em vez de arquivos soltos.

Os nomes abaixo são os 33 anexos REAIS da conta, lidos do banco no dia. Com
nomes inventados a regra do "primeiro token é sempre o cliente" nunca seria
posta à prova — é `NVS_SAAS` que a exige.
"""

from __future__ import annotations

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine, select
from sqlmodel.pool import StaticPool

from freela.api import routes
from freela.db.models import Lead, Platform, PortfolioItem
from freela.db.session import _seed_platforms, get_session
from freela.services import leads as leads_service
from freela.services.ai import BriefingAnalysis, _so_do_catalogo, _system_blocks
from freela.services.anexos import group_by_suffix, suffix_of

REAIS = {
    "123_conversas_APP.mp4": "APP",
    "Agenda360_SAAS_CAPTURAS.mp4": "SAAS_CAPTURAS",
    "Anclinic_VIDEO.mp4": "VIDEO",
    "CloseCare_SAAS.mp4": "SAAS",
    "CoinOTC_SAAS.mp4": "SAAS",
    "ControleFácil_CAPTURAS.mp4": "CAPTURAS",
    "Dra_Juliana_REELS.mp4": "REELS",
    "G3_automation_MOTION.mp4": "MOTION",
    "Goodstorage_MOTION.mp4": "MOTION",
    "HupData_ANIMAÇÂO.mp4": "ANIMAÇÂO",
    "Integra_mais_ANIMAÇÂO.mp4": "ANIMAÇÂO",
    "Leadzen_CAPTURAS.mp4": "CAPTURAS",
    "Lívia_REELS.mp4": "REELS",
    "Mindsight_SAAS.mp4": "SAAS",
    "NVS_SAAS.mp4": "SAAS",
    "NextLevel_SAAS.mp4": "SAAS",
    "Odysser_REEL.mp4": "REEL",
    "Omnidesk_SAAS.mp4": "SAAS",
    "OpenBanking_BASICO.mp4": "BASICO",
    "Produção_VIDEO.mp4": "VIDEO",
    "SerTrading_MOTION.mp4": "MOTION",
    "Tomas_REELS.mp4": "REELS",
    "TrackerBR_MOTION.mp4": "MOTION",
    "Vendi_SAAS.mp4": "SAAS",
    "Vendox_SAAS_CAPTURAS.mp4": "SAAS_CAPTURAS",
    "Vila11_MOTION.mp4": "MOTION",
    "Wellness_VIDEO.mp4": "VIDEO",
    "ai_quiz_ANIMAÇÂO.mp4": "ANIMAÇÂO",
    "comunidade_milhas_VIDEO.mp4": "VIDEO",
    "fleetsIOR_BASICO.mp4": "BASICO",
    "makaya1_ANIMAÇÂO.mp4": "ANIMAÇÂO",
    "samme_BASICO.mp4": "BASICO",
    "wander_joy_APP.mp4": "APP",
}


class TestSufixo:
    @pytest.mark.parametrize(("nome", "esperado"), list(REAIS.items()))
    def test_os_33_nomes_reais(self, nome, esperado):
        assert suffix_of(nome) == esperado

    def test_cliente_todo_em_maiusculas_nao_entra(self):
        """`NVS` é maiúsculo, mas é o cliente: o primeiro token nunca é sufixo."""
        assert suffix_of("NVS_SAAS.mp4") == "SAAS"
        assert suffix_of("NVS.mp4") == ""

    def test_sem_sufixo(self):
        assert suffix_of("demo final.mp4") == ""
        assert suffix_of("cliente_versao2.mp4") == ""

    def test_sem_extensao_e_espacos(self):
        assert suffix_of("  Vendi_SAAS  ") == "SAAS"

    def test_grupos_com_as_contagens_reais(self):
        grupos = group_by_suffix(list(REAIS))
        assert {k: len(v) for k, v in grupos.items()} == {
            "APP": 2, "SAAS_CAPTURAS": 2, "VIDEO": 4, "SAAS": 7, "CAPTURAS": 2,
            "REELS": 3, "MOTION": 5, "ANIMAÇÂO": 4, "REEL": 1, "BASICO": 3,
        }


@pytest.fixture
def session():
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        _seed_platforms(s)
        s.commit()
        workana = s.exec(select(Platform).where(Platform.name == "workana")).one()
        for nome in REAIS:
            s.add(PortfolioItem(label=nome, kind="attachment", external_ref=nome,
                                platform_id=workana.id, tags=["tag-" + suffix_of(nome)]))
        s.commit()
        yield s


def _anexos(session):
    return session.exec(select(PortfolioItem).where(PortfolioItem.kind == "attachment")).all()


class TestIA:
    def test_o_prompt_lista_grupos(self, session):
        texto = _system_blocks(session, "workana")[0]["text"]
        assert "GRUPOS DE ANEXOS" in texto
        assert "sufixo=SAAS · 7 arquivo(s) · [tag-SAAS]" in texto
        assert "sufixo=SAAS_CAPTURAS · 2 arquivo(s)" in texto

    def test_o_grupo_escolhido_vira_os_arquivos_dele(self, session):
        analise = BriefingAnalysis(
            service_type="x", budget_realism="realista",
            suggested_attachment_suffix="SAAS_CAPTURAS",
        )
        _so_do_catalogo(analise, [], _anexos(session))
        assert analise.suggested_attachment_names == [
            "Agenda360_SAAS_CAPTURAS.mp4", "Vendox_SAAS_CAPTURAS.mp4",
        ]

    def test_grupo_que_nao_existe_vira_nenhum_anexo(self, session):
        """Nem um grupo "parecido": SAAS_CAPTURA (sem S) não é SAAS_CAPTURAS."""
        analise = BriefingAnalysis(
            service_type="x", budget_realism="realista",
            suggested_attachment_suffix="SAAS_CAPTURA",
        )
        _so_do_catalogo(analise, [], _anexos(session))
        assert analise.suggested_attachment_suffix == ""
        assert analise.suggested_attachment_names == []

    def test_sufixo_em_lista_e_normalizado(self):
        """O modelo às vezes devolve `["SAAS"]` mesmo com o schema pedindo texto."""
        analise = BriefingAnalysis.model_validate(
            {"service_type": "x", "budget_realism": "realista",
             "suggested_attachment_suffix": ["SAAS", "MOTION"]}
        )
        assert analise.suggested_attachment_suffix == "SAAS"

    def test_nomes_soltos_do_modelo_nao_passam(self, session):
        """Só o GRUPO manda: nomes que o modelo devolva por conta própria são
        substituídos pelos do grupo."""
        analise = BriefingAnalysis(
            service_type="x", budget_realism="realista",
            suggested_attachment_suffix="APP",
            suggested_attachment_names=["Vendi_SAAS.mp4"],
        )
        _so_do_catalogo(analise, [], _anexos(session))
        assert analise.suggested_attachment_names == [
            "123_conversas_APP.mp4", "wander_joy_APP.mp4",
        ]


class _AdapterFalso:
    def __init__(self):
        self.urls: list[str] = []

    async def list_attachments(self, url):
        self.urls.append(url)
        return list(REAIS)


class _NavegadorLigado:
    is_running = True


class TestRota:
    @pytest.fixture
    def client(self, session, monkeypatch):
        # Só o router: o `lifespan` do app real abre o banco de PRODUÇÃO.
        app = FastAPI()
        app.include_router(routes.router)
        app.dependency_overrides[get_session] = lambda: session
        monkeypatch.setattr(routes, "browser", _NavegadorLigado())
        falso = _AdapterFalso()
        monkeypatch.setitem(leads_service.ADAPTERS, "workana", falso)
        return TestClient(app), falso

    def test_lista_com_sufixo(self, client):
        dados = client[0].get("/attachments").json()
        por_nome = {d["filename"]: d["suffix"] for d in dados}
        assert por_nome["NVS_SAAS.mp4"] == "SAAS"
        assert por_nome["Dra_Juliana_REELS.mp4"] == "REELS"

    def test_sincroniza_pelo_formulario_da_workana(self, session, client):
        """O lead mais recente é do CONTRA. Antes da correção era a URL dele que
        ia para o adapter da Workana."""
        ids = {p.name: p.id for p in session.exec(select(Platform)).all()}
        from datetime import datetime, timedelta

        agora = datetime.now()
        session.add(Lead(platform_id=ids["workana"], external_id="w", title="w",
                         url="https://www.workana.com/job/w",
                         first_seen_at=agora - timedelta(hours=1)))
        session.add(Lead(platform_id=ids["contra"], external_id="c", title="c",
                         url="https://contra.com/opportunity/c", first_seen_at=agora))
        session.commit()

        resposta = client[0].post("/attachments/sync")
        assert resposta.status_code == 200, resposta.text
        assert client[1].urls == ["https://www.workana.com/job/w"]

    def test_sem_lead_da_workana_explica(self, session, client):
        ids = {p.name: p.id for p in session.exec(select(Platform)).all()}
        session.add(Lead(platform_id=ids["contra"], external_id="c", title="c",
                         url="https://contra.com/opportunity/c"))
        session.commit()
        resposta = client[0].post("/attachments/sync")
        assert resposta.status_code == 400
        assert "Workana" in resposta.json()["detail"]
        assert client[1].urls == []
