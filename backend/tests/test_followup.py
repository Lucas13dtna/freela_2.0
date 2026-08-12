"""O desfecho das propostas no ar — inclusive corrigir o valor de uma já enviada.

`update_proposal` existia sem nenhum chamador: a rota e o método do cliente
Flutter estavam prontos, mas nenhuma tela os usava, então o único campo de valor
editável do app vivia dentro do diálogo do "Ganhei" — arrumar um valor errado
exigia declarar o negócio fechado. Agora o valor no card é clicável, e estes
testes guardam o que essa correção pode e não pode fazer.

O que importa aqui não é o `setattr`: é a CADEIA. O `bid_amount` alimenta o
ticket médio do funil e, quando o "Ganhei" vem sem valor renegociado, vira o
`won_amount` que segue para a MoveSet Metrics.
"""

from __future__ import annotations

from datetime import datetime

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead, Platform, Proposal, ProposalStatus
from freela.services import followup


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.commit()
        yield s


@pytest.fixture
def proposta(session) -> Proposal:
    """Uma proposta enviada e sem desfecho — exatamente o que aparece em 'No ar'."""
    lead = Lead(
        platform_id=1,
        external_id="video-explicativo-saas",
        title="Vídeo explicativo para SaaS de logística",
        url="https://www.workana.com/job/video-explicativo-saas",
        author="Acme Ltda",
    )
    session.add(lead)
    session.commit()
    session.refresh(lead)

    p = Proposal(
        lead_id=lead.id,
        bid_amount=2500.0,
        message="proposta",
        status=ProposalStatus.SENT,
        score_at_send=78,
    )
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


class TestCorrigirValor:
    def test_corrige_o_valor(self, session, proposta):
        atualizada = followup.update_proposal(session, proposta.id, bid_amount=3200.0)

        assert atualizada is not None
        assert atualizada.bid_amount == 3200.0

    def test_nao_decide_o_desfecho(self, session, proposta):
        """Corrigir um número não é ganhar nem perder."""
        followup.update_proposal(session, proposta.id, bid_amount=3200.0)
        session.refresh(proposta)

        assert proposta.outcome is None
        assert proposta.status == ProposalStatus.SENT
        assert proposta.won_amount is None
        assert proposta.won_at is None

    def test_a_proposta_continua_no_ar(self, session, proposta):
        """Some da lista e o Lucas perde o único lugar de registrar o desfecho."""
        followup.update_proposal(session, proposta.id, bid_amount=3200.0)

        no_ar = followup.sent_awaiting_outcome(session)
        assert [x.id for x in no_ar] == [proposta.id]
        assert no_ar[0].bid_amount == 3200.0

    def test_o_valor_corrigido_e_o_que_o_ganhei_herda(self, session, proposta):
        """A cadeia que faz a correção valer a pena.

        "Ganhei" sem valor renegociado usa o `bid_amount` — então corrigir aqui
        é o que impede um contrato de chegar na Metrics com o número velho.
        """
        followup.update_proposal(session, proposta.id, bid_amount=3200.0)
        ganha = followup.mark_won(session, proposta.id)

        assert ganha is not None
        assert ganha.won_amount == 3200.0

    def test_sem_valor_nao_mexe_em_nada(self, session, proposta):
        followup.update_proposal(session, proposta.id, bid_amount=None)
        session.refresh(proposta)

        assert proposta.bid_amount == 2500.0

    def test_proposta_inexistente_devolve_none(self, session):
        assert followup.update_proposal(session, 9999, bid_amount=100.0) is None


class TestOrdemDoNoAr:
    """Quem respondeu vem primeiro; dentro de cada grupo, o mais recente.

    Guarda a ordenação depois de ela deixar de usar `-timestamp()`: aquela
    chave levantava `OSError` no Windows quando a proposta não tinha data
    nenhuma — o fallback derrubava justamente o caso que ele existia para
    cobrir, e a UI some com a seção quando `/sent` falha.
    """

    def _proposta(self, session, titulo, *, enviada=None, respondida=None) -> int:
        lead = Lead(platform_id=1, external_id=titulo, title=titulo)
        session.add(lead)
        session.commit()
        session.refresh(lead)
        p = Proposal(
            lead_id=lead.id,
            bid_amount=1000.0,
            message="proposta",
            status=ProposalStatus.SENT,
            sent_at=enviada,
            replied_at=respondida,
        )
        session.add(p)
        session.commit()
        session.refresh(p)
        return p.id  # type: ignore[return-value]

    def test_respondidas_primeiro_e_recentes_antes(self, session):
        antiga = datetime(2026, 7, 1, 10, 0)
        nova = datetime(2026, 8, 1, 10, 0)

        muda_velha = self._proposta(session, "muda-velha", enviada=antiga)
        muda_nova = self._proposta(session, "muda-nova", enviada=nova)
        falou_velha = self._proposta(session, "falou-velha", enviada=antiga, respondida=antiga)
        falou_nova = self._proposta(session, "falou-nova", enviada=antiga, respondida=nova)

        ordem = [x.id for x in followup.sent_awaiting_outcome(session)]
        assert ordem == [falou_nova, falou_velha, muda_nova, muda_velha]

    def test_proposta_sem_data_nenhuma_nao_derruba_a_lista(self, session):
        """O caso que quebrava: `SENT` sem `sent_at` (importação, banco mexido
        à mão, queda entre o envio e o carimbo da data)."""
        sem_data = self._proposta(session, "sem-data")
        com_data = self._proposta(session, "com-data", enviada=datetime(2026, 8, 1))

        ordem = [x.id for x in followup.sent_awaiting_outcome(session)]
        assert ordem == [com_data, sem_data]
