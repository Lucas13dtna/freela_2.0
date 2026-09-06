"""Testes da classificação do trabalho.

Estes testes rodam contra o LÉXICO DE PRODUÇÃO (`config.DEFAULT_SETTINGS`), não
contra listas sintéticas. É de propósito: o valor aqui não está em provar que
`classify_work` sabe percorrer uma lista — está em provar que os termos reais que
o Lucas vai ver no app classificam os briefings reais do jeito certo. Um termo
ambíguo adicionado ao config quebra a suíte, que é exatamente o que se quer.
"""

from __future__ import annotations

import pytest

from freela.config import DEFAULT_SETTINGS
from freela.services.taxonomy import (
    Audience,
    ServiceTier,
    TaxonomyConfig,
    classify_work,
)


@pytest.fixture
def cfg() -> TaxonomyConfig:
    return TaxonomyConfig(
        tier_terms=DEFAULT_SETTINGS["taxonomy_terms"],  # type: ignore[arg-type]
        business_terms=DEFAULT_SETTINGS["taxonomy_business_terms"],  # type: ignore[arg-type]
        person_terms=DEFAULT_SETTINGS["taxonomy_person_terms"],  # type: ignore[arg-type]
        launch_terms=DEFAULT_SETTINGS["taxonomy_launch_terms"],  # type: ignore[arg-type]
    )


def classe(cfg, titulo, descricao="", skills=None, projetos=None):
    return classify_work(titulo, descricao, skills, cfg, projetos)


class TestTier:
    def test_explicativo_de_saas_e_o_trabalho_ideal(self, cfg):
        c = classe(cfg, "Vídeo explicativo animado para SaaS")
        assert c.tier is ServiceTier.EXPLAINER

    def test_a_classe_mais_valiosa_que_casa_vence(self, cfg):
        """Um "vídeo institucional animado" é um animado.

        O título casa em dois tiers; a detecção percorre em ordem de valor e
        para no primeiro. Sem isso, a ordem de escrita da lista no config
        decidiria a classificação por acidente.
        """
        c = classe(cfg, "Vídeo institucional animado para a empresa")
        assert c.tier is ServiceTier.ANIMATED

    def test_o_titulo_manda_sobre_a_descricao(self, cfg):
        """O título diz o que o trabalho É; a descrição divaga."""
        c = classe(
            cfg,
            "Edição de cortes para o canal",
            "podemos incluir uma animação de abertura em motion graphics",
        )
        assert c.tier is ServiceTier.EDITING
        assert c.from_title

    def test_a_descricao_decide_quando_o_titulo_cala(self, cfg):
        c = classe(cfg, "Preciso de um freelancer", "quero um vídeo institucional da loja")
        assert c.tier is ServiceTier.INSTITUTIONAL
        assert not c.from_title

    def test_sem_sinal_nenhum_fica_indefinido(self, cfg):
        c = classe(cfg, "Projeto de vídeo", "orçamento a combinar")
        assert c.tier is ServiceTier.UNKNOWN


class TestUpgradeExplicativo:
    def test_animado_com_briefing_de_saas_sobe_para_explicativo(self, cfg):
        """"Somos uma startup B2B" é ouro mesmo com título genérico."""
        c = classe(
            cfg,
            "Preciso de um vídeo animado",
            "somos uma startup B2B de logística e queremos apresentar nosso software",
        )
        assert c.tier is ServiceTier.EXPLAINER
        assert c.upgraded

    def test_edicao_para_uma_saas_continua_sendo_edicao(self, cfg):
        """O caso que derrubou uma versão anterior do scoring.

        Editar reels para uma SaaS é trabalho de volume, não explicativo. Só
        `animado` e `institucional` sobem — `edicao` nunca.
        """
        c = classe(
            cfg,
            "Edição de reels",
            "somos uma empresa de SaaS e precisamos de cortes para o Instagram",
        )
        assert c.tier is ServiceTier.EDITING
        assert not c.upgraded

    def test_nao_sobe_sem_cliente_empresa(self, cfg):
        c = classe(cfg, "Vídeo animado", "quero algo no estilo explicativo")
        assert c.tier is ServiceTier.ANIMATED


