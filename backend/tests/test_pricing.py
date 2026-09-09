"""Testes do valor da proposta.

O ponto que estes testes protegem é de POSICIONAMENTO, não de cálculo:
para trabalho premium, o Lucas propõe DELIBERADAMENTE acima da faixa que o
cliente anunciou. Um "conserto" bem-intencionado que travasse o valor dentro da
faixa destruiria isso em silêncio — e o app passaria a competir por preço num
trabalho em que ele não compete.

O que MUDOU: o preço não tem mais léxico próprio. Ele consulta o tier que a
taxonomia detectou, e por isso os testes de "que termo casa com o quê" moraram
daqui para `test_taxonomy.py`. O que resta aqui é o que é responsabilidade do
preço: a tabela por tier, o posicionamento acima da faixa, e a recusa em chutar
valor em trabalho por hora.
"""

from __future__ import annotations

import pytest

from freela.config import DEFAULT_SETTINGS
from freela.services.pricing import SERVICE_PHRASES, price_for_class
from freela.services.taxonomy import (
    ServiceTier,
    TaxonomyConfig,
    classify_work,
)

VALORES: dict[str, float] = DEFAULT_SETTINGS["bid_amounts_by_tier"]  # type: ignore[assignment]
PADRAO = 600.0


@pytest.fixture
def taxonomia() -> TaxonomyConfig:
    return TaxonomyConfig(
        tier_terms=DEFAULT_SETTINGS["taxonomy_terms"],  # type: ignore[arg-type]
        business_terms=DEFAULT_SETTINGS["taxonomy_business_terms"],  # type: ignore[arg-type]
        person_terms=DEFAULT_SETTINGS["taxonomy_person_terms"],  # type: ignore[arg-type]
        launch_terms=DEFAULT_SETTINGS["taxonomy_launch_terms"],  # type: ignore[arg-type]
    )


@pytest.fixture
def preco(taxonomia):
    def _preco(
        titulo,
        descricao="",
        teto=None,
        hourly=False,
        valores=None,
        taxas=None,
        moeda="BRL",
    ):
        wc = classify_work(titulo, descricao, None, taxonomia)
        return price_for_class(
            wc,
            valores if valores is not None else VALORES,
            PADRAO,
            teto,
            hourly,
            hourly_rates_by_tier=taxas,
            currency=moeda,
        )

    return _preco


class TestTabelaPorTier:
    def test_explicativo_saas_pega_a_tabela_premium(self, preco):
        d = preco("Vídeo explicativo para SaaS")
        assert d.amount == 1500.0

    def test_edicao_de_reels_pega_a_tabela_de_volume(self, preco):
        assert preco("Edição de reels e cortes").amount == 400.0

    def test_animacao_sem_contexto_de_negocio_fica_no_meio(self, preco):
        assert preco("Animação 2D para música").amount == 900.0

    def test_institucional_custa_mais_que_animado(self, preco):
        """O preço NÃO segue a ordem do ranking, e isso é deliberado.

        Animado ranqueia acima de institucional (é o ofício dele), mas
        institucional tem âncora de mercado mais alta. O ranking mede o quanto
        ele quer o trabalho; o preço mede quanto aquele tipo de vídeo vale.
        """
        assert preco("Vídeo institucional").amount > preco("Animação 2D para música").amount

    def test_o_trabalho_mais_valioso_nao_e_precificado_como_o_mais_barato(self, preco):
        # "Animação explicativa para nosso SaaS" é as duas coisas. A taxonomia
        # resolve pelo tier mais valioso, e o preço segue.
        d = preco("Animação explicativa para nosso SaaS")
        assert d.amount == 1500.0

    def test_o_briefing_tambem_classifica(self, preco):
        d = preco(
            "Preciso de um vídeo animado",
            "Somos uma empresa B2B e queremos apresentar nosso software.",
        )
        assert d.amount == 1500.0

    def test_tier_sem_valor_configurado_usa_o_padrao(self, preco):
        d = preco("Vídeo explicativo para SaaS", valores={})
        assert d.amount == PADRAO
        assert d.rule == "Padrão"

    def test_o_rotulo_da_regra_e_o_da_classe(self, preco):
        assert preco("Vídeo explicativo para SaaS").rule == "Explicativo / SaaS"

    def test_todo_tier_tem_valor_e_frase_de_servico(self):
        """Nenhum tier pode cair no fallback por esquecimento no config."""
        for tier in ServiceTier:
            assert tier.value in VALORES, tier
            assert SERVICE_PHRASES.get(tier), tier


