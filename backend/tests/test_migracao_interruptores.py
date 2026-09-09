"""A mudança do interruptor de global para por-plataforma.

`polling_enabled` deixou de herdar o global em 08/09/2026, porque herdar era o
bug: ligar a busca automática na aba da Workana a ligava na Upwork junto,
abrindo uma janela do Chrome que ninguém tinha pedido. (`auto_enqueue_enabled`
estava na mesma situação e saiu junto com o preparo automático, horas depois.)

Tirar o global do caminho, sozinho, DESLIGARIA o que o Lucas já tinha ligado —
e sem aviso, no próximo start. A migração existe para que a correção não cobre
esse preço: o que estava ligado no global passa a estar ligado na Workana, que
é onde ele sempre esteve de fato.

Por que só a Workana: quando esses globais foram gravados, ela era a única
plataforma automatizada. Estendê-los à Upwork seria confirmar o engano que a
mudança desfaz.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.session import (
    _migrate_interruptores_por_plataforma,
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


class TestPreservaOQueEstavaLigado:
    def test_o_global_ligado_vira_override_da_workana(self, session):
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)

        assert get_platform_setting(session, "workana", "polling_enabled") is True

    def test_a_upwork_nao_herda_o_que_ele_nunca_ligou(self, session):
        """O bug, no exato instante em que ele seria consertado."""
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)

        assert not get_platform_setting(session, "upwork", "polling_enabled")

    def test_desligado_continua_desligado(self, session):
        _migrate_interruptores_por_plataforma(session)
        assert not get_platform_setting(session, "workana", "polling_enabled")


class TestNaoAtropelaEscolhaExplicita:
    def test_override_existente_vence(self, session):
        """Se ele já desligou a Workana pela aba, o global velho não a religa."""
        set_setting(session, "polling_enabled", True)
        set_platform_setting(session, "workana", "polling_enabled", False)
        _migrate_interruptores_por_plataforma(session)
        assert get_platform_setting(session, "workana", "polling_enabled") is False

    def test_nao_encosta_nas_outras_plataformas(self, session):
        set_setting(session, "polling_enabled", True)
        set_platform_setting(session, "upwork", "search_pages", 1)
        _migrate_interruptores_por_plataforma(session)
        assert get_platform_setting(session, "upwork", "search_pages") == 1


class TestOGlobalFicaHonesto:
    def test_zera_o_global(self, session):
        """Deixá-lo `true` numa chave que ninguém mais lê faria
        `GET /settings` afirmar que algo está ligado quando não está."""
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)
        assert get_setting(session, "polling_enabled") is False


class TestIdempotencia:
    def test_roda_duas_vezes_sem_mudar_nada(self, session):
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)
        _migrate_interruptores_por_plataforma(session)
        assert get_platform_setting(session, "workana", "polling_enabled") is True

    def test_nao_religa_o_que_ele_desligou_depois(self, session):
        """O marcador versionado é o que impede a migração de ressuscitar uma
        decisão posterior — o mesmo motivo de `_migrate_taxonomy_en`."""
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)

        set_platform_setting(session, "workana", "polling_enabled", False)
        set_setting(session, "polling_enabled", True)
        _migrate_interruptores_por_plataforma(session)

        assert get_platform_setting(session, "workana", "polling_enabled") is False


class TestCobreTodosOsInterruptores:
    def test_nenhuma_chave_exclusiva_fica_de_fora(self, session):
        """A migração itera `PLATFORM_EXCLUSIVE`. Se alguém acrescentar um
        interruptor lá e a migração não o cobrir, ele desligaria em silêncio na
        instalação de quem já o usava."""
        for chave in config.PLATFORM_EXCLUSIVE:
            set_setting(session, chave, True)
        _migrate_interruptores_por_plataforma(session)
        for chave in config.PLATFORM_EXCLUSIVE:
            assert get_platform_setting(session, "workana", chave) is True, chave
