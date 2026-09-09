"""A concorrência pesa mais onde a proposta CUSTA.

Pedido do Lucas em 08/09/2026: "preciso usar meus bids apenas em projetos que
ainda não têm centenas de propostas, então o número de propostas deve ser um
peso para a classificação".

O detalhe que decide o desenho: os modificadores (frescor, concorrência,
cliente, orçamento) só reordenam DENTRO da banda da classe. Aumentar o peso da
concorrência, sozinho, **não atende ao pedido** — um explicativo de SaaS
saturado continuaria acima de uma edição fresca, porque a banda é escolhida
antes de qualquer modificador entrar. E é exatamente essa ordem que faz gastar
connects à toa.

Daí a `competition_penalty`: pontos descontados do TOTAL, atravessando a banda.
Zero por padrão — a Workana continua pontuando como sempre, porque lá a conexão
é barata e a banda da classe é a informação que importa.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela import config
from freela.db.models import Platform
from freela.db.session import (
    _migrate_concorrencia_upwork,
    get_platform_setting,
    set_setting,
)
from freela.services import strategy
from freela.services.scoring import ScoreConfig, ScoreInput, score_lead


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.add(Platform(id=2, name="upwork", currency="USD"))
        for chave, valor in config.DEFAULT_SETTINGS.items():
            set_setting(s, chave, valor)
        s.commit()
        yield s


def entrada(bids: int | None, titulo="Animated explainer video for our SaaS") -> ScoreInput:
    return ScoreInput(
        title=titulo,
        description="animated explainer video for a B2B software platform",
        bids_count=bids,
    )


class TestAPenalidadeAtravessaABanda:
    """O que um peso maior, sozinho, não conseguiria fazer."""

    def test_saturado_perde_pontos_de_verdade(self):
        cfg = ScoreConfig(competition_saturation=12, competition_penalty=25.0)
        limpo, _ = score_lead(entrada(0), cfg)
        saturado, _ = score_lead(entrada(60), cfg)
        assert limpo - saturado >= 25, f"{limpo} vs {saturado}"

    def test_sem_penalidade_a_diferenca_e_pequena(self):
        """A prova de que o pedido exigia um mecanismo novo.

        Só com os modificadores, a distância entre um projeto virgem e um
        saturado cabe dentro da banda — e a banda de um explicativo de SaaS
        começa alto.
        """
        cfg = ScoreConfig(competition_saturation=12, competition_penalty=0.0)
        limpo, _ = score_lead(entrada(0), cfg)
        saturado, _ = score_lead(entrada(60), cfg)
        assert limpo - saturado < 25

    def test_um_bom_saturado_cai_abaixo_de_um_pior_limpo(self):
        """O pedido, dito em uma frase: não gastar connect em projeto lotado.

        Um explicativo de SaaS (banda alta) com 50+ propostas tem que ficar
        ABAIXO de uma edição de vídeo (banda baixa) recém-publicada.
        """
        cfg = ScoreConfig(competition_saturation=12, competition_penalty=25.0)
        bom_lotado, _ = score_lead(entrada(60), cfg)
        pior_livre, _ = score_lead(
            entrada(1, "Video editor for short reels and cuts"), cfg
        )
        assert bom_lotado < pior_livre, f"lotado {bom_lotado} >= livre {pior_livre}"

    def test_sem_concorrencia_conhecida_nao_pune(self):
        """`bids_count` nulo vale 0.5 — desconhecido não é o mesmo que lotado,
        e punir a ausência de dado enterraria todo lead cuja faixa não foi
        lida."""
        cfg = ScoreConfig(competition_saturation=12, competition_penalty=25.0)
        desconhecido, det = score_lead(entrada(None), cfg)
        limpo, _ = score_lead(entrada(0), cfg)
        assert desconhecido > limpo - 25
        assert det["concorrencia"]["penalidade"] < 25


class TestNaoRegressaoDaWorkana:
    """Zero por padrão. Este é o teste que permite a mudança existir."""

    def test_o_default_e_sem_penalidade(self):
        assert ScoreConfig().competition_penalty == 0.0

    def test_a_pontuacao_padrao_nao_muda_com_a_concorrencia_no_total(self):
        cfg = ScoreConfig()
        _, det = score_lead(entrada(60), cfg)
        assert det["concorrencia"]["penalidade"] == 0.0

    def test_o_global_continua_zero(self, session):
        assert config.DEFAULT_SETTINGS["score_competition_penalty"] == 0.0


class TestOBreakdownExplica:
    def test_a_queda_aparece_no_detalhamento(self):
        """Sem isto, um lead que caiu 25 pontos não teria como explicar de onde
        veio a queda — e a tela mostra o breakdown justamente para não haver
        score mágico."""
        cfg = ScoreConfig(competition_saturation=12, competition_penalty=25.0)
        _, det = score_lead(entrada(60), cfg)
        assert det["concorrencia"]["penalidade"] == 25.0


class TestAMigracao:
    def test_semeia_so_a_upwork(self, session):
        _migrate_concorrencia_upwork(session)
        session.commit()

        assert get_platform_setting(session, "upwork", "score_competition_penalty") == 25.0
        assert get_platform_setting(session, "upwork", "score_competition_saturation") == 30
        assert (
            get_platform_setting(session, "upwork", "score_modifier_weights")[
                "concorrencia"
            ]
            == 45
        )

    def test_a_workana_continua_no_global(self, session):
        _migrate_concorrencia_upwork(session)
        session.commit()

        assert get_platform_setting(session, "workana", "score_competition_penalty") == 0.0
        assert get_platform_setting(session, "workana", "score_competition_saturation") == 20

    def test_nao_sobrescreve_calibragem_existente(self, session):
        from freela.db.session import set_platform_setting

        set_platform_setting(session, "upwork", "score_competition_penalty", 5.0)
        session.commit()
        _migrate_concorrencia_upwork(session)
        session.commit()

        assert get_platform_setting(session, "upwork", "score_competition_penalty") == 5.0


class TestOConfigPorPlataforma:
    def test_a_upwork_recebe_os_ajustes_dela(self, session):
        _migrate_concorrencia_upwork(session)
        session.commit()

        cfg = strategy.build_score_config(session, "upwork")
        assert cfg.competition_penalty == 25.0
        assert cfg.competition_saturation == 30
        assert cfg.modifiers.competition == 45

    def test_a_workana_recebe_o_global(self, session):
        _migrate_concorrencia_upwork(session)
        session.commit()

        cfg = strategy.build_score_config(session, "workana")
        assert cfg.competition_penalty == 0.0
        assert cfg.modifiers.competition == 30

    def test_sem_plataforma_cai_no_global(self, session):
        """A assinatura antiga continua válida — é o que mantém os testes de
        pontuação existentes passando sem uma edição."""
        _migrate_concorrencia_upwork(session)
        session.commit()
        assert strategy.build_score_config(session).competition_penalty == 0.0


class TestScoreEDadoDerivado:
    """O score não é um fato gravado: é recalculado a partir dos ajustes.

    O sintoma que motivou (09/09/2026): a penalidade de concorrência foi
    semeada, os ajustes estavam certos no banco, e a tela continuava mostrando
    projetos com 50 propostas no topo — porque os scores gravados eram os de
    antes. Configurar e não ver efeito é o modo de falha que este app documenta
    ter pago caro mais de uma vez.

    A correção é repontuar na ABERTURA, além do botão "Repontuar": uma migração
    que muda a pontuação roda em `init_db`, e sem isso o efeito dela só
    apareceria na próxima busca.
    """

    def _lead(self, session, platform_id, bids, titulo):
        from freela.db.models import Lead

        item = Lead(
            platform_id=platform_id,
            external_id=f"x{platform_id}{titulo}",
            title=titulo,
            description="animated explainer video for a B2B software platform",
            bids_count=bids,
            score=95,  # o score VELHO, de antes da penalidade existir
        )
        session.add(item)
        session.commit()
        session.refresh(item)
        return item

    def test_repontuar_derruba_o_lead_saturado(self, session):
        from freela.services import leads as leads_service

        _migrate_concorrencia_upwork(session)
        lotado = self._lead(session, 2, 50, "Explainer video for our SaaS")
        session.commit()

        leads_service.rescore_all(session)
        session.refresh(lotado)
        assert lotado.score < 95, "o score velho sobreviveu ao repontuar"

    def test_usa_o_config_da_plataforma_de_cada_lead(self, session):
        """Repontuar tudo com um config só devolveria os leads da Upwork ao
        ranking antigo — em silêncio, e logo depois de um botão que promete o
        contrário."""
        from freela.services import leads as leads_service

        _migrate_concorrencia_upwork(session)
        up = self._lead(session, 2, 50, "Explainer video for our SaaS")
        wk = self._lead(session, 1, 50, "Video explicativo para SaaS")
        session.commit()

        leads_service.rescore_all(session)
        session.refresh(up)
        session.refresh(wk)

        assert (up.score_breakdown or {})["concorrencia"]["penalidade"] == 25.0
        assert (wk.score_breakdown or {})["concorrencia"]["penalidade"] == 0.0

    def test_e_idempotente_no_mesmo_instante(self, session):
        """Duas passadas seguidas dão o mesmo número. Se não dessem, o score
        estaria dependendo de algo além dos ajustes e do lead."""
        from freela.services import leads as leads_service

        _migrate_concorrencia_upwork(session)
        item = self._lead(session, 2, 10, "Explainer video for our SaaS")
        session.commit()

        leads_service.rescore_all(session)
        session.refresh(item)
        primeiro = item.score
        leads_service.rescore_all(session)
        session.refresh(item)
        assert item.score == primeiro
