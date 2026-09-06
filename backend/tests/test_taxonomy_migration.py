"""A conversão do ranking por soma ponderada para o ranking por bandas.

O banco é a fonte da verdade depois do primeiro seed, e `_seed_settings` NÃO
sobrescreve chave existente. Sem esta migração, a instalação do Lucas ficaria
com os pesos e os léxicos velhos gravados e agora ignorados em silêncio — que é
o pior dos dois mundos: os Ajustes mostrariam controles que não fazem nada.

O que se preserva são os VALORES de proposta, que ele calibra com os números
reais dele. Os pesos e os léxicos não se convertem: "afinidade vale 35 de 100" e
"a classe escolhe uma banda" são modelos diferentes.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine

from freela.config import DEFAULT_SETTINGS
from freela.db.models import Setting
from freela.db.session import _migrate_taxonomy


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        yield s


#: Como o banco de uma instalação existente estava, com o Lucas já tendo
#: ajustado o explicativo de R$ 1.500 para R$ 1.800.
_BID_RULES_ANTIGO = [
    {"name": "Explicativo / SaaS / B2B", "match_any": ["saas"], "amount": 1800.0},
    {"name": "Institucional / VSL", "match_any": ["institucional"], "amount": 1200.0},
    {"name": "Animação 2D / 3D / Motion", "match_any": ["animação"], "amount": 950.0},
    {"name": "Edição simples / Reels / Cortes", "match_any": ["reels"], "amount": 400.0},
    {"name": "Locução / Narração", "match_any": ["locução"], "amount": 300.0},
]

_ORFAS = [
    ("score_weight_affinity", 35),
    ("score_weight_budget", 20),
    ("score_weight_competition", 20),
    ("score_weight_freshness", 15),
    ("score_weight_client", 10),
    ("score_strong_terms", ["saas", "b2b"]),
    ("score_weak_terms", ["animação"]),
    ("score_commodity_terms", ["reels", "casamento"]),
    ("bid_rules", _BID_RULES_ANTIGO),
    ("bid_rules_locucao_removed", True),
]


def _seed_instalacao_antiga(session):
    for chave, valor in _ORFAS:
        session.add(Setting(key=chave, value=valor))
    session.commit()


def _valor(session, chave):
    row = session.get(Setting, chave)
    return row.value if row else None


class TestConversaoDosValores:
    def test_preserva_os_valores_que_o_lucas_ja_ajustou(self, session):
        _seed_instalacao_antiga(session)
        _migrate_taxonomy(session)
        session.commit()

        valores = _valor(session, "bid_amounts_by_tier")
        assert valores["explicativo"] == 1800.0
        assert valores["animado"] == 950.0
        assert valores["institucional"] == 1200.0
        assert valores["edicao"] == 400.0

    def test_o_tier_sem_regra_antiga_fica_com_o_default(self, session):
        _seed_instalacao_antiga(session)
        _migrate_taxonomy(session)
        session.commit()

        valores = _valor(session, "bid_amounts_by_tier")
        padrao = DEFAULT_SETTINGS["bid_amounts_by_tier"]
        assert valores["pessoal"] == padrao["pessoal"]
        assert valores["indefinido"] == padrao["indefinido"]

    def test_locucao_nao_vira_um_tier(self, session):
        """Ela já vinha sendo removida por uma migração anterior.

        No desenho novo, locução é `edicao` — e o valor de R$ 300 dela não pode
        sobrescrever o de edição, que o usuário configurou de propósito.
        """
        _seed_instalacao_antiga(session)
        _migrate_taxonomy(session)
        session.commit()

        valores = _valor(session, "bid_amounts_by_tier")
        assert "locução" not in valores
        assert valores["edicao"] == 400.0

    def test_instalacao_nova_nao_estraga_os_defaults(self, session):
        """Banco vazio: nada a converter, e nada a inventar."""
        _migrate_taxonomy(session)
        session.commit()
        assert _valor(session, "bid_amounts_by_tier") is None

    def test_bid_rules_corrompido_nao_derruba_a_migracao(self, session):
        session.add(Setting(key="bid_rules", value=["lixo", 42, {"sem": "nome"}]))
        session.commit()

        _migrate_taxonomy(session)
        session.commit()
        assert _valor(session, "bid_rules") is None


class TestLimpezaDasOrfas:
    def test_as_chaves_mortas_saem_do_banco(self, session):
        """`PATCH /settings` rejeita chave desconhecida com 400.

        Deixá-las gravadas faria um `GET /settings` anunciar ajustes que não
        fazem mais nada, e uma UI que as reenviasse levaria 400.
        """
        _seed_instalacao_antiga(session)
        _migrate_taxonomy(session)
        session.commit()

        for chave, _ in _ORFAS:
            assert _valor(session, chave) is None, chave

    def test_nao_toca_em_chave_que_continua_valendo(self, session):
        _seed_instalacao_antiga(session)
        session.add(Setting(key="min_acceptable_price", value=400.0))
        session.add(Setting(key="bid_default_amount", value=700.0))
        session.commit()

        _migrate_taxonomy(session)
        session.commit()

        assert _valor(session, "min_acceptable_price") == 400.0
        assert _valor(session, "bid_default_amount") == 700.0


class TestIdempotencia:
    def test_roda_uma_vez_so(self, session):
        _seed_instalacao_antiga(session)
        _migrate_taxonomy(session)
        session.commit()

        # O usuário reajusta o valor nos Ajustes; a migração não pode
        # atropelá-lo numa próxima abertura do app.
        row = session.get(Setting, "bid_amounts_by_tier")
        row.value = {**row.value, "explicativo": 2200.0}
        session.add(row)
        session.commit()

        _migrate_taxonomy(session)
        session.commit()
        assert _valor(session, "bid_amounts_by_tier")["explicativo"] == 2200.0

    def test_deixa_o_marcador(self, session):
        _migrate_taxonomy(session)
        session.commit()
        assert _valor(session, "taxonomy_migrated_v1") is True
