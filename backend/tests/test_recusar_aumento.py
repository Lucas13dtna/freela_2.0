"""O aumento programado passa a ser sempre recusado, e a chave órfã sai.

Decidido pelo Lucas em 09/09/2026, depois de envios reais travarem: não
encostar no "Schedule a rate increase" NÃO era o mesmo que recusá-lo. A Upwork
valida a frequência ("Enter a rate-increase frequency"), e o formulário ficava
preso num estado que chegava como "o formulário continuou na tela".

Com a escolha fora das suas mãos, a lista de PERCENTUAIS ficou sem leitor. Ela
precisa de migração e não só de sair do `DEFAULT_SETTINGS`: a linha já existe
nos bancos, e `PATCH /settings` valida contra as chaves conhecidas — a primeira
tela que reenviasse os ajustes levaria 400 por causa de uma chave morta.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.session import (
    _migrate_recusar_aumento_programado,
    get_setting,
    set_setting,
)

MORTA = "upwork_rate_increase_percent_options"


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


class TestAChaveMorta:
    def test_some_do_topo(self, session):
        set_setting(session, MORTA, ["5%", "10%"])
        session.commit()

        _migrate_recusar_aumento_programado(session)

        assert get_setting(session, MORTA) is None

    def test_some_de_dentro_dos_overrides(self, session):
        """`platform_settings` é uma coluna JSON: apagar só a linha de topo
        deixaria a chave viva lá dentro, e o PATCH seguinte tomaria 400."""
        set_setting(
            session,
            "platform_settings",
            {"upwork": {MORTA: ["5%"], "queue_max_per_day": 3}},
        )
        session.commit()

        _migrate_recusar_aumento_programado(session)

        upwork = get_setting(session, "platform_settings")["upwork"]
        assert MORTA not in upwork
        assert upwork["queue_max_per_day"] == 3, "não pode levar os vizinhos junto"

    def test_a_frequencia_FICA(self, session):
        """Ela virou diagnóstico: se o rótulo de recusa mudar, é ela que diz o
        rótulo novo, sem precisar capturar a página de novo."""
        set_setting(session, "upwork_rate_increase_every_options", ["Never"])
        session.commit()

        _migrate_recusar_aumento_programado(session)

        assert get_setting(session, "upwork_rate_increase_every_options") == ["Never"]

    def test_roda_duas_vezes_sem_reclamar(self, session):
        set_setting(session, MORTA, ["5%"])
        session.commit()

        _migrate_recusar_aumento_programado(session)
        _migrate_recusar_aumento_programado(session)

        assert get_setting(session, MORTA) is None

    def test_banco_que_nunca_teve_a_chave(self, session):
        _migrate_recusar_aumento_programado(session)
        assert get_setting(session, "aumento_sempre_recusado_v1") is True

    def test_nao_desfaz_o_que_alguem_gravou_depois(self, session):
        """Marcada como rodada, ela não pode apagar de novo — senão um dia
        alguém reintroduz a chave e a migração a come em silêncio."""
        _migrate_recusar_aumento_programado(session)
        set_setting(session, MORTA, ["sobrevivente"])
        session.commit()

        _migrate_recusar_aumento_programado(session)

        assert get_setting(session, MORTA) == ["sobrevivente"]


class TestOsAjustes:
    def test_a_chave_morta_saiu_dos_defaults(self):
        assert MORTA not in config.DEFAULT_SETTINGS

    def test_a_frequencia_continua_nos_defaults(self):
        """Ela ainda é gravada pelo aprendizado; sem estar aqui, o
        `PATCH /settings` a recusaria."""
        assert "upwork_rate_increase_every_options" in config.DEFAULT_SETTINGS
