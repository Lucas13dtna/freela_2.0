"""Testes da fila de propostas.

A fila é o centro do app: você triaga rápido definindo o preço, e ela escoa
sozinha. Estes testes protegem as três invariantes que o v1 não tinha:

1. Nunca envia duas vezes.
2. Falha é um ESTADO com a causa real — não um sumiço silencioso.
3. Dá para cancelar e tentar de novo.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead, LeadStatus, Platform, ProposalStatus, SentMode
from freela.db.session import get_setting, set_setting
from freela.services import queue as q


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.commit()
        yield s


@pytest.fixture
def lead(session):
    lead = Lead(
        platform_id=1,
        external_id="video-explicativo-saas",
        title="Vídeo explicativo para SaaS",
        description="Somos uma plataforma B2B.",
        url="https://www.workana.com/job/video-explicativo-saas",
        author="Marcelo T.",
        score=82,
        bids_count=3,
    )
    session.add(lead)
    session.commit()
    session.refresh(lead)
    return lead


class TestEnfileirar:
    def test_enfileira_com_o_preco_que_voce_definiu(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="Olá Marcelo")
        assert p.status == ProposalStatus.QUEUED
        assert p.bid_amount == 1500.0
        assert p.sent_mode == SentMode.MANUAL

    def test_congela_o_score_no_momento_do_enfileiramento(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=900.0, message="oi")
        assert p.score_at_send == 82

    def test_lead_inexistente_da_erro_claro(self, session):
        with pytest.raises(LookupError):
            q.enqueue(session, 999, bid_amount=500.0, message="oi")


class TestNuncaEnviaDuasVezes:
    """A invariante mais importante. Uma proposta duplicada queima conexão e
    fica ridícula para o cliente."""

    def test_nao_enfileira_o_mesmo_lead_duas_vezes(self, session, lead):
        q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        with pytest.raises(q.Enqueued):
            q.enqueue(session, lead.id, bid_amount=1200.0, message="oi de novo")

    def test_nao_enfileira_lead_que_ja_recebeu_proposta(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.SENT
        session.add(p)
        session.commit()

        with pytest.raises(q.Enqueued, match="já enviou"):
            q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")

    def test_pode_reenfileirar_apos_cancelar(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        q.cancel(session, p.id)
        # Cancelou: agora pode enfileirar de novo, com outro preço.
        novo = q.enqueue(session, lead.id, bid_amount=800.0, message="oi")
        assert novo.bid_amount == 800.0


class TestFalhaEUmEstado:
    """O v1 mostrava 'Proposal Failed.' e engolia a causa. Nunca mais."""

    def test_proposta_falha_guarda_o_erro_real(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.FAILED
        p.error = "TimeoutError: o botão de envio não apareceu em 30s"
        session.add(p)
        session.commit()

        fila = q.queued(session)
        falha = next(x for x in fila if x.status == ProposalStatus.FAILED)
        assert "TimeoutError" in falha.error

    def test_retry_devolve_para_a_fila_e_limpa_o_erro(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.FAILED
        p.error = "algo quebrou"
        session.add(p)
        session.commit()

        de_volta = q.retry(session, p.id)
        assert de_volta.status == ProposalStatus.QUEUED
        assert de_volta.error is None

    def test_retry_so_funciona_em_proposta_falha(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        assert q.retry(session, p.id) is None  # está QUEUED, não FAILED

    def test_falha_continua_visivel_na_fila(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.FAILED
        session.add(p)
        session.commit()
        # Uma falha não pode sumir da tela: é ela que te avisa que algo quebrou.
        assert any(x.id == p.id for x in q.queued(session))


class TestCancelar:
    def test_cancela_item_da_fila(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        cancelado = q.cancel(session, p.id)
        assert cancelado.status == ProposalStatus.CANCELLED
        assert not any(x.id == p.id for x in q.queued(session))

    def test_nao_cancela_proposta_ja_enviada(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.SENT
        session.add(p)
        session.commit()
        assert q.cancel(session, p.id) is None


class TestTetoDiario:
    def test_conta_enviadas_hoje(self, session, lead):
        from datetime import datetime

        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        assert q.sent_today(session) == 0

        p.status = ProposalStatus.SENT
        p.sent_at = datetime.now()
        session.add(p)
        session.commit()
        assert q.sent_today(session) == 1

    def test_enviada_ontem_nao_conta_hoje(self, session, lead):
        from datetime import datetime, timedelta

        p = q.enqueue(session, lead.id, bid_amount=1500.0, message="oi")
        p.status = ProposalStatus.SENT
        p.sent_at = datetime.now() - timedelta(days=1)
        session.add(p)
        session.commit()
        assert q.sent_today(session) == 0


class TestOrdem:
    def test_a_fila_escoa_na_ordem_em_que_foi_enfileirada(self, session):
        for i in range(3):
            lead = Lead(
                platform_id=1,
                external_id=f"projeto-{i}",
                title=f"Projeto {i}",
                url=f"https://www.workana.com/job/projeto-{i}",
                score=50 + i,
            )
            session.add(lead)
            session.commit()
            session.refresh(lead)
            q.enqueue(session, lead.id, bid_amount=500.0, message="oi")

        titulos = [
            session.get(Lead, p.lead_id).title for p in q.queued(session)
        ]
        assert titulos == ["Projeto 0", "Projeto 1", "Projeto 2"]


class TestRitmo:
    """O ritmo de escoamento.

    A versão anterior mandava uma proposta a cada 30 segundos CRAVADOS
    (`asyncio.wait_for(..., timeout=30)`), sem teto. Nenhum disfarce de
    navegador sobrevive a um evento perfeitamente periódico: a regularidade é,
    ela própria, a assinatura.
    """

    def _ritmo(self, **kw) -> q.Pacing:
        base = dict(
            intervalo_min=180.0,
            intervalo_max=480.0,
            teto_diario=15,
            pausa_longa_a_cada=5,
        )
        base.update(kw)
        return q.Pacing(**base)  # type: ignore[arg-type]

    def test_o_intervalo_e_sorteado_nunca_constante(self):
        ritmo = self._ritmo()
        amostras = [ritmo.proximo_intervalo() for _ in range(50)]

        assert len(set(amostras)) > 40, "os intervalos estão se repetindo"
        assert all(180 <= x <= 480 for x in amostras)

    def test_o_intervalo_respeita_a_faixa_configurada(self):
        ritmo = self._ritmo(intervalo_min=10.0, intervalo_max=12.0)
        assert all(10 <= ritmo.proximo_intervalo() <= 12 for _ in range(20))

    def test_faixa_invertida_nao_quebra(self, session):
        """Se o Lucas digitar mínimo > máximo, o app não pode explodir —
        e, na dúvida, tem que ficar MAIS lento, nunca mais rápido."""
        from freela.db.session import set_setting

        set_setting(session, "queue_interval_min_seconds", 300)
        set_setting(session, "queue_interval_max_seconds", 60)
        session.commit()

        ritmo = q.Pacing.load(session)
        assert ritmo.intervalo_max >= ritmo.intervalo_min
        assert ritmo.proximo_intervalo() >= 300


class TestSemJanelaDeHorario:
    """A hora do dia não segura mais a fila.

    Houve aqui uma janela de horário (8h-20h). Saiu a pedido do Lucas: o que
    entra na fila é para ser enviado, e um freio que a segura pela metade até o
    dia seguinte contraria a única promessa dela. Este teste existe para que a
    janela não volte por acidente — e para deixar registrado quais freios
    sobraram.
    """

    def test_pacing_nao_tem_mais_janela_de_horario(self):
        campos = set(q.Pacing.__dataclass_fields__)
        assert "hora_inicio" not in campos
        assert "hora_fim" not in campos
        assert not hasattr(q.Pacing, "dentro_da_janela")

    def test_os_freios_que_sobraram(self, session):
        ritmo = q.Pacing.load(session)
        assert ritmo.intervalo_min > 0  # intervalo sorteado
        assert ritmo.pausa_longa_a_cada > 0  # pausa longa periódica
        assert ritmo.teto_diario > 0  # teto diário


class TestJaEnvieiAMao:
    """Você concluiu a proposta na Workana; o app precisa saber disso.

    Caso real (12/08/2026): a Workana pediu o CAPTCHA no meio do envio, o Lucas
    marcou e clicou em "Enviar orçamento" ele mesmo — a proposta FOI —, mas o
    disjuntor tinha devolvido o item para `QUEUED`. Sem uma forma de contar isso
    ao app, liberar a fila reenviaria a MESMA proposta: outra conexão gasta e
    duas mensagens para o mesmo cliente.
    """

    def test_sai_da_fila_como_enviada(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1200.0, message="oi")
        marcada = q.mark_sent_manually(session, p.id)
        assert marcada is not None
        assert marcada.status == ProposalStatus.SENT
        assert marcada.sent_at is not None

    def test_conta_a_conexao_gasta(self, session, lead):
        """A conexão foi gasta igual — o teto diário tem que enxergar isso."""
        p = q.enqueue(session, lead.id, bid_amount=1200.0, message="oi")
        marcada = q.mark_sent_manually(session, p.id)
        assert marcada.connects_spent == 1
        assert q.sent_today(session) == 1

    def test_tira_o_lead_de_novos(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1200.0, message="oi")
        q.mark_sent_manually(session, p.id)
        session.refresh(lead)
        assert lead.status == LeadStatus.APPLIED

    def test_some_da_fila_visivel(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=1200.0, message="oi")
        q.mark_sent_manually(session, p.id)
        assert [x.id for x in q.queued(session)] == []

    def test_uma_proposta_ja_enviada_nao_muda(self, session, lead):
        """Idempotência: clicar duas vezes não reescreve a data do envio."""
        p = q.enqueue(session, lead.id, bid_amount=1200.0, message="oi")
        q.mark_sent_manually(session, p.id)
        assert q.mark_sent_manually(session, p.id) is None

    def test_proposta_inexistente(self, session):
        assert q.mark_sent_manually(session, 9999) is None


class TestEditarORascunho:
    """Ajustar uma proposta que ainda não saiu.

    Herdado de `test_veto.py`, que morreu com o preparo automático. Os testes
    ficaram: a fila escoa devagar de propósito, e uma proposta enfileirada de
    manhã pode sair à tarde — sem poder editá-la, uma frase ruim custa cancelar
    e refazer o valor, os portfólios e os anexos por causa de uma linha.
    """

    def test_edita_texto_e_valor(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="antes")
        depois = q.update_draft(session, p.id, bid_amount=1200.0, message="outro texto")
        assert depois.bid_amount == 1200.0
        assert depois.message == "outro texto"

    def test_edita_entregaveis(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="oi")
        depois = q.update_draft(
            session, p.id, portfolio_refs=["3"], attachment_names=["reel.mp4"]
        )
        assert depois.portfolio_refs == ["3"]
        assert depois.attachment_names == ["reel.mp4"]

    def test_campo_ausente_nao_apaga(self, session, lead):
        """`None` é "não mexa", não "apague".

        Sem isto, um diálogo que não carregou os anexos os limparia ao salvar
        só o texto.
        """
        p = q.enqueue(
            session,
            lead.id,
            bid_amount=500.0,
            message="original",
            portfolio_refs=["1"],
            attachment_names=["a.mp4"],
        )
        depois = q.update_draft(session, p.id, message="novo")
        assert depois.portfolio_refs == ["1"]
        assert depois.attachment_names == ["a.mp4"]
        assert depois.bid_amount == 500.0

    def test_nao_muda_o_status(self, session, lead):
        """Editar e enviar são operações diferentes: salvar não adianta a fila."""
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="antes")
        assert q.update_draft(session, p.id, bid_amount=900.0).status == (
            ProposalStatus.QUEUED
        )

    def test_nao_duplica(self, session, lead):
        """Editar altera a proposta que existe — não cria uma segunda."""
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="antes")
        depois = q.update_draft(session, p.id, message="depois")
        assert depois.id == p.id
        assert len(q.queued(session)) == 1

    def test_recusa_valor_negativo(self, session, lead):
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="oi")
        with pytest.raises(ValueError):
            q.update_draft(session, p.id, bid_amount=-1.0)

    def test_nao_edita_proposta_enviada(self, session, lead):
        """O texto que o cliente recebeu é um FATO. Reescrevê-lo aqui faria o
        histórico mentir sobre o que foi enviado."""
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="o que ele leu")
        p.status = ProposalStatus.SENT
        session.add(p)
        session.commit()
        assert q.update_draft(session, p.id, message="reescrito") is None

    def test_nao_edita_a_que_esta_saindo(self, session, lead):
        """Em SENDING o navegador já está preenchendo o formulário."""
        p = q.enqueue(session, lead.id, bid_amount=500.0, message="oi")
        p.status = ProposalStatus.SENDING
        session.add(p)
        session.commit()
        assert q.update_draft(session, p.id, message="tarde demais") is None


class TestOpcoesAprendidasDoSite:
    """As listas dos dropdowns da Upwork, lidas do próprio site.

    Elas vivem em componentes Vue e não existem no DOM antes de alguém abrir o
    dropdown: nenhuma fixture as captura, e uma lista escrita de memória
    deixaria o campo em branco no formulário sem dizer por quê.

    O escritor mora aqui, e não na rota de conferência onde nasceu, porque os
    DOIS caminhos passam pelo formulário — quem escoa a fila sem nunca clicar
    em "Conferir no site" tinha os dropdowns vazios para sempre.
    """

    def test_grava_o_que_o_site_disse(self, session):
        mudou = q.gravar_opcoes_aprendidas(
            session, {"upwork_duration_options": ["Less than 1 month", "1 to 3 months"]}
        )
        assert mudou == ["upwork_duration_options"]
        assert get_setting(session, "upwork_duration_options") == [
            "Less than 1 month",
            "1 to 3 months",
        ]

    def test_lista_vazia_NAO_apaga_a_que_existe(self, session):
        """Ler nada é falha de leitura — o dropdown não abriu, a Upwork mudou o
        seletor —, e não "a Upwork ficou sem opções". Apagar aqui trocaria um
        campo desatualizado por um campo vazio, que é estritamente pior: o
        desatualizado ainda deixa você enviar."""
        set_setting(session, "upwork_duration_options", ["1 to 3 months"])
        session.commit()

        assert q.gravar_opcoes_aprendidas(session, {"upwork_duration_options": []}) == []
        assert get_setting(session, "upwork_duration_options") == ["1 to 3 months"]

    def test_a_mesma_lista_de_novo_nao_conta_como_mudanca(self, session):
        opcoes = {"upwork_duration_options": ["1 to 3 months"]}
        q.gravar_opcoes_aprendidas(session, opcoes)
        assert q.gravar_opcoes_aprendidas(session, opcoes) == []

    def test_nada_aprendido_e_inofensivo(self, session):
        assert q.gravar_opcoes_aprendidas(session, {}) == []
