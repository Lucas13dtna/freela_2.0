"""A limpeza do preparo automático no banco.

O recurso saiu em 08/09/2026. Ele decidia mas nunca redigiu — `consider()`
jamais foi ligado à IA —, então tudo o que produziu foram propostas em branco.
Isto testa o que ele deixou para trás.

Duas coisas que a migração precisa fazer certo, e que são fáceis de fazer
errado:

  * **as `vetoable` não podem virar `queued`.** Estão sem valor e sem texto:
    promovê-las enviaria propostas vazias, algumas custando 9 connects. Viram
    canceladas.
  * **as chaves mortas vivem em DOIS lugares.** `_migrate_queue_pacing`, o
    precedente, só apaga linhas de `Setting`. Mas
    `_migrate_interruptores_por_plataforma` moveu `auto_enqueue_enabled` para
    dentro do JSON de `platform_settings` horas antes desta remoção — e uma
    chave viva lá dentro faz o `PATCH /settings` responder 400 na primeira vez
    que a tela reenvia os ajustes daquela plataforma.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select, text

from freela.db.models import Lead, Platform, Proposal, ProposalStatus, SentMode
from freela.db.session import (
    _migrate_remove_autopilot,
    get_setting,
    set_setting,
)

#: As oito que o recurso semeava.
MORTAS = (
    "auto_enqueue_enabled",
    "auto_min_score",
    "auto_tiers",
    "auto_min_client_paid_percent",
    "auto_max_per_day",
    "auto_requires_price",
    "veto_minutes",
    "send_min_delay_after_post_seconds",
)


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.commit()
        yield s


def proposta_vetavel(session: Session, titulo: str) -> int:
    """Uma linha como o autopilot as deixou: sem valor, sem texto, `vetoable`.

    Montada pelo ORM e depois marcada por SQL cru. O status `vetoable` não
    existe mais no enum, então não há como pedi-lo ao ORM — que é exatamente o
    motivo de a migração também precisar de SQL cru para lê-las.
    """
    lead = Lead(platform_id=1, external_id=titulo, title=titulo, score=90)
    session.add(lead)
    session.commit()
    session.refresh(lead)

    p = Proposal(lead_id=lead.id, bid_amount=0.0, message="",
                 status=ProposalStatus.QUEUED, sent_mode=SentMode.AUTO)
    session.add(p)
    session.commit()
    session.refresh(p)
    proposal_id = p.id

    session.exec(  # type: ignore[call-overload]
        text("UPDATE proposals SET status = 'vetoable' WHERE id = :id"),
        params={"id": proposal_id},
    )
    session.commit()
    # Tira o objeto do identity map: com o status fora do enum, qualquer acesso
    # a um atributo dele recarregaria a linha e explodiria. Foi assim que este
    # helper falhou da primeira vez -- uma demonstração acidental de por que a
    # migração precisa de SQL cru.
    session.expunge_all()
    return proposal_id  # type: ignore[return-value]


class TestAsPropostasEmBranco:
    def test_viram_canceladas(self, session):
        proposta_vetavel(session, "explicativo")
        _migrate_remove_autopilot(session)
        session.commit()

        p = session.exec(text("SELECT status FROM proposals")).all()
        assert [linha[0] for linha in p] == ["cancelled"]

    def test_nunca_viram_fila(self, session):
        """O erro que custaria caro: 10 propostas vazias saindo sozinhas."""
        for titulo in ("a", "b", "c"):
            proposta_vetavel(session, titulo)
        _migrate_remove_autopilot(session)
        session.commit()

        assert session.exec(
            text("SELECT COUNT(*) FROM proposals WHERE status = 'queued'")
        ).one()[0] == 0

    def test_o_motivo_fica_registrado(self, session):
        """Sem isto, no histórico elas ficam indistinguíveis de um cancelamento
        seu — e você não teria como saber por que sumiram."""
        proposta_vetavel(session, "explicativo")
        _migrate_remove_autopilot(session)
        session.commit()

        erro = session.exec(text("SELECT error FROM proposals")).one()[0]
        assert "preparo automático" in erro.lower()

    def test_o_orm_volta_a_conseguir_ler(self, session):
        """A razão de a migração rodar no `init_db`, antes de qualquer consulta:
        com `vetoable` fora do enum, carregar a linha pelo ORM explode."""
        proposta_vetavel(session, "explicativo")
        _migrate_remove_autopilot(session)
        session.commit()

        p = session.exec(select(Proposal)).first()
        assert p.status == ProposalStatus.CANCELLED

    def test_nao_encosta_nas_outras(self, session):
        """As enviadas são o histórico. Uma limpeza que as tocasse seria muito
        pior que o problema que resolve."""
        lead = Lead(platform_id=1, external_id="ja-foi", title="já foi", score=70)
        session.add(lead)
        session.commit()
        enviada = Proposal(
            lead_id=lead.id,
            bid_amount=1500.0,
            message="a que o cliente leu",
            status=ProposalStatus.SENT,
        )
        session.add(enviada)
        session.commit()
        enviada_id = enviada.id

        proposta_vetavel(session, "em branco")
        _migrate_remove_autopilot(session)
        session.commit()

        depois = session.get(Proposal, enviada_id)
        assert depois.status == ProposalStatus.SENT
        assert depois.bid_amount == 1500.0
        assert depois.message == "a que o cliente leu"


class TestAsChavesMortas:
    def test_somem_do_global(self, session):
        for chave in MORTAS:
            set_setting(session, chave, 42)
        _migrate_remove_autopilot(session)
        session.commit()

        for chave in MORTAS:
            assert get_setting(session, chave) is None, chave

    def test_somem_de_dentro_de_platform_settings(self, session):
        """O que `_migrate_queue_pacing` não fazia.

        `auto_enqueue_enabled` foi movido para dentro deste JSON pela migração
        de horas antes. Apagar só as linhas de `Setting` o deixaria vivo aqui, e
        o `PATCH /settings` responderia 400 no próximo salvamento.
        """
        set_setting(
            session,
            "platform_settings",
            {
                "workana": {"auto_enqueue_enabled": True, "polling_enabled": True},
                "upwork": {"auto_min_score": 92, "search_pages": 1},
            },
        )
        _migrate_remove_autopilot(session)
        session.commit()

        overrides = get_setting(session, "platform_settings")
        assert overrides["workana"] == {"polling_enabled": True}
        assert overrides["upwork"] == {"search_pages": 1}

    def test_preserva_o_que_nao_e_do_autopilot(self, session):
        """`auto_lost_*` é a perda automática — recurso diferente, nome parecido."""
        set_setting(session, "auto_lost_enabled", True)
        set_setting(session, "auto_lost_after_days", 21)
        _migrate_remove_autopilot(session)
        session.commit()

        assert get_setting(session, "auto_lost_enabled") is True
        assert get_setting(session, "auto_lost_after_days") == 21


class TestIdempotencia:
    def test_roda_duas_vezes_sem_erro(self, session):
        proposta_vetavel(session, "explicativo")
        _migrate_remove_autopilot(session)
        session.commit()
        _migrate_remove_autopilot(session)
        session.commit()

        assert session.exec(text("SELECT COUNT(*) FROM proposals")).one()[0] == 1

    def test_o_marcador_impede_a_segunda_passada(self, session):
        """Versionada como as outras: uma chave que você recrie depois não pode
        ser apagada de novo por uma migração que já rodou."""
        _migrate_remove_autopilot(session)
        session.commit()

        set_setting(session, "veto_minutes", 10)
        _migrate_remove_autopilot(session)
        session.commit()

        assert get_setting(session, "veto_minutes") == 10
