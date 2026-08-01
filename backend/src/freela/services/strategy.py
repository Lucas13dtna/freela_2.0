"""Monta a configuração de scoring.

O que MUDOU aqui: o scoring já calibrou a própria exigência pelo ritmo em
relação à meta de receita do mês — adiantado ficava seletivo, atrasado
perdoava. Essa realimentação dependia da tabela de projetos, que se mudou para
a MoveSet Metrics; e manter o Freela consultando o financeiro de outro app só
para apertar um expoente não valia o acoplamento.

O score agora pontua pelo que este app enxerga sozinho: afinidade, orçamento,
concorrência, frescor e reputação do cliente.
"""

from __future__ import annotations

from sqlmodel import Session

from freela.db.session import get_setting
from freela.services.pricing import BidDecision, BidRule, classify_and_price
from freela.services.scoring import ScoreConfig, ScoreWeights


def build_bid_rules(session: Session) -> tuple[list[BidRule], float]:
    """As regras de valor e o valor padrão, vindos de `settings`."""
    raw = get_setting(session, "bid_rules") or []
    rules = [BidRule.from_dict(r) for r in raw]
    default = float(get_setting(session, "bid_default_amount") or 0)
    return rules, default


def price_for(session: Session, lead) -> BidDecision:
    """Quanto propor neste lead."""
    rules, default = build_bid_rules(session)
    return classify_and_price(
        title=lead.title,
        description=lead.description,
        rules=rules,
        default_amount=default,
        announced_max=lead.budget_max,
        hourly=getattr(lead, "budget_hourly", False),
    )


def build_score_config(session: Session) -> ScoreConfig:
    return ScoreConfig(
        weights=ScoreWeights(
            affinity=int(get_setting(session, "score_weight_affinity")),
            budget=int(get_setting(session, "score_weight_budget")),
            competition=int(get_setting(session, "score_weight_competition")),
            freshness=int(get_setting(session, "score_weight_freshness")),
            client=int(get_setting(session, "score_weight_client")),
        ),
        strong_terms=list(get_setting(session, "score_strong_terms") or []),
        weak_terms=list(get_setting(session, "score_weak_terms") or []),
        commodity_terms=list(get_setting(session, "score_commodity_terms") or []),
        freshness_halflife_hours=float(get_setting(session, "score_freshness_halflife_hours")),
        competition_saturation=int(get_setting(session, "score_competition_saturation")),
        budget_floor_ratio=float(get_setting(session, "budget_floor_ratio")),
        min_acceptable_price=float(get_setting(session, "min_acceptable_price")),
    )
