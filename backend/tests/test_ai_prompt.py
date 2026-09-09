"""A montagem do prompt de redação.

Testa APENAS a construção das strings — nunca chama a Claude API, que é paga.
O bug que estes testes travam: o modelo saudava o cliente pelo nome do Lucas,
porque o único nome próprio no prompt era o do remetente (`ai_profile`) e o do
destinatário (`lead.author`) nunca era passado.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.db.models import Lead
from freela.services.ai import _briefing_text, _draft_prompt
from freela.services.naming import client_display_name


@pytest.mark.parametrize(
    "cru, esperado",
    [
        ("gustavo b.", "Gustavo B."),
        ("BRUNO M. D. C.", "Bruno M. D. C."),
        ("andre p.", "Andre P."),
        ("Develo.", "Develo."),          # já correto, passa intacto
        ("Gustavo B.", "Gustavo B."),    # idempotente
        ("  luiz   silva ", "Luiz Silva"),  # espaços colapsam
        ("", ""),                         # vazio não quebra
    ],
)
def test_nome_do_cliente_vira_title_case(cru, esperado):
    assert client_display_name(cru) == esperado


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


def _lead(**kw) -> Lead:
    base = dict(
        platform_id=1,
        external_id="x",
        title="Vídeo explicativo para SaaS",
        description="Somos uma fintech B2B.",
        author="Gustavo B.",
    )
    return Lead(**{**base, **kw})


def test_o_nome_do_cliente_entra_no_briefing():
    texto = _briefing_text(_lead(author="Gustavo B."))
    assert "Gustavo B." in texto
    assert "DESTINATÁRIO" in texto


def test_a_redacao_manda_usar_o_nome_raspado(session):
    prompt = _draft_prompt(session, _lead(author="Bruno M. D. C."), amount=1200, extra=None)
    assert "Bruno M. D. C." in prompt
    # E deixa claro quem é quem, para não saudar o cliente como Lucas.
    assert "Lucas é quem ASSINA" in prompt


def test_o_nome_chega_em_title_case_ainda_que_o_raspado_esteja_torto(session):
    prompt = _draft_prompt(session, _lead(author="gustavo b."), amount=900, extra=None)
    assert "Gustavo B." in prompt
    assert "gustavo b." not in prompt


def test_nome_com_ponto_final_e_preservado_como_veio(session):
    # "Develo." é como a Workana mostra — o nome vai exatamente como raspado.
    prompt = _draft_prompt(session, _lead(author="Develo."), amount=800, extra=None)
    assert "Develo." in prompt


def test_sem_nome_nao_inventa_regra_de_saudacao(session):
    prompt = _draft_prompt(session, _lead(author=""), amount=800, extra=None)
    assert "use o nome dele" not in prompt
    # E o prompt segue válido, sem nome de cliente forçado.
    assert "Escreva APENAS o texto da proposta" in prompt


# ---------------------------------------------------------------------------
# Posição da proposta na faixa anunciada.
#
# O prompt já trazia os dois números, mas nunca a RELAÇÃO entre eles — o modelo
# tinha que ler "Menos de R$ 250" como texto livre e comparar. E a orientação de
# escrita do Lucas ("é válido mencionar que a proposta está acima da faixa")
# AUTORIZA uma afirmação que o prompt não sustentava: num projeto de
# R$ 2.500-5.000 com proposta de R$ 1.500, o modelo podia anunciar ao cliente
# que estava cobrando acima da faixa. Erro plausível, e vai direto ao cliente.
#
# Os formatos abaixo são os 11 que existem no banco de produção, não invenções.
# ---------------------------------------------------------------------------


def _lead_com_faixa(raw: str, mn: float | None, mx: float | None, hora: bool = False) -> Lead:
    return _lead(budget_raw=raw, budget_min=mn, budget_max=mx, budget_hourly=hora)


class TestPosicaoNaFaixa:
    def test_acima_do_teto_e_dito_com_os_dois_numeros(self, session):
        lead = _lead_com_faixa("Menos de R$ 250", None, 250.0)
        prompt = _draft_prompt(session, lead, amount=400, extra=None)

        assert "ACIMA da faixa anunciada" in prompt
        assert "R$ 400" in prompt and "R$ 250" in prompt

    def test_abaixo_do_piso_e_dito(self, session):
        """O caso que a orientação de escrita estragava sozinha."""
        lead = _lead_com_faixa("R$ 2.500 - 5.000", 2500.0, 5000.0)
        prompt = _draft_prompt(session, lead, amount=1500, extra=None)

        assert "ABAIXO da faixa anunciada" in prompt
        assert "ACIMA" not in prompt

    def test_dentro_da_faixa_proibe_dizer_que_esta_acima(self, session):
        lead = _lead_com_faixa("R$ 500 - 1.300", 500.0, 1300.0)
        prompt = _draft_prompt(session, lead, amount=900, extra=None)

        assert "DENTRO da faixa anunciada" in prompt
        assert "NÃO diga que está acima" in prompt

    def test_as_bordas_contam_como_dentro(self, session):
        lead = _lead_com_faixa("R$ 500 - 1.300", 500.0, 1300.0)
        for valor in (500, 1300):
            assert "DENTRO" in _draft_prompt(session, lead, amount=valor, extra=None)

    def test_faixa_aberta_embaixo_so_tem_teto(self, session):
        # "Menos de R$ 250" -> min=None, max=250. Não existe piso a violar.
        lead = _lead_com_faixa("Menos de R$ 250", None, 250.0)
        assert "DENTRO" in _draft_prompt(session, lead, amount=100, extra=None)

    def test_por_hora_nao_e_um_extremo_da_faixa_e_sim_outra_grandeza(self, session):
        """Propor valor fechado num projeto por hora é erro categórico.

        Dizer "acima" ou "abaixo" aqui estaria errado das duas formas.
        """
        lead = _lead_com_faixa("Menos de R$ 80 / hora", None, 80.0, hora=True)
        prompt = _draft_prompt(session, lead, amount=1500, extra=None)

        assert "COTADO POR HORA" in prompt
        assert "ACIMA da faixa" not in prompt
        assert "ABAIXO da faixa" not in prompt

    def test_sem_faixa_anunciada_o_modelo_e_proibido_de_chutar(self, session):
        lead = _lead_com_faixa("", None, None)
        prompt = _draft_prompt(session, lead, amount=1500, extra=None)

        assert "não traz faixa de valores" in prompt
        assert "NÃO afirme nada sobre estar acima ou abaixo" in prompt

    def test_o_fato_vence_a_orientacao_de_escrita(self, session):
        """A trava: a orientação AUTORIZA mencionar estar acima, e a autorização
        soa como afirmação. Quem manda é a posição medida."""
        lead = _lead_com_faixa("R$ 5.000 - 15.000", 5000.0, 15000.0)
        prompt = _draft_prompt(session, lead, amount=1500, extra=None)

        assert "ela vence as ORIENTAÇÕES DE ESCRITA" in prompt

    def test_compara_com_o_valor_DIGITADO_nao_com_o_sugerido(self, session):
        """O Lucas edita o preço no diálogo antes de redigir.

        `strategy.price_for` só conhece a sugestão do app; usar o
        `above_announced_range` dela aqui daria a resposta certa para a pergunta
        errada.
        """
        lead = _lead_com_faixa("R$ 250 - 500", 250.0, 500.0)

        assert "ACIMA" in _draft_prompt(session, lead, amount=1500, extra=None)
        assert "ABAIXO" in _draft_prompt(session, lead, amount=100, extra=None)
        assert "DENTRO" in _draft_prompt(session, lead, amount=300, extra=None)


class TestFormatacaoDeReais:
    def test_milhar_sai_com_ponto_como_no_brasil(self, session):
        lead = _lead_com_faixa("R$ 1.300 - 2.500", 1300.0, 2500.0)
        prompt = _draft_prompt(session, lead, amount=2000, extra=None)

        assert "R$ 2.000" in prompt
        assert "R$ 2,000" not in prompt


class TestIdiomaNoPrompt:
    """A instrução que decide se a proposta serve para alguma coisa.

    Sem ela, o modelo escreve na língua do prompt — português — e o cliente
    americano recebe algo que não lê. É a linha mais barata do prompt inteiro.
    """

    @pytest.fixture
    def mundo(self):
        from freela.db.models import Platform, Setting  # noqa: F401
        from freela.db.session import set_platform_setting, set_setting

        engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(engine)
        with Session(engine) as s:
            s.add(Platform(id=1, name="workana", currency="BRL"))
            s.add(Platform(id=2, name="upwork", currency="USD"))
            set_setting(s, "proposal_language", "pt")
            set_setting(s, "ai_draft_guidance", "guia em portugues")
            set_platform_setting(s, "upwork", "proposal_language", "en")
            set_platform_setting(s, "upwork", "ai_draft_guidance", "english guidance")
            s.commit()
            yield s

    def test_a_upwork_manda_escrever_em_ingles(self, mundo):
        lead = _lead(platform_id=2)
        mundo.add(lead)
        mundo.commit()
        prompt = _draft_prompt(mundo, lead, 800.0, None)
        assert "IDIOMA" in prompt
        assert "inglês" in prompt

    def test_a_workana_nao_ganha_instrucao_de_idioma(self, mundo):
        """Não-regressão: o prompt dela sai byte a byte como antes."""
        lead = _lead(platform_id=1)
        mundo.add(lead)
        mundo.commit()
        assert "IDIOMA" not in _draft_prompt(mundo, lead, 800.0, None)

    def test_o_guia_de_escrita_e_o_da_plataforma(self, mundo):
        """`ai_draft_guidance` já era sobrescrevível por plataforma e era lido
        com `get_setting` — o override existia no banco, aparecia nos Ajustes e
        nunca chegava ao prompt."""
        upwork = _lead(platform_id=2)
        workana = _lead(platform_id=1)
        mundo.add(upwork)
        mundo.add(workana)
        mundo.commit()

        assert "english guidance" in _draft_prompt(mundo, upwork, 800.0, None)
        assert "guia em portugues" in _draft_prompt(mundo, workana, 800.0, None)
