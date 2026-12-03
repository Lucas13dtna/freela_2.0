"""Ajustes que valem diferente por plataforma.

A garantia que estes testes existem para dar não é "o override funciona" — é que
**introduzir o mecanismo não mudou nada para a Workana**. Ela não tem override
nenhum, então todo valor efetivo dela tem que continuar sendo exatamente o
global que já estava no banco. Se isso quebrar, uma instalação existente muda de
comportamento numa refatoração que prometia não mudar nada.

Escolhido um dicionário aninhado (`platform_settings`) em vez de chaves
prefixadas (`upwork_queue_max_per_day`) porque `PATCH /settings` valida contra
`DEFAULT_SETTINGS`: com prefixos, cada plataforma nova multiplicaria as chaves.
O custo dessa escolha é que a validação de topo não enxerga o miolo — e é por
isso que há testes de validação aqui.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.session import (
    clear_platform_setting,
    get_platform_setting,
    get_setting,
    set_platform_setting,
    set_setting,
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


class TestInvarianteDaLista:
    def test_toda_chave_sobrescrivivel_existe(self):
        """Uma sobrescrevível inexistente teria fallback para None em silêncio."""
        faltando = config.PLATFORM_OVERRIDABLE - set(config.DEFAULT_SETTINGS)
        assert not faltando, f"não existem em DEFAULT_SETTINGS: {sorted(faltando)}"

    def test_segredos_nao_sao_sobrescriviveis(self):
        """A chave da Anthropic não tem por que variar entre plataformas."""
        assert "ai_api_key" not in config.PLATFORM_OVERRIDABLE
        assert "metrics_api_key" not in config.PLATFORM_OVERRIDABLE


#: As sobrescreviveis que ainda herdam o global. Os interruptores sairam desta
#: lista em 08/09/2026, e a ausencia deles aqui e a mudanca: para eles nao ha
#: global, e nao ter override significa desligado. Ver `TestInterruptoresNaoHerdam`.
HERDAM = sorted(config.PLATFORM_OVERRIDABLE - config.PLATFORM_EXCLUSIVE)


class TestNaoRegressaoDaWorkana:
    """O ponto inteiro da escolha de desenho."""

    @pytest.mark.parametrize("key", HERDAM)
    def test_sem_override_o_valor_e_o_global(self, session, key):
        assert get_platform_setting(session, "workana", key) == get_setting(session, key)

    @pytest.mark.parametrize("key", HERDAM)
    def test_override_de_outra_plataforma_nao_afeta_a_workana(self, session, key):
        set_platform_setting(session, "upwork", key, "VALOR_DA_UPWORK")
        assert get_platform_setting(session, "workana", key) == get_setting(session, key)

    def test_valor_ajustado_pelo_lucas_continua_valendo(self, session):
        """O banco é a fonte da verdade, não o default do config."""
        set_setting(session, "queue_max_per_day", 42)
        assert get_platform_setting(session, "workana", "queue_max_per_day") == 42


class TestOverride:
    def test_le_o_override_quando_existe(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        assert get_platform_setting(session, "upwork", "queue_max_per_day") == 2

    def test_cai_no_global_quando_nao_existe(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        assert get_platform_setting(session, "upwork", "search_pages") == get_setting(
            session, "search_pages"
        )

    def test_plataformas_nao_se_misturam(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        set_platform_setting(session, "workana", "queue_max_per_day", 15)
        assert get_platform_setting(session, "upwork", "queue_max_per_day") == 2
        assert get_platform_setting(session, "workana", "queue_max_per_day") == 15

    def test_dois_overrides_na_mesma_plataforma_convivem(self, session):
        """O caso que a reatribuição do dict inteiro protege."""
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        set_platform_setting(session, "upwork", "search_pages", 1)
        assert get_platform_setting(session, "upwork", "queue_max_per_day") == 2
        assert get_platform_setting(session, "upwork", "search_pages") == 1

    def test_override_persiste_numa_sessao_nova(self, session):
        """Mutação de dict aninhado num campo JSON não é detectada pelo ORM."""
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        session.commit()
        session.expire_all()
        assert get_platform_setting(session, "upwork", "queue_max_per_day") == 2

    def test_chave_nao_sobrescrivivel_e_recusada(self, session):
        with pytest.raises(ValueError):
            set_platform_setting(session, "upwork", "ai_api_key", "sk-xxx")

    def test_chave_nao_sobrescrivivel_ignora_override_plantado(self, session):
        """Mesmo gravado à força, um override fora da lista não é lido."""
        set_setting(session, "platform_settings", {"upwork": {"ai_api_key": "sk-xxx"}})
        assert get_platform_setting(session, "upwork", "ai_api_key") == get_setting(
            session, "ai_api_key"
        )


class TestLimpar:
    def test_limpar_devolve_a_heranca(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        clear_platform_setting(session, "upwork", "queue_max_per_day")
        assert get_platform_setting(session, "upwork", "queue_max_per_day") == get_setting(
            session, "queue_max_per_day"
        )

    def test_limpar_nao_derruba_os_outros(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        set_platform_setting(session, "upwork", "search_pages", 1)
        clear_platform_setting(session, "upwork", "queue_max_per_day")
        assert get_platform_setting(session, "upwork", "search_pages") == 1

    def test_limpar_o_que_nao_existe_e_inofensivo(self, session):
        clear_platform_setting(session, "upwork", "queue_max_per_day")
        assert get_setting(session, "platform_settings") in ({}, None)


class TestValidacaoDaRota:
    """`PATCH /settings` precisa recusar o MIOLO, não só a chave de topo.

    App montado à mão, só com o router: o `lifespan` do app real chama
    `init_db()`, que abriria o banco de PRODUÇÃO no meio dos testes.
    `StaticPool` porque um SQLite em memória dá um banco novo por conexão — sem
    ele, a tabela criada aqui não existe para a sessão da rota.
    """

    @pytest.fixture
    def client(self):
        from fastapi import FastAPI
        from fastapi.testclient import TestClient
        from sqlalchemy.pool import StaticPool

        from freela.api.routes import router
        from freela.db.session import get_session

        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(engine)

        app = FastAPI()
        app.include_router(router)

        def _sessao():
            with Session(engine) as s:
                yield s

        app.dependency_overrides[get_session] = _sessao
        return TestClient(app)

    def _patch(self, client, valores):
        return client.patch("/settings", json={"values": valores})

    @pytest.fixture
    def janela(self, monkeypatch) -> list[bool]:
        """O que chegou ao navegador, sem subir navegador nenhum."""
        from freela.browser import browser

        pedidos: list[bool] = []

        async def _falso(offscreen: bool) -> None:
            pedidos.append(offscreen)

        monkeypatch.setattr(browser, "set_offscreen", _falso)
        return pedidos

    def test_salvar_nos_ajustes_aplica_na_janela_aberta(self, client, janela):
        """Sem isto o interruptor gravava e o Chrome aberto continuava igual."""
        assert self._patch(client, {"browser_offscreen": True}).status_code == 200
        assert janela == [True]

    def test_salvar_outro_ajuste_nao_mexe_na_janela(self, client, janela):
        assert self._patch(client, {"search_pages": 2}).status_code == 200
        assert janela == []

    def test_botao_da_tela_de_leads_tambem_grava_o_ajuste(self, client, janela):
        """São o mesmo interruptor: os dois não podem discordar."""
        client.post("/browser/offscreen", params={"offscreen": True})

        assert janela == [True]
        assert client.get("/settings").json()["values"]["browser_offscreen"] is True

    def test_chave_de_topo_desconhecida_e_400(self, client):
        assert self._patch(client, {"nao_existe": 1}).status_code == 400

    def test_override_nao_sobrescrivivel_e_400(self, client):
        r = self._patch(client, {"platform_settings": {"upwork": {"ai_api_key": "x"}}})
        assert r.status_code == 400
        assert "ai_api_key" in r.text

    def test_override_valido_passa(self, client):
        r = self._patch(
            client, {"platform_settings": {"upwork": {"queue_max_per_day": 2}}}
        )
        assert r.status_code == 200
        assert r.json()["values"]["platform_settings"] == {
            "upwork": {"queue_max_per_day": 2}
        }

    def test_valor_da_plataforma_precisa_ser_objeto(self, client):
        assert self._patch(client, {"platform_settings": {"upwork": 5}}).status_code == 400

    def test_platform_settings_vazio_e_aceito(self, client):
        """Limpar todos os overrides é uma operação legítima."""
        assert self._patch(client, {"platform_settings": {}}).status_code == 200


class TestInterruptoresNaoHerdam:
    """Ligar o app numa plataforma não pode ligá-lo em outra.

    O bug, medido em 08/09/2026: o Lucas ligou o preparo automático na aba da
    Workana. A aba gravava na chave GLOBAL — o que era coerente com o desenho,
    já que "o global é o default e a Workana não tem override" — e o global
    valia para toda plataforma sem override. A Upwork não tinha. O preparo
    automático passou a valer nela, onde cada proposta custa 9 connects de um
    saldo de 32.

    A correção não foi semear um override na Upwork (o que consertaria UMA
    plataforma, até a próxima nascer): foi tirar o global do caminho para os
    dois interruptores. Sem override, agora, é desligado.
    """

    def test_o_global_nao_liga_a_upwork(self, session):
        for chave in config.PLATFORM_EXCLUSIVE:
            set_setting(session, chave, True)
        session.commit()
        for chave in config.PLATFORM_EXCLUSIVE:
            assert get_platform_setting(session, "upwork", chave) is None, chave

    def test_ligar_uma_nao_liga_a_outra(self, session):
        for chave in config.PLATFORM_EXCLUSIVE:
            set_platform_setting(session, "workana", chave, True)
        session.commit()
        for chave in config.PLATFORM_EXCLUSIVE:
            assert get_platform_setting(session, "workana", chave) is True
            assert not get_platform_setting(session, "upwork", chave)

    def test_desligar_uma_nao_desliga_a_outra(self, session):
        """O inverso importa igual: as duas decisões são independentes."""
        set_platform_setting(session, "workana", "polling_enabled", True)
        set_platform_setting(session, "upwork", "polling_enabled", True)
        set_platform_setting(session, "workana", "polling_enabled", False)
        session.commit()
        assert get_platform_setting(session, "upwork", "polling_enabled") is True

    def test_os_portoes_ao_redor_continuam_herdando(self, session):
        """A regra vale só para o interruptor.

        Um intervalo herdar o global não faz o app agir — ele só é lido depois
        que o interruptor daquela plataforma já está ligado. Estender a regra a
        tudo obrigaria a reconfigurar cada número por plataforma para um ganho
        que não existe.
        """
        set_setting(session, "polling_interval_minutes", 22)
        session.commit()
        assert get_platform_setting(session, "upwork", "polling_interval_minutes") == 22

    def test_exclusivas_sao_sobrescreviveis(self):
        """Senão `set_platform_setting` as recusaria e não haveria como ligar
        nenhuma delas em lugar nenhum."""
        assert config.PLATFORM_EXCLUSIVE <= config.PLATFORM_OVERRIDABLE
