"""Testes do valor da proposta.

O ponto que estes testes protegem é de POSICIONAMENTO, não de cálculo:
para trabalho premium, o Lucas propõe DELIBERADAMENTE acima da faixa que o
cliente anunciou. Um "conserto" bem-intencionado que travasse o valor dentro da
faixa destruiria isso em silêncio — e o app passaria a competir por preço num
trabalho em que ele não compete.
"""

from __future__ import annotations

from freela.services.pricing import BidRule, classify_and_price

REGRAS = [
    BidRule(
        name="Explicativo / SaaS / B2B",
        match_any=["saas", "b2b", "explicativo", "sistema", "crm"],
        amount=1500.0,
    ),
    BidRule(name="Institucional / VSL", match_any=["institucional", "vsl"], amount=1200.0),
    BidRule(
        name="Animação 2D / 3D / Motion",
        match_any=["animação", "motion", "2d", "3d"],
        amount=900.0,
    ),
    BidRule(
        name="Edição simples / Reels / Cortes",
        match_any=["reels", "cortes", "gameplay", "edição"],
        amount=400.0,
    ),
]
PADRAO = 600.0


def preco(titulo: str, descricao: str = "", teto: float | None = None):
    return classify_and_price(titulo, descricao, REGRAS, PADRAO, announced_max=teto)


class TestClassificacao:
    def test_explicativo_saas_pega_a_tabela_premium(self):
        d = preco("Vídeo explicativo para SaaS")
        assert d.amount == 1500.0
        assert d.rule == "Explicativo / SaaS / B2B"

    def test_edicao_de_reels_pega_a_tabela_de_volume(self):
        d = preco("Edição de reels e cortes")
        assert d.amount == 400.0

    def test_animacao_sem_contexto_de_negocio_fica_no_meio(self):
        d = preco("Animação 2D para música")
        assert d.amount == 900.0

    def test_a_primeira_regra_que_casa_vence(self):
        # "Animação explicativa para nossa plataforma SaaS" casa com AMBAS as
        # regras. A premium vem primeiro na lista e deve vencer — senão o
        # trabalho mais valioso seria precificado como o mais barato.
        d = preco("Animação explicativa para nosso SaaS")
        assert d.amount == 1500.0
        assert d.rule == "Explicativo / SaaS / B2B"

    def test_o_briefing_tambem_classifica(self):
        # Título genérico, mas o cliente diz no briefing que é uma SaaS B2B.
        d = preco(
            "Preciso de um vídeo",
            descricao="Somos uma empresa B2B e queremos apresentar nosso sistema.",
        )
        assert d.amount == 1500.0

    def test_sem_regra_casada_usa_o_padrao(self):
        d = preco("Trabalho não classificado")
        assert d.amount == PADRAO
        assert d.rule == "Padrão"


class TestPosicionamento:
    """O valor NÃO é travado na faixa anunciada. Isso é a estratégia."""

    def test_propoe_acima_da_faixa_anunciada_no_trabalho_premium(self):
        # O cliente pediu um explicativo animado por "até R$ 500". O Lucas
        # propõe R$ 1.500 assim mesmo: ele não compete por preço nesse trabalho.
        # Quem não pode pagar se auto-elimina.
        d = preco("Vídeo explicativo animado para SaaS", teto=500.0)
        assert d.amount == 1500.0, "o valor não pode ser rebaixado para caber na faixa"
        assert d.above_announced_range is True
        assert d.announced_max == 500.0

    def test_sinaliza_quando_esta_acima_mas_nao_trata_como_erro(self):
        d = preco("Vídeo explicativo para SaaS", teto=500.0)
        # `above_announced_range` é INFORMAÇÃO para a UI, não um bloqueio.
        assert d.above_announced_range is True
        assert d.amount > 0

    def test_dentro_da_faixa_nao_sinaliza(self):
        d = preco("Vídeo explicativo para SaaS", teto=3000.0)
        assert d.above_announced_range is False

    def test_faixa_desconhecida_nao_inventa_sinalizacao(self):
        d = preco("Vídeo explicativo para SaaS", teto=None)
        assert d.above_announced_range is False


class TestTermosCasamComoPalavra:
    def test_nao_casa_pedaco_de_palavra(self):
        regras = [BidRule(name="Premium", match_any=["crm"], amount=1500.0)]
        d = classify_and_price("Vídeo sobre crmzinho", "", regras, PADRAO)
        assert d.rule == "Padrão"

    def test_ignora_acento_e_caixa(self):
        d = preco("VÍDEO DE ANIMAÇÃO")
        assert d.amount == 900.0


class TestTrabalhoPorHora:
    """A Workana publica projetos cotados POR HORA ("Menos de R$ 80 / hora").

    Propor um valor fechado ali é um erro categórico. O app se RECUSA a decidir
    e manda para revisão, em vez de chutar um número sem sentido.
    """

    def test_nao_propoe_valor_fechado_em_trabalho_por_hora(self):
        d = classify_and_price(
            "Produtor Audiovisual para Redes Sociais",
            "",
            REGRAS,
            PADRAO,
            announced_max=230.0,
            hourly=True,
        )
        assert d.needs_review is True
        assert d.amount == 0.0
        assert "hora" in (d.review_reason or "").lower()

    def test_trabalho_por_projeto_segue_normal(self):
        d = classify_and_price(
            "Vídeo explicativo para SaaS", "", REGRAS, PADRAO, hourly=False
        )
        assert d.needs_review is False
        assert d.amount == 1500.0

