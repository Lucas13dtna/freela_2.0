"""O ranking do Contra: explicativo de produto > vídeo em geral > o que não é vídeo.

Pedido do Lucas em 01/10/2026. O Contra lista trabalho de TODO tipo (logo,
site, UI, copy), e o léxico de tipos foi escrito para plataformas que já chegam
filtradas por vídeo — lá "saas" significa "vídeo para uma SaaS". Medido nas
147 vagas reais do Contra: "Brand Identity Designer for SaaS Project" pontuava
74 (explicativo) e um redator de artigo B2B, 93; os editores de vídeo ficavam
abaixo de web designers.

Os títulos e papéis abaixo são de vagas REAIS do Contra, do banco no dia.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.config import DEFAULT_SETTINGS
from freela.db.session import _migrate_banda_nao_video, get_setting, set_setting
from freela.services.scoring import ScoreConfig, ScoreInput, score_lead
from freela.services.taxonomy import ServiceTier, TaxonomyConfig, classify_work


def _taxonomia(require_video: bool) -> TaxonomyConfig:
    return TaxonomyConfig(
        tier_terms=DEFAULT_SETTINGS["taxonomy_terms"],  # type: ignore[arg-type]
        business_terms=DEFAULT_SETTINGS["taxonomy_business_terms"],  # type: ignore[arg-type]
        person_terms=DEFAULT_SETTINGS["taxonomy_person_terms"],  # type: ignore[arg-type]
        launch_terms=DEFAULT_SETTINGS["taxonomy_launch_terms"],  # type: ignore[arg-type]
        require_video=require_video,
        video_title_terms=list(config.VIDEO_TITLE_TERMS),
        video_role_terms=list(config.VIDEO_ROLE_TERMS),
    )


def _tier(titulo: str, papeis: list[str], require_video: bool = True) -> ServiceTier:
    return classify_work(titulo, "", papeis, _taxonomia(require_video)).tier


NAO_VIDEO = [
    ("Freelance B2B Content Specialist for Insights Article (First of Many)",
     ["Content Writer", "Copywriter", "AI Content Editor"]),
    ("Brand Identity Designer for SaaS Project", ["Brand Designer", "Graphic Designer", "Figma"]),
    ("SaaS Landing Page Designer", ["UI Designer", "Web Designer", "Figma"]),
    ("Logomark Designer for consumer healthcare startup", ["Logo Designer", "Figma"]),
    ("Wix Studio Developer: Figma-to-Web Build", ["Web Developer", "Figma", "Wix Studio"]),
    # Papel de vídeo em SEGUNDO lugar não basta: é trabalho de marca.
    ("Brand Identity Designer (B2B SaaS Rebrand) - STARTING NEXT WEEK",
     ["Brand Designer", "Motion Designer", "Figma"]),
    ("Experienced Web Designer for Mobile-First Design Project", ["UI Designer", "Motion Designer"]),
]

VIDEO = [
    ("Motion Designer for SaaS Launch Videos", ["Motion Designer", "Video Editor"]),
    ("Short-Form Video Editor for Instagram Reels and TikTok", ["Video Editor"]),
    # Sem termo no título: o PAPEL PRINCIPAL decide.
    ("Mascot and Character Designer for Kids App", ["2D Animator", "Motion Designer"]),
    ("Part-Time - Podcast Creative Assistant", ["Video Editor", "Video Producer"]),
    ("Higgsfield Brand Film Creator for Luxury Travel App", ["AI Video Producer", "Motion Designer"]),
]


class TestPortaoDeVideo:
    @pytest.mark.parametrize(("titulo", "papeis"), NAO_VIDEO)
    def test_nao_e_video(self, titulo, papeis):
        assert _tier(titulo, papeis) is ServiceTier.NON_VIDEO

    @pytest.mark.parametrize(("titulo", "papeis"), VIDEO)
    def test_e_video(self, titulo, papeis):
        assert _tier(titulo, papeis) is not ServiceTier.NON_VIDEO

    def test_explicativo_de_produto_continua_no_topo(self):
        assert (
            _tier("Freelance Illustrator/Animator for B2B SaaS Explainer Video", ["Animator"])
            is ServiceTier.EXPLAINER
        )

    def test_content_editor_nao_e_video(self):
        """`editor` solto ficou fora do léxico de título de propósito."""
        assert _tier("Content Editor for Blog", ["Content Writer"]) is ServiceTier.NON_VIDEO

    def test_desligado_nada_muda(self):
        """A Workana e a Upwork não têm o portão: lá a busca já é de vídeo, e
        "saas" no título continua significando explicativo."""
        assert (
            _tier("Brand Identity Designer for SaaS Project", ["Brand Designer"],
                  require_video=False)
            is not ServiceTier.NON_VIDEO
        )

    def test_so_o_contra_tem_o_portao(self):
        assert config.PLATFORMS_REQUIRE_VIDEO == frozenset({"contra"})


class TestOrdem:
    def _score(self, titulo: str, papeis: list[str]) -> int:
        cfg = ScoreConfig(taxonomy=_taxonomia(True), bands=DEFAULT_SETTINGS["score_bands"])  # type: ignore[arg-type]
        return score_lead(ScoreInput(title=titulo, skills=papeis), cfg)[0]

    def test_explicativo_video_e_nao_video(self):
        explicativo = self._score("Motion Designer for SaaS Launch Videos", ["Motion Designer"])
        edicao = self._score("Freelance Short-Form Video Editor", ["Video Editor"])
        marca = self._score("Brand Identity Designer for SaaS Project", ["Brand Designer"])
        assert explicativo > edicao > marca

    def test_qualquer_video_fica_acima_de_qualquer_nao_video(self):
        """Por construção das bandas: o teto de `nao_video` (8) fica abaixo do
        piso de toda banda de vídeo profissional (edição começa em 20)."""
        bandas = DEFAULT_SETTINGS["score_bands"]
        teto_nao_video = max(v[1] for k, v in bandas.items() if k.startswith("nao_video:"))
        pisos_video = [
            v[0] for k, v in bandas.items()
            if not k.startswith(("nao_video:", "pessoal:"))
        ]
        assert teto_nao_video < min(pisos_video)


class TestMigracao:
    @pytest.fixture
    def session(self):
        engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
        SQLModel.metadata.create_all(engine)
        with Session(engine) as s:
            yield s

    def test_acrescenta_as_bandas_sem_tocar_nas_outras(self, session):
        """`score_bands` já gravado no banco não ganha chave nova sozinho —
        sem a migração, `nao_video` cairia na banda neutra (26-40)."""
        set_setting(session, "score_bands", {"edicao:empresa": [30, 45],
                                             "nao_video:empresa": [1, 2]})
        _migrate_banda_nao_video(session)
        bandas = get_setting(session, "score_bands")
        assert bandas["edicao:empresa"] == [30, 45]  # o seu ajuste fica
        assert bandas["nao_video:empresa"] == [1, 2]  # idem
        assert bandas["nao_video:indefinido"] == [0, 8]


# ---------------------------------------------------------------------------
# Idade (02/10/2026): o Contra mostra vagas de semanas, e o frescor sozinho não
# distinguia uma de 3 dias de uma de 30 — um explicativo de um mês seguia no
# topo. A penalidade por idade atravessa a banda.
# ---------------------------------------------------------------------------

from datetime import datetime, timedelta  # noqa: E402

from freela.services.scoring import age_penalty  # noqa: E402

AGORA = datetime(2026, 10, 2, 12, 0)


def _cfg_idade(**kw) -> ScoreConfig:
    return ScoreConfig(age_penalty=40.0, age_grace_days=3.0, age_full_days=21.0, **kw)


@pytest.mark.parametrize(
    "dias, esperado",
    [(0, 0.0), (3, 0.0), (12, 20.0), (21, 40.0), (40, 40.0)],
)
def test_penalidade_linear_entre_carencia_e_cheia(dias, esperado):
    inp = ScoreInput(posted_at=AGORA - timedelta(days=dias))
    pontos, _ = age_penalty(inp, _cfg_idade(), AGORA)
    assert pontos == pytest.approx(esperado)


def test_sem_data_ou_sem_penalidade_nao_pune():
    assert age_penalty(ScoreInput(), _cfg_idade(), AGORA)[0] == 0.0
    inp = ScoreInput(posted_at=AGORA - timedelta(days=30))
    assert age_penalty(inp, ScoreConfig(), AGORA)[0] == 0.0  # global é zero


def test_vaga_velha_do_tipo_certo_cai_abaixo_da_fresca():
    """O caso real: 'Motion Designer for SaaS Launch Videos', 32 dias,
    pontuava 90 e ficava no topo."""
    cfg = _cfg_idade(
        bands=dict(DEFAULT_SETTINGS["score_bands"]),  # type: ignore[arg-type]
        taxonomy=_taxonomia(require_video=True),
    )
    titulo = "Motion Designer for SaaS Launch Videos"
    velha, bd = score_lead(ScoreInput(title=titulo, posted_at=AGORA - timedelta(days=32)), cfg, AGORA)
    fresca, _ = score_lead(ScoreInput(title=titulo, posted_at=AGORA - timedelta(days=1)), cfg, AGORA)
    assert fresca - velha >= 35
    assert bd["frescor"]["penalidade_idade"] == 40.0


def test_migracao_semeia_so_o_contra_e_nao_sobrescreve():
    from freela.db.session import _migrate_idade_contra, get_platform_setting, set_platform_setting

    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        set_platform_setting(s, "contra", "score_age_penalty", 25.0)  # calibrado à mão
        _migrate_idade_contra(s)
        assert get_platform_setting(s, "contra", "score_age_penalty") == 25.0
        assert get_platform_setting(s, "contra", "score_age_full_days") == 21.0
        assert get_platform_setting(s, "workana", "score_age_penalty") == 0.0
