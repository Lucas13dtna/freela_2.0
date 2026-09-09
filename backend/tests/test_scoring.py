"""Testes do lead scoring.

O scoring é a peça que decide o que o Lucas olha primeiro. Estes testes fixam o
COMPORTAMENTO (o que deve pontuar mais que o quê), não números mágicos — com
duas exceções deliberadas, as duas garantias absolutas da tabela de bandas:
`explicativo:empresa` nunca desce de 82, e `pessoal` nunca passa de 18.

Uma consequência do desenho por bandas que muda como se testa aqui: os quatro
modificadores (orçamento, concorrência, frescor, cliente) só mexem na POSIÇÃO
dentro da banda, então o efeito deles no total é pequeno de propósito. Testar o
comportamento deles pelo score final mediria a largura da banda, não a regra —
por isso cada um é testado pela própria `fracao` no breakdown, e o total só é
usado onde o total é o assunto.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest

from freela.config import DEFAULT_SETTINGS
from freela.services.scoring import (
    ModifierWeights,
    ScoreConfig,
    ScoreInput,
    score_lead,
)
from freela.services.taxonomy import TaxonomyConfig

AGORA = datetime(2026, 7, 14, 12, 0)

#: As skills que a Workana atribui a QUASE QUALQUER projeto de vídeo — inclusive
#: "editar gameplay". Capturado do site real: elas não discriminam nada.
SKILLS_GENERICAS = ["Animação", "Motion Graphics", "Adobe After Effects", "Edição de vídeo"]


def cfg(**kw) -> ScoreConfig:
    """A config de PRODUÇÃO. Um termo ambíguo no config quebra a suíte."""
    base = dict(
        modifiers=ModifierWeights(),
        taxonomy=TaxonomyConfig(
            tier_terms=DEFAULT_SETTINGS["taxonomy_terms"],  # type: ignore[arg-type]
            business_terms=DEFAULT_SETTINGS["taxonomy_business_terms"],  # type: ignore[arg-type]
            person_terms=DEFAULT_SETTINGS["taxonomy_person_terms"],  # type: ignore[arg-type]
            launch_terms=DEFAULT_SETTINGS["taxonomy_launch_terms"],  # type: ignore[arg-type]
        ),
        bands=DEFAULT_SETTINGS["score_bands"],
        budget_floor_ratio=0.55,
        min_acceptable_price=250.0,
    )
    base.update(kw)
    return ScoreConfig(**base)  # type: ignore[arg-type]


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


def detalhe(inp: ScoreInput, chave: str, c: ScoreConfig | None = None):
    _, b = score_lead(inp, c or cfg(), now=AGORA)
    return b[chave]


class TestOTrabalhoIdeal:
    """Explicativo animado para uma empresa lançando um SaaS.

    O pedido do Lucas foi literal: essa é a melhor métrica, INDEPENDENTE das
    outras. Por isso a banda `explicativo:empresa` começa acima do teto de todas
    as outras — nenhuma combinação de circunstâncias alcança.
    """

    IDEAL = dict(
        title="Vídeo explicativo animado para nosso SaaS",
        description=(
            "Somos uma startup B2B e vamos lançar nosso produto. Precisamos "
            "explicar como funciona a plataforma."
        ),
        skills=SKILLS_GENERICAS,
    )

    def test_no_pior_cenario_possivel_ainda_fica_no_topo(self):
        """Velho, concorrido, mal pago e com cliente ruim. Ainda assim, topo."""
        pessimo = lead(
            **self.IDEAL,
            budget_min=None,
            budget_max=200.0,
            bids_count=40,
            posted_at=AGORA - timedelta(days=5),
            client_rating=1.0,
            client_paid_percent=0.0,
            client_projects_posted=20,
        )
        assert pontos(pessimo) >= 82

    def test_ganha_do_melhor_lead_possivel_de_qualquer_outra_classe(self):
        pessimo_ideal = lead(
            **self.IDEAL,
            bids_count=40,
            posted_at=AGORA - timedelta(days=5),
            client_rating=1.0,
        )
        for titulo, descricao in (
            ("Vídeo animado 2D", "somos uma empresa e queremos divulgar"),
            ("Vídeo institucional", "nossa empresa faz 20 anos"),
            ("Edição de reels", "somos uma agência"),
            ("Vídeo animado para meu casamento", ""),
        ):
            otimo_outro = lead(
                title=titulo,
                description=descricao,
                budget_min=8000.0,
                budget_max=12000.0,
                bids_count=0,
                posted_at=AGORA,
                client_rating=5.0,
                client_paid_percent=100.0,
                client_projects_posted=50,
            )
            assert pontos(pessimo_ideal) > pontos(otimo_outro), titulo


class TestOsPioresProjetos:
    """Casamento, anime, TCC, aniversário: no fundo, mas VISÍVEIS.

    O score prioriza, não barra — nada some da lista por causa dele. O que
    muda é que nenhuma circunstância boa os resgata.
    """

    @pytest.mark.parametrize(
        "titulo",
        [
            "Vídeo animado para meu casamento",
            "Animação estilo anime para o meu canal",
            "Vídeo para o TCC da faculdade",
            "Edição de gameplay para o canal",
            "Motion graphics para a festa de aniversário",
        ],
    )
    def test_nunca_passam_de_18_nem_no_melhor_cenario(self, titulo):
        otimo = lead(
            title=titulo,
            budget_min=9000.0,
            budget_max=15000.0,
            bids_count=0,
            posted_at=AGORA,
            client_rating=5.0,
            client_paid_percent=100.0,
            client_projects_posted=60,
        )
        assert pontos(otimo) <= 18

    def test_mas_nao_somem_da_lista(self):
        assert pontos(lead(title="Vídeo para meu casamento")) > 0

    def test_o_casamento_fresco_perde_do_explicativo_velho(self):
        """O sintoma que motivou a mudança inteira.

        Na soma ponderada antiga, as circunstâncias valiam 65 dos 100 pontos.
        Um casamento recém-publicado, sem concorrência e com cliente 5★ ganhava
        uns 45 pontos de graça e passava na frente de um explicativo de SaaS
        publicado há 8 horas com 12 propostas.
        """
        casamento = lead(
            title="Vídeo animado para meu casamento",
            bids_count=0,
            posted_at=AGORA,
            client_rating=5.0,
            client_paid_percent=100.0,
            client_projects_posted=30,
        )
        explicativo = lead(
            title="Vídeo explicativo para SaaS",
            description="somos uma empresa de software",
            bids_count=12,
            posted_at=AGORA - timedelta(hours=8),
        )
        assert pontos(explicativo) > pontos(casamento)


class TestHierarquia:
    """Animados > institucionais > edição, e empresa > pessoa."""

    def _com(self, titulo: str, descricao: str = "") -> ScoreInput:
        # Circunstâncias idênticas: o que sobra de diferença é a classe.
        return lead(title=titulo, description=descricao)

    def test_a_ordem_dos_tipos_vale_dentro_do_mesmo_publico(self):
        empresa = "somos uma empresa de tecnologia"
        explicativo = self._com("Vídeo explicativo de SaaS", empresa)
        animado = self._com("Vídeo animado 2D", empresa)
        institucional = self._com("Vídeo institucional", empresa)
        edicao = self._com("Edição de reels e cortes", empresa)

        assert (
            pontos(explicativo) > pontos(animado) > pontos(institucional) > pontos(edicao)
        )

    def test_empresa_ranqueia_acima_de_pessoa_no_mesmo_tipo(self):
        for titulo in ("Vídeo explicativo de SaaS", "Vídeo animado 2D", "Vídeo institucional"):
            empresa = self._com(titulo, "somos uma empresa de tecnologia")
            pessoa = self._com(titulo, "é para meu canal, uso pessoal")
            assert pontos(empresa) > pontos(pessoa), titulo

    def test_o_briefing_forte_resgata_o_titulo_generico(self):
        """Correção antiga do Lucas, que continua valendo.

        "Somos uma startup B2B de logística" é ouro mesmo com título genérico —
        uma versão do scoring que só olhava o título enterrava esse lead.
        """
        forte = lead(
            title="Preciso de um vídeo animado para minha empresa",
            description="Somos uma startup B2B de logística e queremos explicar nosso software.",
            skills=SKILLS_GENERICAS,
        )
        generico = lead(
            title="Preciso de um vídeo animado para minha empresa",
            description="Queremos um vídeo bonito e moderno.",
            skills=SKILLS_GENERICAS,
        )
        assert pontos(forte) > pontos(generico) + 10

    def test_skills_genericas_nao_transformam_commodity_em_premium(self):
        """O bug que os dados reais do site expuseram.

        A Workana etiqueta "Edição de Vídeo de Gameplay para YouTube" com
        Animação + Motion Graphics + After Effects — exatamente as mesmas skills
        de um explicativo para SaaS.
        """
        gameplay = lead(
            title="Edição Profissional de Vídeo de Gameplay para YouTube",
            skills=SKILLS_GENERICAS,
        )
        explicativo = lead(
            title="Vídeo explicativo para plataforma SaaS",
            description="somos uma empresa de software",
            skills=SKILLS_GENERICAS,
        )
        assert pontos(explicativo) > pontos(gameplay) + 15


class TestBandas:
    def test_o_score_nunca_sai_da_banda_da_classe(self):
        inp = lead(title="Vídeo animado 2D", description="somos uma empresa")
        _, b = score_lead(inp, cfg(), now=AGORA)
        piso, teto = b["classe"]["banda"]
        assert piso <= b["total"] <= teto

    def test_banda_ausente_cai_no_fallback_sem_estourar(self):
        """Uma banda apagada nos Ajustes não pode derrubar a busca inteira."""
        c = cfg(bands={})
        assert 0 <= pontos(lead(title="Vídeo explicativo de SaaS"), c) <= 100

    def test_banda_invertida_e_corrigida(self):
        c = cfg(bands={"indefinido:indefinido": [80, 20]})
        inp = lead(title="Projeto qualquer")
        _, b = score_lead(inp, c, now=AGORA)
        assert b["classe"]["banda"] == [20.0, 80.0]


class TestOrcamentoTemPoucoPeso:
    """Os clientes publicam o valor que a plataforma sugere e não se prendem a ele.

    O orçamento continua entrando — um piso de R$ 3.000 diz alguma coisa — mas
    não pode reordenar a lista.
    """

    def test_o_valor_anunciado_quase_nao_move_o_score(self):
        base = dict(title="Vídeo animado 2D", description="somos uma empresa")
        barato = lead(**base, budget_min=250.0, budget_max=400.0)
        caro = lead(**base, budget_min=9000.0, budget_max=15000.0)
        assert pontos(caro) - pontos(barato) <= 3

    def test_mas_nao_e_ignorado_de_todo(self):
        assert detalhe(lead(budget_min=2000.0), "orcamento")["fracao"] > detalhe(
            lead(budget_min=250.0), "orcamento"
        )["fracao"]

    def test_o_valor_nunca_atravessa_a_fronteira_entre_classes(self):
        rico_ruim = lead(
            title="Edição de reels",
            description="somos uma empresa",
            budget_min=20000.0,
            budget_max=50000.0,
        )
        pobre_bom = lead(
            title="Vídeo animado 2D",
            description="somos uma empresa",
            budget_min=None,
            budget_max=150.0,
        )
        assert pontos(pobre_bom) > pontos(rico_ruim)


class TestOrcamento:
    """A faixa anunciada na Workana é majoritariamente ficção.

    O cliente publica "R$ 2.500 - 5.000" e quer pagar R$ 100. O TETO não
    significa nada. O único sinal confiável é que o projeto rende, na prática,
    um pouco mais que METADE DO PISO anunciado.
    """

    def test_o_teto_inflado_e_ignorado(self):
        conservador = detalhe(lead(budget_min=500.0, budget_max=800.0), "orcamento")
        inflado = detalhe(lead(budget_min=500.0, budget_max=9000.0), "orcamento")
        assert conservador["fracao"] == inflado["fracao"], (
            "o teto anunciado não pode influenciar o score — é inflado"
        )

    def test_piso_estimado_e_pouco_mais_que_metade_do_piso_anunciado(self):
        # "R$ 500 - 1.300" promete, de verdade, ~R$ 275.
        assert detalhe(lead(budget_min=500.0, budget_max=1300.0), "orcamento")[
            "piso_estimado"
        ] == 275.0

    def test_a_curva_satura_nao_premia_inflacao(self):
        def f(minimo):
            return detalhe(lead(budget_min=minimo, budget_max=None), "orcamento")["fracao"]

        assert (f(500.0) - f(250.0)) > (f(4000.0) - f(2000.0))

    def test_menos_de_R250_e_tratado_como_sem_piso(self):
        d = detalhe(lead(budget_min=None, budget_max=250.0), "orcamento")
        assert d["origem"] == "sem piso ('menos de')"
        assert d["piso_estimado"] < 100

    def test_faixa_alta_com_piso_baixo_nao_engana(self):
        """"R$ 2.500 - 5.000" parece enorme, mas o que importa é o piso."""
        larga = detalhe(lead(budget_min=2500.0, budget_max=5000.0), "orcamento")["fracao"]
        estreita = detalhe(lead(budget_min=1000.0, budget_max=1200.0), "orcamento")["fracao"]
        assert 0 < larga - estreita < 0.25

    def test_abaixo_do_minimo_aceitavel_cai_forte(self):
        indigno = detalhe(lead(budget_min=200.0, budget_max=300.0), "orcamento")["fracao"]
        digno = detalhe(lead(budget_min=600.0, budget_max=900.0), "orcamento")["fracao"]
        assert digno > indigno * 1.8

    def test_sem_orcamento_nao_inventa_valor(self):
        d = detalhe(lead(budget_min=None, budget_max=None), "orcamento")
        assert "não informado" in d["motivo"]
        assert d["fracao"] == 0.5  # neutro, nem prêmio nem castigo


class TestConcorrencia:
    def test_menos_propostas_vale_mais(self):
        assert (
            detalhe(lead(bids_count=0), "concorrencia")["fracao"]
            > detalhe(lead(bids_count=15), "concorrencia")["fracao"]
        )

    def test_saturado_zera_o_modificador(self):
        assert detalhe(lead(bids_count=25), "concorrencia")["fracao"] == 0.0

    def test_desconhecido_e_neutro(self):
        assert detalhe(lead(bids_count=None), "concorrencia")["fracao"] == 0.5


class TestFrescor:
    def test_recem_publicado_vale_muito_mais(self):
        novo = detalhe(lead(posted_at=AGORA - timedelta(minutes=5)), "frescor")["fracao"]
        velho = detalhe(lead(posted_at=AGORA - timedelta(days=2)), "frescor")["fracao"]
        assert novo > velho

    def test_meia_vida_corta_o_modificador_pela_metade(self):
        c = cfg()
        agora = detalhe(lead(posted_at=AGORA), "frescor", c)["fracao"]
        meia = detalhe(
            lead(posted_at=AGORA - timedelta(hours=c.freshness_halflife_hours)), "frescor", c
        )["fracao"]
        assert meia == pytest.approx(agora / 2, abs=0.02)


class TestCliente:
    def test_cliente_bem_avaliado_vale_mais(self):
        bom = detalhe(
            lead(client_rating=5.0, client_paid_percent=90.0, client_projects_posted=20),
            "cliente",
        )["fracao"]
        ruim = detalhe(
            lead(client_rating=1.5, client_paid_percent=10.0, client_projects_posted=20),
            "cliente",
        )["fracao"]
        assert bom > ruim

    def test_cliente_novo_e_neutro_nao_punido(self):
        """14 dos 22 leads reais eram clientes com 1 projeto e 0 pagamentos.

        Isso é "sem histórico", não "cliente ruim" — punir seria descartar
        metade do mercado.
        """
        novo = detalhe(
            lead(client_rating=0.0, client_paid_percent=0.0, client_projects_posted=1),
            "cliente",
        )["fracao"]
        ruim = detalhe(
            lead(client_rating=1.0, client_paid_percent=5.0, client_projects_posted=20),
            "cliente",
        )["fracao"]
        assert novo > ruim

    def test_taxa_de_pagamento_so_conta_com_historico(self):
        # Um cliente com 1 projeto publicado e 0 pago não é sinal — é ruído.
        assert detalhe(
            lead(client_paid_percent=0.0, client_projects_posted=1), "cliente"
        )["fracao"] > 0


class TestBreakdownExplicavel:
    def test_o_card_consegue_mostrar_o_porque(self):
        _, b = score_lead(
            lead(
                title="Vídeo explicativo animado para SaaS",
                description="Somos uma empresa B2B e vamos lançar nosso produto.",
                skills=["Motion Graphics"],
                bids_count=2,
            ),
            cfg(),
            now=AGORA,
        )
        assert set(b) >= {"total", "classe", "orcamento", "concorrencia", "frescor", "cliente"}

        c = b["classe"]
        assert c["tipo"] == "explicativo"
        assert c["publico"] == "empresa"
        assert "saas" in c["termos_tipo"]
        assert c["lancamento"] is True
        assert c["pelo_titulo"] is True
        assert 0.0 <= c["posicao"] <= 1.0
        assert b["concorrencia"]["propostas"] == 2

    def test_score_fica_entre_0_e_100(self):
        casos = (
            lead(),
            lead(bids_count=100),
            lead(budget_max=999999.0),
            lead(title="Vídeo explicativo de SaaS", description="somos uma empresa"),
            lead(title="Vídeo do meu casamento"),
        )
        for inp in casos:
            assert 0 <= pontos(inp) <= 100
