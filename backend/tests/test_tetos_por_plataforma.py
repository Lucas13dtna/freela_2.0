"""Os freios da fila, por plataforma.

Dois tetos que medem coisas diferentes:

  * **propostas por dia** (`queue_max_per_day`) — o freio anti-banimento.
    Volume é sinal por si só, independente de qualquer disfarce.
  * **connects por dia** (`connects_budget_per_day`) — o freio de CAIXA, e só
    existe onde a proposta custa.

Dois defeitos que estes testes travam, achados auditando o plano em 09/09/2026:

1. **O teto diário era lido GLOBAL**, com `get_setting`, apesar de
   `queue_max_per_day` estar em `PLATFORM_OVERRIDABLE` desde que os ajustes por
   plataforma nasceram. Configurar "2 por dia" na aba da Upwork não fazia nada,
   e nada na tela dizia isso — a mesma família do `ai_profile`, que existia no
   banco, aparecia nos Ajustes e nunca chegava ao prompt.

2. **A contagem era misturada.** Um teto de 5 gasto em cinco propostas da
   Workana pararia a Upwork pelo resto do dia — o inverso do que um limite por
   plataforma existe para fazer.

E a lacuna que o plano previa e nunca foi construída: um teto de PROPOSTAS não é
um teto de CONNECTS, porque o custo varia por vaga (9 na medida; a Upwork cobra
de 2 a 16 conforme o orçamento do projeto). "2 propostas por dia" pode ser 8 ou
32 connects, e o saldo medido era 32.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead, Platform, Proposal, ProposalStatus
from freela.db.session import set_platform_setting, set_setting
from freela.services import queue as q


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.add(Platform(id=2, name="upwork", currency="USD"))
        set_setting(s, "queue_max_per_day", 0)
        set_setting(s, "connects_budget_per_day", 0)
        s.commit()
        yield s


def enviada(session, platform_id: int, connects: int, quando=None) -> Proposal:
    """Uma proposta que JÁ SAIU hoje, com o custo em connects registrado."""
    titulo = f"p{platform_id}-{datetime.now().timestamp()}"
    lead = Lead(platform_id=platform_id, external_id=titulo, title=titulo, score=80)
    session.add(lead)
    session.commit()
    session.refresh(lead)

    p = Proposal(
        lead_id=lead.id,
        bid_amount=500.0,
        message="oi",
        status=ProposalStatus.SENT,
        sent_at=quando or datetime.now(),
        connects_spent=connects,
    )
    session.add(p)
    session.commit()
    return p


class TestContagemPorPlataforma:
    def test_conta_so_a_plataforma_pedida(self, session):
        enviada(session, 1, 1)
        enviada(session, 1, 1)
        enviada(session, 2, 9)

        assert q.sent_today(session, "workana") == 2
        assert q.sent_today(session, "upwork") == 1

    def test_sem_plataforma_conta_todas(self, session):
        """É o número da barra de status, que fala do app inteiro."""
        enviada(session, 1, 1)
        enviada(session, 2, 9)
        assert q.sent_today(session) == 2

    def test_ontem_nao_conta(self, session):
        enviada(session, 2, 9, quando=datetime.now() - timedelta(days=1))
        assert q.sent_today(session, "upwork") == 0
        assert q.connects_today(session, "upwork") == 0

    def test_connects_somam_o_custo_real(self, session):
        """Não é uma contagem de propostas: 9 + 4 são treze, não dois."""
        enviada(session, 2, 9)
        enviada(session, 2, 4)
        assert q.connects_today(session, "upwork") == 13


class TestTetoDePropostas:
    def test_o_override_da_plataforma_e_respeitado(self, session):
        """O defeito nº 1: era lido global e o ajuste da aba não fazia nada."""
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        session.commit()
        enviada(session, 2, 9)
        enviada(session, 2, 9)

        assert q._teto_atingido(session, "upwork") is not None

    def test_uma_plataforma_nao_para_a_outra(self, session):
        """O defeito nº 2: a contagem misturada fazia a Workana parar a Upwork."""
        set_platform_setting(session, "workana", "queue_max_per_day", 2)
        set_platform_setting(session, "upwork", "queue_max_per_day", 2)
        session.commit()
        enviada(session, 1, 1)
        enviada(session, 1, 1)

        assert q._teto_atingido(session, "workana") is not None
        assert q._teto_atingido(session, "upwork") is None

    def test_zero_continua_significando_sem_limite(self, session):
        for _ in range(20):
            enviada(session, 1, 1)
        assert q._teto_atingido(session, "workana") is None


class TestOrcamentoDeConnects:
    def test_barra_quando_o_orcamento_acaba(self, session):
        set_platform_setting(session, "upwork", "connects_budget_per_day", 20)
        session.commit()
        enviada(session, 2, 9)
        enviada(session, 2, 9)  # 18
        assert q._teto_atingido(session, "upwork") is None

        enviada(session, 2, 4)  # 22 > 20
        motivo = q._teto_atingido(session, "upwork")
        assert motivo is not None
        assert "connects" in motivo.lower()

    def test_e_independente_do_teto_de_propostas(self, session):
        """A razão de existir: 2 propostas podem custar 8 ou 32 connects."""
        set_platform_setting(session, "upwork", "queue_max_per_day", 10)
        set_platform_setting(session, "upwork", "connects_budget_per_day", 20)
        session.commit()
        enviada(session, 2, 16)
        enviada(session, 2, 9)  # 25 connects em só 2 propostas

        motivo = q._teto_atingido(session, "upwork")
        assert motivo is not None, "o teto de propostas (10) não barraria isto"
        assert "connects" in motivo.lower()

    def test_a_workana_nunca_e_barrada_por_connects(self, session):
        """Ela grava `connects_spent = 1` fixo porque a conexão é barata e sem
        teto. O orçamento global é zero, e ela não tem override."""
        for _ in range(50):
            enviada(session, 1, 1)
        assert q._teto_atingido(session, "workana") is None


class TestQuantoSobra:
    def test_devolve_o_que_falta_para_o_teto(self, session):
        set_platform_setting(session, "upwork", "connects_budget_per_day", 20)
        session.commit()
        enviada(session, 2, 9)
        assert q.connects_restantes(session, "upwork") == 11

    def test_sem_orcamento_devolve_zero(self, session):
        """Zero é lido como "sem teto" pelo adapter: `max_connects > 0` é a
        condição do portão."""
        assert q.connects_restantes(session, "upwork") == 0

    def test_nunca_devolve_negativo(self, session):
        set_platform_setting(session, "upwork", "connects_budget_per_day", 10)
        session.commit()
        enviada(session, 2, 16)
        assert q.connects_restantes(session, "upwork") == 0


class TestOMotivoEExplicito:
    """"A fila parou" sem dizer QUAL teto manda conferir os dois."""

    def test_diz_qual_teto_e_quanto(self, session):
        set_platform_setting(session, "upwork", "queue_max_per_day", 1)
        session.commit()
        enviada(session, 2, 9)

        motivo = q._teto_atingido(session, "upwork")
        assert "upwork" in motivo
        assert "1/1" in motivo

    def test_o_de_connects_mostra_o_gasto(self, session):
        set_platform_setting(session, "upwork", "connects_budget_per_day", 9)
        session.commit()
        enviada(session, 2, 9)

        motivo = q._teto_atingido(session, "upwork")
        assert "9/9" in motivo
