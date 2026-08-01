"""Testes do lead scoring.

O scoring é a peça que decide o que o Lucas olha primeiro. Estes testes fixam o
COMPORTAMENTO (o que deve pontuar mais que o quê), não números mágicos — assim
os pesos podem ser ajustados na UI sem quebrar a suíte.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from freela.services.scoring import (
    ScoreConfig,
    ScoreInput,
    ScoreWeights,
    score_lead,
)

#: Termos de NEGÓCIO e FORMATO. Definem o trabalho premium do Lucas.
STRONG = ["saas", "b2b", "explicativo", "explainer", "plataforma", "crm", "software", "startup"]
#: Termos que a Workana atribui a QUASE TODO projeto de vídeo — não discriminam.
WEAK = ["animação", "animado", "motion", "2d", "after effects"]
COMMODITY = ["reels", "tiktok", "shorts", "corte", "gameplay", "narração"]

AGORA = datetime(2026, 7, 14, 12, 0)


def cfg(**kw) -> ScoreConfig:
    return ScoreConfig(
        weights=ScoreWeights(),
        strong_terms=STRONG,
        weak_terms=WEAK,
        commodity_terms=COMMODITY,
        budget_floor_ratio=0.55,
        min_acceptable_price=250.0,
        **kw,
    )


def lead(**kw) -> ScoreInput:
    base = dict(
        title="Projeto",
        description="",
        skills=[],
        budget_min=300.0,
        budget_max=300.0,
        bids_count=5,
        posted_at=AGORA - timedelta(hours=1),
        client_rating=4.0,
        client_paid_percent=80.0,
        client_projects_posted=10,
    )
    base.update(kw)
    return ScoreInput(**base)  # type: ignore[arg-type]


def pontos(inp: ScoreInput, c: ScoreConfig | None = None) -> int:
    score, _ = score_lead(inp, c or cfg(), now=AGORA)
    return score


#: As skills que a Workana atribui a QUASE TODO projeto de vídeo — inclusive
#: "editar gameplay". Capturado do site real: elas não discriminam nada.
SKILLS_GENERICAS = ["Animação", "Motion Graphics", "Adobe After Effects", "Edição de vídeo"]


class TestAfinidade:
    def test_explicativo_saas_vale_mais_que_edicao_de_reels(self):
        premium = lead(title="Vídeo explicativo para SaaS", skills=SKILLS_GENERICAS)
        commodity = lead(title="Edição de reels e cortes para TikTok", skills=SKILLS_GENERICAS)
        assert pontos(premium) > pontos(commodity)

    def test_skills_genericas_da_workana_nao_transformam_commodity_em_premium(self):
        """O bug que os dados reais do site expuseram.

        A Workana etiqueta "Edição de Vídeo de Gameplay para YouTube" com
        Animação + Motion Graphics + After Effects — exatamente as mesmas skills
        de um explicativo para SaaS. Uma versão anterior dava peso DOBRADO às
        skills e o gameplay pontuava quase como premium.
        """
        gameplay = lead(
            title="Edição Profissional de Vídeo de Gameplay para YouTube",
            skills=SKILLS_GENERICAS,
        )
        explicativo = lead(
            title="Vídeo explicativo para plataforma SaaS", skills=SKILLS_GENERICAS
        )
        assert pontos(explicativo) > pontos(gameplay) + 15

    def test_termo_forte_na_DESCRICAO_conta_tanto_quanto_no_titulo(self):
        """Correção do Lucas: a descrição importa.

        Um título genérico com um briefing que diz "somos uma startup B2B de
        logística e precisamos explicar nossa plataforma" é um lead excelente —
        e uma versão anterior do scoring o teria enterrado, porque só olhava o
        título.
        """
        titulo_generico_briefing_forte = lead(
            title="Preciso de um vídeo para minha empresa",
            description="Somos uma startup B2B de logística. Queremos explicar nossa plataforma SaaS.",
            skills=SKILLS_GENERICAS,
        )
        titulo_e_briefing_genericos = lead(
            title="Preciso de um vídeo para minha empresa",
            description="Queremos um vídeo bonito e moderno.",
            skills=SKILLS_GENERICAS,
        )
        assert pontos(titulo_generico_briefing_forte) > pontos(titulo_e_briefing_genericos) + 10

    def test_termos_fracos_sozinhos_nao_fazem_um_lead_premium(self):
        # "animação" e "motion" aparecem em tudo — não podem carregar o score.
        so_fracos = lead(title="Vídeo com animação e motion", skills=SKILLS_GENERICAS)
        com_forte = lead(title="Vídeo explicativo para SaaS", skills=SKILLS_GENERICAS)
        assert pontos(com_forte) > pontos(so_fracos)

    def test_commodity_nao_zera_o_lead(self):
        # Ele aceita esse trabalho quando precisa de volume — não pode sumir.
        assert pontos(lead(title="Edição de reels", skills=SKILLS_GENERICAS)) > 0

    def test_termo_forte_casa_como_palavra_nao_como_pedaco_de_palavra(self):
        """Falso positivo real, pego nos leads do site.

        Com casamento por substring, "demo" casava dentro de "demonstração de
        gameplay" e subia um projeto de commodity. Termos precisam casar em
        fronteira de palavra.
        """
        c = ScoreConfig(
            weights=ScoreWeights(),
            strong_terms=["demo", "crm"],
            weak_terms=[],
            commodity_terms=[],
        )
        falso = lead(title="Demonstração de gameplay", description="")
        _, b = score_lead(falso, c, now=AGORA)
        assert b["afinidade"]["fortes_no_titulo"] == [], (
            "'demo' não pode casar dentro de 'demonstração'"
        )

        verdadeiro = lead(title="Vídeo demo do nosso CRM", description="")
        _, b2 = score_lead(verdadeiro, c, now=AGORA)
        assert set(b2["afinidade"]["fortes_no_titulo"]) == {"demo", "crm"}

    def test_commodity_no_titulo_mas_saas_no_briefing_e_resgatado(self):
        # "Reels para nossa plataforma SaaS B2B" ainda é um cliente que ele quer.
        resgatado = lead(
            title="Edição de reels para redes sociais",
            description="Somos uma plataforma SaaS B2B e queremos divulgar o produto.",
            skills=SKILLS_GENERICAS,
        )
        puro = lead(
            title="Edição de reels para redes sociais",
            description="Conteúdo de lifestyle para o Instagram.",
            skills=SKILLS_GENERICAS,
        )
        assert pontos(resgatado) > pontos(puro)


class TestOrcamento:
    """A faixa anunciada na Workana é majoritariamente ficção.

    O cliente publica "R$ 2.500 - 5.000" e quer pagar R$ 100. O TETO não
    significa nada. O único sinal confiável é que o projeto rende, na prática,
    um pouco mais que METADE DO PISO anunciado.
    """

    def test_o_teto_inflado_e_ignorado(self):
        # Mesmo piso, tetos muito diferentes -> mesmo score de orçamento.
        conservador = lead(budget_min=500.0, budget_max=800.0)
        inflado = lead(budget_min=500.0, budget_max=9000.0)
        _, b1 = score_lead(conservador, cfg(), now=AGORA)
        _, b2 = score_lead(inflado, cfg(), now=AGORA)
        assert b1["orcamento"]["pontos"] == b2["orcamento"]["pontos"], (
            "o teto anunciado não pode influenciar o score — é inflado"
        )

    def test_piso_estimado_e_pouco_mais_que_metade_do_piso_anunciado(self):
        _, b = score_lead(lead(budget_min=500.0, budget_max=1300.0), cfg(), now=AGORA)
        # "R$ 500 - 1.300" promete, de verdade, ~R$ 275.
        assert b["orcamento"]["piso_estimado"] == 275.0

    def test_piso_maior_pontua_mais(self):
        assert pontos(lead(budget_min=1000.0, budget_max=2000.0)) > pontos(
            lead(budget_min=250.0, budget_max=500.0)
        )

    def test_a_curva_satura_nao_premia_inflacao(self):
        # Dobrar o piso de 2.000 para 4.000 rende bem menos do que dobrar de
        # 250 para 500 — porque acima de certo ponto o número já não é confiável.
        ganho_baixo = pontos(lead(budget_min=500.0, budget_max=None)) - pontos(
            lead(budget_min=250.0, budget_max=None)
        )
        ganho_alto = pontos(lead(budget_min=4000.0, budget_max=None)) - pontos(
            lead(budget_min=2000.0, budget_max=None)
        )
        assert ganho_baixo > ganho_alto

    def test_menos_de_R250_e_tratado_como_sem_piso(self):
        # A faixa é [0, 250]: não há piso, e o projeto vale pouco.
        _, b = score_lead(lead(budget_min=None, budget_max=250.0), cfg(), now=AGORA)
        assert b["orcamento"]["origem"] == "sem piso ('menos de')"
        assert b["orcamento"]["piso_estimado"] < 100

    def test_faixa_alta_com_piso_baixo_nao_engana(self):
        """O caso que motivou a correção.

        "R$ 2.500 - 5.000" parece um projeto enorme, mas se comparado a
        "R$ 1.000 - 1.200" o que importa é o piso: 1.375 contra 550. O primeiro
        ainda ganha — mas por pouco, e não pelo teto de 5.000.
        """
        faixa_larga = lead(budget_min=2500.0, budget_max=5000.0)
        faixa_estreita = lead(budget_min=1000.0, budget_max=1200.0)
        _, b1 = score_lead(faixa_larga, cfg(), now=AGORA)
        _, b2 = score_lead(faixa_estreita, cfg(), now=AGORA)
        diff = b1["orcamento"]["pontos"] - b2["orcamento"]["pontos"]
        assert 0 < diff < 4, f"a diferença deveria ser modesta, foi {diff}"

    def test_abaixo_do_minimo_aceitavel_cai_forte(self):
        indigno = lead(budget_min=200.0, budget_max=300.0)  # piso real ~R$ 110
        digno = lead(budget_min=600.0, budget_max=900.0)  # piso real ~R$ 330
        assert pontos(digno) > pontos(indigno) + 5

    def test_sem_orcamento_nao_inventa_valor(self):
        _, breakdown = score_lead(lead(budget_min=None, budget_max=None), cfg(), now=AGORA)
        assert "não informado" in breakdown["orcamento"]["motivo"]


class TestConcorrencia:
    def test_menos_propostas_vale_mais(self):
        assert pontos(lead(bids_count=0)) > pontos(lead(bids_count=15))

    def test_saturado_zera_o_componente(self):
        _, breakdown = score_lead(lead(bids_count=25), cfg(), now=AGORA)
        assert breakdown["concorrencia"]["pontos"] == 0.0


class TestFrescor:
    def test_recem_publicado_vale_muito_mais(self):
        novo = lead(posted_at=AGORA - timedelta(minutes=5))
        velho = lead(posted_at=AGORA - timedelta(days=2))
        assert pontos(novo) > pontos(velho)

    def test_meia_vida_corta_o_componente_pela_metade(self):
        c = cfg()
        _, b_agora = score_lead(lead(posted_at=AGORA), c, now=AGORA)
        _, b_meia = score_lead(
            lead(posted_at=AGORA - timedelta(hours=c.freshness_halflife_hours)), c, now=AGORA
        )
        assert b_meia["frescor"]["pontos"] == pytest.approx(
            b_agora["frescor"]["pontos"] / 2, abs=0.6
        )


class TestCliente:
    def test_cliente_bem_avaliado_vale_mais(self):
        bom = lead(client_rating=5.0, client_paid_percent=90.0, client_projects_posted=20)
        ruim = lead(client_rating=1.5, client_paid_percent=10.0, client_projects_posted=20)
        assert pontos(bom) > pontos(ruim)

    def test_cliente_novo_e_neutro_nao_punido(self):
        # 14 dos 22 leads reais eram clientes com 1 projeto e 0 pagamentos.
        # Isso é "sem histórico", não "cliente ruim" — punir seria descartar
        # metade do mercado.
        novo = lead(client_rating=0.0, client_paid_percent=0.0, client_projects_posted=1)
        ruim_com_historico = lead(
            client_rating=1.0, client_paid_percent=5.0, client_projects_posted=20
        )
        assert pontos(novo) > pontos(ruim_com_historico)

    def test_taxa_de_pagamento_so_conta_com_historico(self):
        _, b = score_lead(
            lead(client_paid_percent=0.0, client_projects_posted=1), cfg(), now=AGORA
        )
        # Um cliente com 1 projeto publicado e 0 pago não é sinal — é ruído.
        assert b["cliente"]["pontos"] > 0


class TestLeadPremium:
    """Um lead bom precisa pontuar alto pelos próprios méritos.

    Este bloco já testou também a calibração pelo ritmo em relação à meta de
    receita ("adiantado fica exigente, atrasado perdoa"). Essa realimentação
    saiu junto com o financeiro, que se mudou para a MoveSet Metrics — o score
    hoje pontua só pelo que este app enxerga sozinho.
    """

    def test_o_lead_premium_pontua_alto(self):
        premium = lead(
            title="Vídeo explicativo para plataforma SaaS",
            description="Somos uma startup B2B e precisamos de um demonstrativo do software.",
            skills=SKILLS_GENERICAS,
            budget_min=1500.0,
            budget_max=2500.0,
            bids_count=1,
            posted_at=AGORA - timedelta(minutes=10),
            client_rating=4.8,
            client_paid_percent=85.0,
            client_projects_posted=13,
        )
        assert pontos(premium, cfg()) >= 70


class TestBreakdownExplicavel:
    def test_o_card_consegue_mostrar_o_porque(self):
        _, b = score_lead(
            lead(
                title="Vídeo explicativo animado para SaaS",
                description="Somos uma plataforma B2B.",
                skills=["Motion Graphics"],
                bids_count=2,
            ),
            cfg(),
            now=AGORA,
        )
        assert set(b) >= {"total", "afinidade", "orcamento", "concorrencia", "frescor", "cliente"}
        assert "explicativo" in b["afinidade"]["fortes_no_titulo"]
        assert "saas" in b["afinidade"]["fortes_no_titulo"]
        assert "b2b" in b["afinidade"]["fortes_na_descricao"]
        assert "animado" in b["afinidade"]["fracos"]
        assert b["concorrencia"]["propostas"] == 2

    def test_score_fica_entre_0_e_100(self):
        for inp in (lead(), lead(bids_count=100), lead(budget_max=999999.0)):
            assert 0 <= pontos(inp) <= 100