class TestVetoPessoal:
    @pytest.mark.parametrize(
        "titulo",
        [
            "Vídeo animado para meu casamento",
            "Animação estilo anime para o meu canal",
            "Vídeo para o TCC da faculdade",
            "Motion graphics para a festa de aniversário",
            "Edição de gameplay para o canal",
        ],
    )
    def test_projetos_pessoais_sao_vetados(self, cfg, titulo):
        assert classe(cfg, titulo).tier is ServiceTier.PERSONAL

    def test_o_veto_perde_para_evidencia_lexical_de_empresa(self, cfg):
        """"Evento da nossa empresa" não pode afundar por causa de uma palavra.

        É o falso positivo que a lista antiga tinha: `evento` estava em
        `commodity_terms` e derrubava qualquer institucional corporativo.
        """
        c = classe(
            cfg,
            "Vídeo institucional para a festa de fim de ano",
            "somos uma empresa de tecnologia e queremos registrar o evento anual",
        )
        assert c.tier is ServiceTier.INSTITUTIONAL

    def test_o_veto_ignora_o_dossie_do_cliente(self, cfg):
        """Só evidência LEXICAL de empresa salva do veto.

        Um cliente com muitos projetos publicados vira "empresa" pelo desempate
        do dossiê — mas isso NÃO pode resgatar um casamento. Senão bastaria um
        contratante frequente para o pior tipo de projeto subir de banda.
        """
        c = classe(cfg, "Vídeo do meu casamento", projetos=40)
        assert c.tier is ServiceTier.PERSONAL


class TestPublico:
    def test_empresa_pelo_lexico(self, cfg):
        c = classe(cfg, "Vídeo explicativo", "somos uma empresa de logística")
        assert c.audience is Audience.BUSINESS

    def test_pessoa_pelo_lexico(self, cfg):
        c = classe(cfg, "Vídeo animado", "é para meu canal, uso pessoal")
        assert c.audience is Audience.PERSON

    def test_sem_sinal_fica_indefinido_e_nao_chuta(self, cfg):
        """A descrição da listagem vem TRUNCADA pela Workana.

        Ausência de sinal quase sempre quer dizer "não li o briefing inteiro",
        não "é pessoa física". Chutar aqui empurraria metade dos leads para a
        banda errada.
        """
        c = classe(cfg, "Vídeo animado 2D", "preciso de um vídeo de 30 segundos")
        assert c.audience is Audience.UNKNOWN

    def test_o_dossie_desempata_para_cima(self, cfg):
        c = classe(cfg, "Vídeo animado 2D", "preciso de um vídeo", projetos=12)
        assert c.audience is Audience.BUSINESS

    def test_o_lado_com_mais_sinais_vence(self, cfg):
        c = classe(
            cfg,
            "Vídeo institucional",
            "somos uma empresa e nossos clientes pediram; o presente é para o time",
        )
        assert c.audience is Audience.BUSINESS


class TestConfianca:
    def test_titulo_e_lancamento_aumentam_a_confianca(self, cfg):
        forte = classe(
            cfg,
            "Vídeo explicativo de SaaS para o lançamento",
            "somos uma startup e vamos lançar nosso produto",
        )
        fraco = classe(cfg, "Preciso de vídeo", "talvez algo explicativo")
        assert forte.confidence > fraco.confidence

    def test_confianca_fica_entre_zero_e_um(self, cfg):
        for titulo in ("Vídeo explicativo de SaaS B2B com CRM e ERP", "", "asdf"):
            assert 0.0 <= classe(cfg, titulo).confidence <= 1.0


class TestCasamentoDeTermos:
    def test_nao_casa_pedaco_de_palavra(self, cfg):
        """O bug clássico: "demo" casando dentro de "demonstração de gameplay".

        A fronteira de palavra é o que impede o falso positivo silencioso — o
        pior tipo, porque sobe um lead ruim sem ninguém perceber.
        """
        c = classe(cfg, "Preciso de um vídeo", "gravação de crmzinho e softwarezinho")
        assert c.tier is ServiceTier.UNKNOWN

    def test_casa_sem_acento_e_sem_caixa(self, cfg):
        assert classe(cfg, "VIDEO EXPLICATIVO PARA SAAS").tier is ServiceTier.EXPLAINER
        assert classe(cfg, "video animacao 2d").tier is ServiceTier.ANIMATED

    def test_skills_da_workana_nao_decidem_o_tier(self, cfg):
        """A Workana etiqueta quase todo projeto de vídeo com "Animação".

        Incluindo edição de gameplay. Se as skills entrassem no tier, metade do
        trabalho de volume viraria animação.
        """
        c = classe(
            cfg,
            "Edição de cortes para YouTube",
            "cortes semanais",
            skills=["Animação", "Motion Graphics", "After Effects"],
        )
        assert c.tier is ServiceTier.EDITING
