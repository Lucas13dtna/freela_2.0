"""Classificação de briefings em INGLÊS, para a Upwork.

Os termos ingleses entram nas MESMAS listas do português, e não num sistema
paralelo. `classify_work` percorre `TIER_ORDER` e para no primeiro tier que casa;
dois léxicos independentes dariam duas classificações do mesmo texto — que é
exatamente o problema que a taxonomia unificada veio resolver (ver o cabeçalho
de `services/pricing.py`).

O caso que motivou tudo, medido em 08/09/2026 com a busca real: **"Gaming Video
Editor - Gaming Breakdowns"** era classificado como **"Explicativo / SaaS"** —
a banda mais alta, score 74. O léxico só tinha português e casava fragmentos
ingleses por acidente. E a classe não é enfeite: é portão do autopilot
(`auto_tiers`) e define a banda de score, então errá-la é aprovar o lead errado
para gastar 9 connects.

Duas coisas se testam aqui, e a segunda importa tanto quanto a primeira:

1. o inglês classifica certo;
2. **o português não mudou.** `test_taxonomy.py` e `test_scoring.py` passando sem
   uma linha de edição é o portão desta mudança — está lá, e aqui fica a checagem
   explícita de que os termos novos não invadiram os casos antigos.
"""

from __future__ import annotations

import pytest

from freela import config
from freela.config import DEFAULT_SETTINGS
from freela.services.taxonomy import ServiceTier, TaxonomyConfig, classify_work


@pytest.fixture
def taxonomia() -> TaxonomyConfig:
    return TaxonomyConfig(
        tier_terms=DEFAULT_SETTINGS["taxonomy_terms"],  # type: ignore[arg-type]
        business_terms=DEFAULT_SETTINGS["taxonomy_business_terms"],  # type: ignore[arg-type]
        person_terms=DEFAULT_SETTINGS["taxonomy_person_terms"],  # type: ignore[arg-type]
        launch_terms=DEFAULT_SETTINGS["taxonomy_launch_terms"],  # type: ignore[arg-type]
    )


@pytest.fixture
def classe(taxonomia):
    def _classe(titulo: str, descricao: str = ""):
        return classify_work(titulo, descricao, None, taxonomia)

    return _classe


class TestTitulosReaisDaUpwork:
    """Todos saíram da busca de 08/09/2026."""

    @pytest.mark.parametrize(
        "titulo, esperado",
        [
            # O caso que motivou a mudança.
            (
                "Gaming Video Editor - Gaming Breakdowns (Long-Term Opportunity)",
                ServiceTier.EDITING,
            ),
            ("Meta Ads Video Editor - High-Volume Solar Ad Creative", ServiceTier.EDITING),
            (
                "Short-Form Video / Reels Editor Needed for Retail Brand",
                ServiceTier.EDITING,
            ),
            ("Animated Product Explainer & Demo Video", ServiceTier.EXPLAINER),
            ("SaaS Product Demo & Motion Graphics Creator", ServiceTier.EXPLAINER),
            ("2D Animator (Remote, Full-Time)", ServiceTier.ANIMATED),
            (
                "Polish-Speaking Motion Designer for YouTube Property Videos",
                ServiceTier.ANIMATED,
            ),
        ],
    )
    def test_classifica_certo(self, classe, titulo, esperado):
        assert classe(titulo).tier is esperado

    def test_o_caso_que_motivou_a_mudanca(self, classe):
        """Antes: "Explicativo / SaaS", banda 82-100, score 74."""
        wc = classe("Gaming Video Editor - Gaming Breakdowns (Long-Term Opportunity)")
        assert wc.tier is not ServiceTier.EXPLAINER, (
            "voltou a cair na banda premium por acidente"
        )


class TestVetoPessoalEmIngles:
    def test_casamento_vence_o_termo_de_edicao(self, classe):
        """"Wedding video editor" tem "editor" no título e mesmo assim é pessoal.

        O veto pessoal roda ANTES da ordem de tiers, e é o que impede um
        casamento de entrar como trabalho de edição comercial.
        """
        assert classe("Wedding video editor needed for our special day").tier is (
            ServiceTier.PERSONAL
        )

    @pytest.mark.parametrize(
        "titulo",
        [
            "Birthday video for my daughter",
            "Graduation tribute video",
            "Save the date animation",
        ],
    )
    def test_outros_pessoais(self, classe, titulo):
        assert classe(titulo).tier is ServiceTier.PERSONAL


class TestPublicoEmIngles:
    def test_empresa(self, classe):
        wc = classe("Corporate training video for our company onboarding")
        assert wc.audience.value == "empresa"

    def test_pessoa(self, classe):
        wc = classe("Video editing", "This is for my wedding, a gift for my wife")
        assert wc.audience.value == "pessoa"

    def test_lancamento(self, classe):
        wc = classe("Explainer for our product launch", "we are launching next month")
        assert wc.launch_signal


class TestPortuguesIntacto:
    """A metade que mais importa: nada do PT mudou de classe."""

    @pytest.mark.parametrize(
        "titulo, esperado",
        [
            ("Vídeo explicativo para SaaS", ServiceTier.EXPLAINER),
            ("Animação 2D para campanha", ServiceTier.ANIMATED),
            ("Vídeo institucional da empresa", ServiceTier.INSTITUTIONAL),
            ("Edição de reels para Instagram", ServiceTier.EDITING),
            ("Vídeo de casamento", ServiceTier.PERSONAL),
        ],
    )
    def test_classes_em_portugues(self, classe, titulo, esperado):
        assert classe(titulo).tier is esperado

    def test_nenhum_termo_en_repetido_no_pt(self):
        """Duplicata não quebra nada, mas denuncia fusão feita duas vezes."""
        for tier, extras in config.TAXONOMY_TERMS_EN.items():
            lista = DEFAULT_SETTINGS["taxonomy_terms"][tier]  # type: ignore[index]
            for termo in extras:
                assert lista.count(termo) == 1, f"{tier}: {termo!r} duplicado"


class TestPoda:
    """Termo que casa em qualquer briefing não entra — a lição do "aplicativo".

    No v1, `aplicativo` era termo forte e uma animação de 6 segundos que
    mencionasse um app de passagem virava explicativo de R$ 1.500.
    """

    @pytest.mark.parametrize("proibido", ["video", "app", "demo", "clips", "project"])
    def test_termos_amplos_ficaram_de_fora(self, proibido):
        for extras in config.TAXONOMY_TERMS_EN.values():
            assert proibido not in extras, f"{proibido!r} casa em briefing demais"

    def test_video_generico_nao_vira_premium(self, classe):
        """Só "video" no título não pode alcançar a banda mais alta."""
        assert classe("Video needed").tier is not ServiceTier.EXPLAINER

    def test_mencao_de_passagem_a_app_nao_promove(self, classe):
        wc = classe("Short video ad", "we also have an app, but this is for ads")
        assert wc.tier is not ServiceTier.EXPLAINER