class TestPosicionamento:
    """O valor NÃO é travado na faixa anunciada. Isso é a estratégia."""

    def test_propoe_acima_da_faixa_anunciada_no_trabalho_premium(self, preco):
        # O cliente pediu um explicativo animado por "até R$ 500". O Lucas
        # propõe R$ 1.500 assim mesmo: ele não compete por preço nesse trabalho.
        # Quem não pode pagar se auto-elimina.
        d = preco("Vídeo explicativo animado para SaaS", teto=500.0)
        assert d.amount == 1500.0, "o valor não pode ser rebaixado para caber na faixa"
        assert d.above_announced_range is True
        assert d.announced_max == 500.0

    def test_sinaliza_quando_esta_acima_mas_nao_trata_como_erro(self, preco):
        d = preco("Vídeo explicativo para SaaS", teto=500.0)
        # `above_announced_range` é INFORMAÇÃO para a UI, não um bloqueio.
        assert d.above_announced_range is True
        assert d.amount > 0

    def test_dentro_da_faixa_nao_sinaliza(self, preco):
        assert preco("Vídeo explicativo para SaaS", teto=3000.0).above_announced_range is False

    def test_faixa_desconhecida_nao_inventa_sinalizacao(self, preco):
        assert preco("Vídeo explicativo para SaaS", teto=None).above_announced_range is False


class TestPorHoraSemTaxaConfigurada:
    """Sem tabela de valor/hora, o app continua se recusando a decidir.

    Propor um valor FECHADO num projeto cotado por hora é um erro categórico, e
    isso não mudou. O que mudou é a conclusão: a recusa deixou de ser a única
    resposta possível e passou a ser o caso "não sei" — quando não há taxa
    configurada para aquele tier. Ver `TestPorHoraComTaxaConfigurada`.
    """

    def test_nao_propoe_valor_fechado_em_trabalho_por_hora(self, preco):
        d = preco("Produtor Audiovisual para Redes Sociais", teto=230.0, hourly=True)
        assert d.needs_review is True
        assert d.amount == 0.0
        assert "hora" in (d.review_reason or "").lower()

    def test_por_hora_vence_ate_o_trabalho_premium(self, preco):
        # A recusa é categórica: nem um explicativo de SaaS escapa dela.
        assert preco("Vídeo explicativo para SaaS", hourly=True).needs_review is True

    def test_trabalho_por_projeto_segue_normal(self, preco):
        d = preco("Vídeo explicativo para SaaS", hourly=False)
        assert d.needs_review is False
        assert d.amount == 1500.0
        assert d.is_hourly is False

    def test_a_recusa_diz_o_que_configurar(self, preco):
        """"Decida manualmente" sem dizer onde configurar é um beco sem saída."""
        motivo = (preco("Edição de reels", hourly=True).review_reason or "").lower()
        assert "ajustes" in motivo or "configure" in motivo


class TestPorHoraComTaxaConfigurada:
    """Com tabela de valor/hora, o app responde a pergunta CERTA.

    A pergunta errada era "qual o preço fechado deste projeto?", e recusar-se a
    respondê-la estava certo. A certa é "quanto vale a minha hora neste tipo de
    trabalho?" — e essa tem resposta.

    Motivada pela Upwork, onde metade das vagas é por hora: mandar todas para
    revisão manual esvaziaria a automação justamente na plataforma que ela foi
    criada para atender.
    """

    TAXAS = {"explicativo": 120.0, "edicao": 55.0}

    def test_usa_a_taxa_do_tier(self, preco):
        d = preco("Vídeo explicativo para SaaS", hourly=True, taxas=self.TAXAS)
        assert d.needs_review is False
        assert d.amount == 120.0
        assert d.is_hourly is True

    def test_tier_sem_taxa_ainda_cai_em_revisao(self, preco):
        """"Não sei" e "não se aplica" são coisas diferentes."""
        d = preco("Vídeo institucional para empresa", hourly=True, taxas=self.TAXAS)
        assert d.needs_review is True

    def test_a_regra_diz_que_e_por_hora(self, preco):
        """Sem isto, "US$ 120" na tela é indistinguível de um preço fechado."""
        d = preco("Vídeo explicativo para SaaS", hourly=True, taxas=self.TAXAS)
        assert "hora" in d.rule.lower()

    def test_compara_taxa_com_taxa_anunciada(self, preco):
        """Comparar valor/hora com valor/hora é legítimo — diferente de comparar
        um preço fechado com uma taxa, que não significa nada."""
        d = preco(
            "Vídeo explicativo para SaaS", hourly=True, teto=80.0, taxas=self.TAXAS
        )
        assert d.above_announced_range is True

    def test_carrega_a_moeda(self, preco):
        d = preco(
            "Vídeo explicativo para SaaS", hourly=True, taxas=self.TAXAS, moeda="USD"
        )
        assert d.currency == "USD"


class TestMoedaNoPrecoFechado:
    def test_moeda_acompanha_a_decisao(self, preco):
        assert preco("Vídeo explicativo para SaaS", moeda="USD").currency == "USD"

    def test_brl_e_o_default(self, preco):
        assert preco("Vídeo explicativo para SaaS").currency == "BRL"
