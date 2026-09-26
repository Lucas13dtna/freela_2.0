"""O poller: varrer sozinho sem virar um relógio nem um spam.

Três coisas se testam aqui, e todas são sobre CONTENÇÃO, não sobre buscar:

1. **Ritmo sorteado, com piso.** Um poll a cada 10,00 minutos cravados é um
   relógio, e nenhum disfarce de navegador sobrevive a um relógio. O piso
   absoluto existe porque um campo mal preenchido nos Ajustes não pode virar
   uma varredura por segundo.
2. **Aviso uma vez por lead.** O critério é "apareceu NESTE ciclo", e não
   "está acima do limiar" — com o segundo, todo lead bom renotificaria a cada
   15 minutos até você agir, e uma notificação que repete é uma que se desliga.
3. **Nunca espera na fila do navegador.** Um ciclo que espera atrás de um envio
   chega com dados velhos de qualquer jeito.

Nada aqui sobe navegador nem faz rede: o que se exercita é a máquina de estados.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.models import Lead, LeadStatus, Platform
from freela.db.session import set_platform_setting, set_setting
from freela.services import poller as mod
from freela.services.poller import (
    PISO_ABSOLUTO_SEGUNDOS,
    LeadPoller,
    PollerSupervisor,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL", active=True))
        for chave, valor in config.DEFAULT_SETTINGS.items():
            set_setting(s, chave, valor)
        s.commit()
        yield s


@pytest.fixture
def poller() -> LeadPoller:
    return LeadPoller("workana")


def _lead(session, *, score=90, visto=None, titulo=None) -> Lead:
    item = Lead(
        platform_id=1,
        external_id=titulo or f"ext-{score}-{datetime.now().timestamp()}",
        title=titulo or f"Projeto {score}",
        score=score,
        status=LeadStatus.NEW,
        first_seen_at=visto or datetime.now(),
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


class TestRitmo:
    def test_nunca_e_o_mesmo_intervalo_duas_vezes(self, session, poller):
        """Um evento perfeitamente periódico é a assinatura, não o volume."""
        amostras = {round(poller._intervalo(session), 4) for _ in range(20)}
        assert len(amostras) > 15, "o intervalo está praticamente fixo"

    def test_gira_em_torno_do_configurado(self, session, poller):
        set_platform_setting(session, "workana", "polling_interval_minutes", 20)
        session.commit()
        amostras = [poller._intervalo(session) for _ in range(50)]
        assert 20 * 60 * 0.7 <= min(amostras)
        assert max(amostras) <= 20 * 60 * 1.3

    def test_respeita_o_piso_absoluto(self, session, poller):
        """Um ajuste absurdo não pode virar varredura por segundo."""
        set_platform_setting(session, "workana", "polling_interval_minutes", 0)
        session.commit()
        assert min(poller._intervalo(session) for _ in range(20)) >= PISO_ABSOLUTO_SEGUNDOS


class TestJanelaHoraria:
    def test_sem_janela_roda_o_dia_todo(self, session, poller):
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 3, 0)) is True

    def test_dentro_da_janela_diurna(self, session, poller):
        set_platform_setting(session, "workana", "poll_hour_start", 8)
        set_platform_setting(session, "workana", "poll_hour_end", 20)
        session.commit()
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 12, 0)) is True

    def test_fora_da_janela_diurna(self, session, poller):
        set_platform_setting(session, "workana", "poll_hour_start", 8)
        set_platform_setting(session, "workana", "poll_hour_end", 20)
        session.commit()
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 3, 0)) is False

    def test_janela_que_atravessa_a_meia_noite(self, session, poller):
        set_platform_setting(session, "workana", "poll_hour_start", 22)
        set_platform_setting(session, "workana", "poll_hour_end", 6)
        session.commit()
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 23, 0)) is True
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 2, 0)) is True
        assert poller._dentro_da_janela(session, datetime(2026, 9, 7, 12, 0)) is False


class TestAvisoDeLeadQuente:
    async def test_avisa_o_que_apareceu_neste_ciclo(self, session, poller):
        inicio = datetime.now() - timedelta(seconds=1)
        _lead(session, score=90)
        assert await poller._avisar_quentes(session, desde=inicio) == 1

    async def test_nao_avisa_de_novo_no_ciclo_seguinte(self, session, poller):
        """O teste que justifica o critério.

        Com "status == NEW" em vez de "apareceu agora", este lead voltaria a
        notificar a cada 15 minutos até o Lucas agir.
        """
        _lead(session, score=90)
        proximo_ciclo = datetime.now() + timedelta(seconds=1)
        assert await poller._avisar_quentes(session, desde=proximo_ciclo) == 0

    async def test_ignora_o_que_esta_abaixo_do_limiar(self, session, poller):
        set_platform_setting(session, "workana", "notify_min_score", 80)
        session.commit()
        inicio = datetime.now() - timedelta(seconds=1)
        _lead(session, score=50)
        assert await poller._avisar_quentes(session, desde=inicio) == 0

    async def test_ignora_lead_dispensado(self, session, poller):
        inicio = datetime.now() - timedelta(seconds=1)
        item = _lead(session, score=95)
        item.status = LeadStatus.DISMISSED
        session.add(item)
        session.commit()
        assert await poller._avisar_quentes(session, desde=inicio) == 0

    async def test_uma_notificacao_so_para_muitos_leads(self, session, poller, monkeypatch):
        """Oito leads quentes viram UM aviso, não oito.

        Cinco notificações seguidas não são cinco avisos: são um aviso e quatro
        interrupções — e a reação a isso é desligar a notificação inteira, que
        custa justamente os leads que ela existia para não deixar passar.
        """
        avisos = []

        async def espiao(**kw):
            avisos.append(kw)

        monkeypatch.setattr(mod.bus, "hot_leads", espiao)

        inicio = datetime.now() - timedelta(seconds=1)
        for i in range(8):
            _lead(session, score=90, titulo=f"projeto-{i}")

        assert await poller._avisar_quentes(session, desde=inicio) == 8
        assert len(avisos) == 1
        assert avisos[0]["count"] == 8
        assert avisos[0]["platform"] == "workana"

    async def test_o_aviso_leva_o_melhor_lead(self, session, poller, monkeypatch):
        """"3 projetos novos" não decide nada; "o melhor com 92" decide se você
        larga o que está fazendo."""
        avisos = []

        async def espiao(**kw):
            avisos.append(kw)

        monkeypatch.setattr(mod.bus, "hot_leads", espiao)

        inicio = datetime.now() - timedelta(seconds=1)
        _lead(session, score=80, titulo="o mediano")
        _lead(session, score=92, titulo="o melhor")

        await poller._avisar_quentes(session, desde=inicio)
        assert avisos[0]["best_score"] == 92
        assert avisos[0]["best_title"] == "o melhor"

    async def test_sem_leads_quentes_nao_avisa(self, session, poller, monkeypatch):
        """Um aviso de "zero projetos novos" a cada quinze minutos é ruído."""
        avisos = []

        async def espiao(**kw):
            avisos.append(kw)

        monkeypatch.setattr(mod.bus, "hot_leads", espiao)
        assert await poller._avisar_quentes(session, desde=datetime.now()) == 0
        assert avisos == []


class TestParada:
    async def test_acorda_na_hora_quando_mandam_parar(self, poller):
        """Sem isto, fechar o app esperaria o ciclo inteiro."""
        poller._stop.clear()

        async def parar():
            await asyncio.sleep(0.01)
            poller.stop()

        asyncio.create_task(parar())
        await asyncio.wait_for(poller._sleep_interruptivel(30), timeout=2)

    async def test_dorme_o_tempo_pedido_quando_ninguem_para(self, poller):
        poller._stop.clear()
        inicio = asyncio.get_event_loop().time()
        await poller._sleep_interruptivel(0.05)
        assert asyncio.get_event_loop().time() - inicio >= 0.04


class TestSupervisor:
    def test_nao_liga_nada_com_polling_desligado(self, session):
        sup = PollerSupervisor()
        sup.reconcile(session)
        assert sup.running() == {}

    async def test_liga_quando_habilitado(self, session):
        set_platform_setting(session, "workana", "polling_enabled", True)
        session.commit()
        sup = PollerSupervisor()
        sup.reconcile(session)
        assert sup.running().get("workana") is True
        await sup.stop_all()

    async def test_e_idempotente(self, session):
        """`reconcile` roda no start, ao salvar ajustes e ao liberar o bloqueio.
        Chamá-lo duas vezes não pode criar dois pollers da mesma plataforma."""
        set_platform_setting(session, "workana", "polling_enabled", True)
        session.commit()
        sup = PollerSupervisor()
        sup.reconcile(session)
        primeiro = sup._pollers["workana"]
        sup.reconcile(session)
        assert sup._pollers["workana"] is primeiro
        await sup.stop_all()

    async def test_desliga_quando_o_ajuste_muda(self, session):
        set_platform_setting(session, "workana", "polling_enabled", True)
        session.commit()
        sup = PollerSupervisor()
        sup.reconcile(session)

        set_platform_setting(session, "workana", "polling_enabled", False)
        session.commit()
        sup.reconcile(session)
        assert sup._pollers["workana"]._stop.is_set()
        await sup.stop_all()

    def test_ignora_plataforma_inativa(self, session):
        session.add(Platform(id=2, name="contra", active=False))
        set_platform_setting(session, "contra", "polling_enabled", True)
        session.commit()
        sup = PollerSupervisor()
        sup.reconcile(session)
        assert "contra" not in sup.running()

    async def test_ignora_plataforma_sem_adapter(self, session):
        """`direct` é RÓTULO do financeiro, não plataforma automatizada — e
        `99freelas` faz o papel de uma plataforma que ainda não ganhou adapter.
        (Até 24/09/2026 este papel era do `contra`, que ganhou o dele.)

        Encontrado num teste ao vivo (07/09/2026): ligar `polling_enabled` no
        global subia um poller para cada linha ativa de `platforms`, e as sem
        adapter morriam a cada ciclo em `LookupError`. O teste anterior tinha
        uma plataforma só e não pegava.

        A herança do global que causava aquilo não existe mais — `polling_enabled`
        está em `PLATFORM_EXCLUSIVE` desde 08/09/2026 —, mas a guarda continua
        valendo: um override gravado à mão numa linha sem adapter não pode
        derrubar o ciclo.
        """
        session.add(Platform(id=2, name="99freelas", active=True))
        session.add(Platform(id=3, name="direct", active=True))
        set_platform_setting(session, "workana", "polling_enabled", True)
        set_platform_setting(session, "99freelas", "polling_enabled", True)
        session.commit()

        sup = PollerSupervisor()
        sup.reconcile(session)
        assert sup.running() == {"workana": True}
        await sup.stop_all()

    async def test_o_global_nao_liga_plataforma_nenhuma(self, session):
        """A regressão de 08/09/2026, do lado do poller.

        O card de Ajustes gravava `polling_enabled` no global, e o global valia
        para toda plataforma sem override: ligar a busca da Workana subia um
        poller da Upwork junto, com uma janela do Chrome que ninguém pediu.
        """
        session.add(Platform(id=2, name="upwork", active=True))
        set_setting(session, "polling_enabled", True)
        session.commit()

        sup = PollerSupervisor()
        sup.reconcile(session)
        assert sup.running() == {}
        await sup.stop_all()


class TestAtualizacaoDaTela:
    """A lista na tela tem que se atualizar sozinha quando o ciclo completa.

    Regressão real (07/09/2026): a emissão estava sob `if novos or preparadas`,
    onde `novos` conta só os leads ACIMA de `notify_min_score`. Duas perguntas
    diferentes tinham virado uma: "apareceu algo digno de AVISO?" e "a LISTA
    mudou?". Um projeto novo com score abaixo do limiar não emitia nada, e a
    tela ficava velha até o Lucas trocar de aba.

    O ciclo roda com o navegador e a busca substituídos: o que se verifica é
    quem AVISA, não quem raspa.
    """

    @pytest.fixture
    def espiao(self, monkeypatch, session):
        """Captura o que o ciclo emite, sem tocar em navegador nem em rede."""
        from freela.api.events import bus
        from freela.services import leads as leads_service
        from freela.services import poller as mod

        emitidos: list[str] = []

        async def _emit(evento, **_):
            emitidos.append(evento)

        async def _nada(*a, **k):
            return None

        async def _busca(*a, **k):
            return [], 0

        monkeypatch.setattr(bus, "emit", _emit)
        monkeypatch.setattr(bus, "log", _nada)
        monkeypatch.setattr(mod.browser, "ensure_started", _nada)
        monkeypatch.setattr(leads_service, "search_and_store", _busca)
        # O ciclo abre as suas próprias sessões; aponta para o mesmo banco.
        monkeypatch.setattr(mod, "get_engine", lambda: session.get_bind())
        return emitidos

    async def test_avisa_a_tela_mesmo_sem_lead_quente(self, poller, espiao):
        """O caso exato do bug: nada acima do limiar, e a lista mudou assim mesmo."""
        await poller._tick()
        assert "leads_changed" in espiao

    async def test_nao_mexe_na_fila(self, poller, espiao):
        """O poller ACHA; quem enfileira é você.

        Já houve aqui um preparo automático que emitia `queue_changed` ao fim do
        ciclo. Ele saiu em 08/09/2026, e o teste fica: a separação entre "a
        listagem mudou" e "a fila mudou" é o que impede o ciclo de recarregar
        quatro providers a cada quinze minutos sem motivo.
        """
        await poller._tick()
        assert "queue_changed" not in espiao
