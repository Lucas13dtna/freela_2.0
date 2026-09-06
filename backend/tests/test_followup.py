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

from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Lead, OutboxEvent, Platform, Proposal, ProposalStatus
from freela.db.session import set_setting
from freela.services import analytics, followup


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


class TestPerdaAutomatica:
    """A varredura que assume a derrota do que passou do prazo.

    O problema que ela resolve não é de cálculo, é de comportamento: ninguém
    volta para marcar "Perdi" numa proposta de dois meses atrás. Elas ficavam em
    `outcome IS NULL` para sempre, e como a taxa de vitória divide pelas
    DECIDIDAS, o denominador nunca crescia — a taxa era otimista por omissão.
    """

    def _proposta(
        self, session, titulo, *, enviada=None, respondida=None, status=ProposalStatus.SENT
    ) -> Proposal:
        lead = Lead(platform_id=1, external_id=titulo, title=titulo)
        session.add(lead)
        session.commit()
        session.refresh(lead)
        p = Proposal(
            lead_id=lead.id,
            bid_amount=1000.0,
            message="proposta",
            status=status,
            sent_at=enviada,
            replied_at=respondida,
        )
        session.add(p)
        session.commit()
        session.refresh(p)
        return p

    def test_marca_o_que_passou_do_prazo_sem_resposta(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        velha = self._proposta(session, "velha", enviada=agora - timedelta(days=22))

        assert followup.sweep_auto_lost(session, now=agora) == 1

        session.refresh(velha)
        assert velha.outcome == "lost"
        assert velha.outcome_auto is True
        assert velha.outcome_at == agora

    def test_nao_marca_antes_do_prazo(self, session):
        """20 dias ainda é uma proposta viva. O corte tem que ser o corte."""
        agora = datetime(2026, 9, 1, 12, 0)
        nova = self._proposta(session, "nova", enviada=agora - timedelta(days=20))

        assert followup.sweep_auto_lost(session, now=agora) == 0

        session.refresh(nova)
        assert nova.outcome is None

    def test_quem_respondeu_ganha_prazo_maior(self, session):
        """Conversa em andamento não morre no prazo do silêncio."""
        agora = datetime(2026, 9, 1, 12, 0)
        conversando = self._proposta(
            session,
            "conversando",
            enviada=agora - timedelta(days=30),
            respondida=agora - timedelta(days=28),
        )

        assert followup.sweep_auto_lost(session, now=agora) == 0
        session.refresh(conversando)
        assert conversando.outcome is None

    def test_o_prazo_da_respondida_conta_da_resposta_nao_do_envio(self, session):
        """Uma negociação que respondeu ontem não pode morrer pela data do envio.

        Enviada há 100 dias — muito além dos dois prazos — mas com resposta de
        ontem. Se a contagem partisse de `sent_at`, ela seria enterrada no meio
        de uma conversa viva.
        """
        agora = datetime(2026, 9, 1, 12, 0)
        viva = self._proposta(
            session,
            "viva",
            enviada=agora - timedelta(days=100),
            respondida=agora - timedelta(days=1),
        )

        assert followup.sweep_auto_lost(session, now=agora) == 0
        session.refresh(viva)
        assert viva.outcome is None

    def test_respondida_ha_muito_tempo_tambem_cai(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        morta = self._proposta(
            session,
            "morta",
            enviada=agora - timedelta(days=100),
            respondida=agora - timedelta(days=50),
        )

        assert followup.sweep_auto_lost(session, now=agora) == 1
        session.refresh(morta)
        assert morta.outcome == "lost"

    def test_ignora_proposta_sem_data_de_envio(self, session):
        """Sem relógio não há como afirmar que o prazo passou.

        `SENT` sem `sent_at` acontece (importação, banco mexido à mão, queda
        entre o envio e o carimbo). Assumir a derrota ali seria inventar um
        fato, não deduzi-lo.
        """
        agora = datetime(2026, 9, 1, 12, 0)
        sem_data = self._proposta(session, "sem-data")

        assert followup.sweep_auto_lost(session, now=agora) == 0
        session.refresh(sem_data)
        assert sem_data.outcome is None

    def test_nao_toca_em_quem_nao_foi_enviada(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        for status in (ProposalStatus.QUEUED, ProposalStatus.FAILED, ProposalStatus.CANCELLED):
            self._proposta(
                session,
                f"nao-enviada-{status.value}",
                enviada=agora - timedelta(days=99),
                status=status,
            )

        assert followup.sweep_auto_lost(session, now=agora) == 0

    def test_nao_reescreve_desfecho_ja_registrado(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        ganha = self._proposta(session, "ganha", enviada=agora - timedelta(days=99))
        followup.mark_won(session, ganha.id, budget=4000.0)

        assert followup.sweep_auto_lost(session, now=agora) == 0

        session.refresh(ganha)
        assert ganha.outcome == "won"
        assert ganha.won_amount == 4000.0

    def test_e_idempotente(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        self._proposta(session, "velha", enviada=agora - timedelta(days=99))

        assert followup.sweep_auto_lost(session, now=agora) == 1
        assert followup.sweep_auto_lost(session, now=agora) == 0

    def test_respeita_o_interruptor_dos_ajustes(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        velha = self._proposta(session, "velha", enviada=agora - timedelta(days=99))
        set_setting(session, "auto_lost_enabled", False)
        session.commit()

        assert followup.sweep_auto_lost(session, now=agora) == 0
        session.refresh(velha)
        assert velha.outcome is None

    def test_prazo_zero_nao_enterra_tudo(self, session):
        """Um prazo zerado nos Ajustes não pode virar "perde na hora"."""
        agora = datetime(2026, 9, 1, 12, 0)
        recem = self._proposta(session, "recem", enviada=agora)
        set_setting(session, "auto_lost_after_days", 0)
        set_setting(session, "auto_lost_after_days_replied", 0)
        session.commit()

        assert followup.sweep_auto_lost(session, now=agora) == 0
        session.refresh(recem)
        assert recem.outcome is None

    def test_a_varrida_sai_do_no_ar(self, session):
        agora = datetime(2026, 9, 1, 12, 0)
        self._proposta(session, "velha", enviada=agora - timedelta(days=99))
        followup.sweep_auto_lost(session, now=agora)

        assert followup.sent_awaiting_outcome(session) == []


class TestPerdaManualGravaData:
    """`mark_lost` não gravava data nenhuma, apesar de o módulo prometer que
    "cada transição grava a SUA data". Sem isso, "quando perdi" era
    irrecuperável e o histórico não teria por onde ordenar."""

    def test_grava_a_data_do_desfecho(self, session, proposta):
        perdida = followup.mark_lost(session, proposta.id)

        assert perdida is not None
        assert perdida.outcome == "lost"
        assert perdida.outcome_at is not None

    def test_perda_manual_nao_e_marcada_como_automatica(self, session, proposta):
        perdida = followup.mark_lost(session, proposta.id)
        assert perdida is not None
        assert perdida.outcome_auto is False


class TestReverterParaGanha:
    """Perdida → Ganhei. É o desfazer que o automático torna necessário.

    O contrário não existe: uma ganha não volta atrás, porque o contrato já saiu
    para a MoveSet Metrics com chave de idempotência e o contrato de ingestão
    não tem evento de retratação.
    """

    def test_perda_automatica_vira_ganha(self, session, proposta):
        proposta.sent_at = datetime.now() - timedelta(days=99)
        session.add(proposta)
        session.commit()
        followup.sweep_auto_lost(session)
        session.refresh(proposta)
        assert proposta.outcome == "lost"

        ganha = followup.mark_won(session, proposta.id, budget=3000.0)

        assert ganha is not None
        assert ganha.outcome == "won"
        assert ganha.won_amount == 3000.0
        assert ganha.won_at is not None
        assert ganha.outcome_at is not None

    def test_reverter_limpa_a_marca_de_automatico(self, session, proposta):
        """Senão a ganha herdaria o selo "o app decidiu isto" — e foi você."""
        followup.mark_lost(session, proposta.id, auto=True)
        ganha = followup.mark_won(session, proposta.id)

        assert ganha is not None
        assert ganha.outcome_auto is False

    def test_reverter_enfileira_o_contrato_para_a_metrics(self, session, proposta):
        """A reversão não é um remendo de status: é um contrato fechado.

        Se ela não gerasse o evento, um negócio ganho depois de uma perda
        automática nunca chegaria à Metrics — e o erro seria invisível.
        """
        followup.mark_lost(session, proposta.id, auto=True)
        followup.mark_won(session, proposta.id, budget=2800.0)

        eventos = session.exec(select(OutboxEvent)).all()
        assert len(eventos) == 1
        assert eventos[0].payload["amount"] == 2800.0


class TestHistorico:
    def _decidida(self, session, titulo, outcome, quando) -> Proposal:
        lead = Lead(platform_id=1, external_id=titulo, title=titulo)
        session.add(lead)
        session.commit()
        session.refresh(lead)
        p = Proposal(
            lead_id=lead.id,
            bid_amount=1000.0,
            message="proposta",
            status=ProposalStatus.SENT,
            sent_at=quando,
            outcome=outcome,
            outcome_at=quando,
        )
        session.add(p)
        session.commit()
        session.refresh(p)
        return p

    def test_separa_ganhas_de_perdidas(self, session):
        base = datetime(2026, 8, 1, 10, 0)
        ganha = self._decidida(session, "ganha", "won", base)
        perdida = self._decidida(session, "perdida", "lost", base)

        assert [x.id for x in followup.decided(session, "won")] == [ganha.id]
        assert [x.id for x in followup.decided(session, "lost")] == [perdida.id]

    def test_mais_recente_primeiro(self, session):
        antiga = self._decidida(session, "antiga", "won", datetime(2026, 7, 1))
        nova = self._decidida(session, "nova", "won", datetime(2026, 8, 1))

        assert [x.id for x in followup.decided(session, "won")] == [nova.id, antiga.id]

    def test_respeita_o_limite(self, session):
        for i in range(5):
            self._decidida(session, f"g{i}", "won", datetime(2026, 8, 1 + i))

        assert len(followup.decided(session, "won", limit=3)) == 3

    def test_carrega_o_que_o_card_precisa_mostrar(self, session, proposta):
        followup.mark_won(session, proposta.id, budget=3300.0)

        (vista,) = followup.decided(session, "won")
        assert vista.won_amount == 3300.0
        assert vista.outcome_auto is False
        assert vista.score_at_send == 78
        assert vista.lead_title == "Vídeo explicativo para SaaS de logística"

    def test_a_perda_automatica_se_identifica_no_historico(self, session, proposta):
        proposta.sent_at = datetime.now() - timedelta(days=99)
        session.add(proposta)
        session.commit()
        followup.sweep_auto_lost(session)

        (vista,) = followup.decided(session, "lost")
        assert vista.outcome_auto is True


class TestFunilFicaRealista:
    """O motivo de tudo isto existir.

    `win_rate_decided` divide pelas DECIDIDAS. Enquanto as abandonadas ficavam
    pendentes para sempre, o denominador não crescia e a taxa parecia melhor do
    que era — não por mérito, por omissão.
    """

    def _enviada(self, session, titulo, dias_atras) -> Proposal:
        lead = Lead(platform_id=1, external_id=titulo, title=titulo)
        session.add(lead)
        session.commit()
        session.refresh(lead)
        p = Proposal(
            lead_id=lead.id,
            bid_amount=1000.0,
            message="proposta",
            status=ProposalStatus.SENT,
            sent_at=datetime.now() - timedelta(days=dias_atras),
        )
        session.add(p)
        session.commit()
        session.refresh(p)
        return p

    def test_a_varredura_derruba_a_taxa_para_o_numero_real(self, session):
        # Uma ganha e três abandonadas há meses. Antes da varredura, as três
        # eram invisíveis para a conta: 1 de 1 decidida = 100%.
        ganha = self._enviada(session, "ganha", 90)
        followup.mark_won(session, ganha.id)
        for i in range(3):
            self._enviada(session, f"abandonada-{i}", 90)

        antes = analytics.funnel(session)
        assert antes.pending == 3
        assert antes.win_rate_decided == 100.0

        followup.sweep_auto_lost(session)

        depois = analytics.funnel(session)
        assert depois.pending == 0
        assert depois.lost == 3
        assert depois.win_rate_decided == 25.0

    def test_o_funil_separa_a_derrota_assumida_da_confirmada(self, session):
        """Uma taxa que melhorou porque o app deduziu derrotas precisa dizê-lo."""
        confirmada = self._enviada(session, "confirmada", 1)
        followup.mark_lost(session, confirmada.id)
        self._enviada(session, "assumida", 90)
        followup.sweep_auto_lost(session)

        f = analytics.funnel(session)
        assert f.lost == 2
        assert f.lost_auto == 1
