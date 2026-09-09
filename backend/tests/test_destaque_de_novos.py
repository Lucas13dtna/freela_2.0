"""O destaque de "novos desta varredura" na lista de leads.

Pedido do Lucas em 09/09/2026: uma notificação por plataforma, e os projetos
novos aparecendo no topo com um leve destaque — que some na varredura seguinte,
quando eles se dispersam pela ordem de pontuação normal.

A regra que decide o desenho: o destaque significa **"novo desde a última vez
que você olhou"**, e não "novo algum dia". Por isso cada varredura LIMPA a marca
de todos os leads daquela plataforma antes de marcar os seus — sem isso a marca
seria acumulativa, a lista inteira acabaria destacada, e um destaque que vale
para tudo não destaca nada.

Podia ser derivado de `first_seen_at >= início do último ciclo`, mas isso
exigiria guardar esse instante em algum lugar e mantê-lo em sincronia com a
varredura. Uma coluna que a própria varredura escreve não pode dessincronizar.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela import config
from freela.db.models import Lead, LeadStatus, Platform
from freela.db.session import set_setting
from freela.platforms.base import LeadRaw, SearchFilters
from freela.services import leads as leads_service


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.add(Platform(id=2, name="upwork", currency="USD"))
        for chave, valor in config.DEFAULT_SETTINGS.items():
            set_setting(s, chave, valor)
        s.commit()
        yield s


def raw(ext: str, titulo: str = "", score_alto: bool = False) -> LeadRaw:
    return LeadRaw(
        external_id=ext,
        title=titulo or f"Projeto {ext}",
        url=f"https://exemplo/{ext}",
        description=(
            "video explicativo animado para empresa de software saas"
            if score_alto
            else "edicao simples de reels"
        ),
    )


async def varrer(session, platform: str, raws: list[LeadRaw], monkeypatch):
    """Roda `search_and_store` com uma listagem falsa, sem navegador."""

    class FonteFalsa:
        uses_browser = False
        max_search_pages = 1

        async def search(self, filters):
            return raws

    monkeypatch.setattr(leads_service, "get_source", lambda _p: FonteFalsa())
    monkeypatch.setattr(leads_service, "get_adapter", lambda _p: FonteFalsa())
    return await leads_service.search_and_store(session, platform, SearchFilters())


class TestAMarca:
    async def test_os_novos_nascem_marcados(self, session, monkeypatch):
        await varrer(session, "workana", [raw("a"), raw("b")], monkeypatch)
        marcados = session.exec(
            select(Lead).where(Lead.is_new_batch == True)  # noqa: E712
        ).all()
        assert {m.external_id for m in marcados} == {"a", "b"}

    async def test_a_varredura_seguinte_limpa_os_anteriores(self, session, monkeypatch):
        """O ponto do pedido: os destaques atuais somem no próximo ciclo."""
        await varrer(session, "workana", [raw("a")], monkeypatch)
        await varrer(session, "workana", [raw("a"), raw("b")], monkeypatch)

        por_id = {
            item.external_id: item.is_new_batch
            for item in session.exec(select(Lead)).all()
        }
        assert por_id["a"] is False, "o destaque velho sobreviveu"
        assert por_id["b"] is True

    async def test_reaparecer_nao_remarca(self, session, monkeypatch):
        """"Novo" é apareceu pela primeira vez, não "veio nesta varredura" — a
        listagem traz os mesmos projetos a cada ciclo."""
        await varrer(session, "workana", [raw("a")], monkeypatch)
        await varrer(session, "workana", [raw("a")], monkeypatch)

        item = session.exec(select(Lead).where(Lead.external_id == "a")).one()
        assert item.is_new_batch is False

    async def test_uma_plataforma_nao_limpa_a_outra(self, session, monkeypatch):
        """Varrer a Workana não pode apagar o destaque da Upwork: são listas
        separadas, e você pode não ter olhado a outra ainda."""
        await varrer(session, "upwork", [raw("u1")], monkeypatch)
        await varrer(session, "workana", [raw("w1")], monkeypatch)

        upwork = session.exec(select(Lead).where(Lead.external_id == "u1")).one()
        assert upwork.is_new_batch is True


class TestAOrdem:
    async def test_os_novos_vem_primeiro_mesmo_com_score_menor(
        self, session, monkeypatch
    ):
        """Sem isto, um lead novo com score baixo nasceria no meio da lista e
        você só o veria rolando — o destaque diria "olhe para mim" num lugar
        onde ninguém olha."""
        await varrer(session, "workana", [raw("velho", score_alto=True)], monkeypatch)
        await varrer(
            session,
            "workana",
            [raw("velho", score_alto=True), raw("novo")],
            monkeypatch,
        )

        visiveis = leads_service.visible_leads(session)
        assert visiveis[0].external_id == "novo"
        assert visiveis[0].score < visiveis[1].score, "o teste não provaria nada"

    async def test_entre_os_novos_o_score_manda(self, session, monkeypatch):
        await varrer(
            session,
            "workana",
            [raw("fraco"), raw("forte", score_alto=True)],
            monkeypatch,
        )
        visiveis = leads_service.visible_leads(session)
        assert visiveis[0].external_id == "forte"

    async def test_dispensado_nao_aparece_mesmo_marcado(self, session, monkeypatch):
        """O destaque é da LISTA, e a lista já não mostra dispensados."""
        await varrer(session, "workana", [raw("a")], monkeypatch)
        item = session.exec(select(Lead).where(Lead.external_id == "a")).one()
        item.status = LeadStatus.DISMISSED
        session.add(item)
        session.commit()

        assert leads_service.visible_leads(session) == []
