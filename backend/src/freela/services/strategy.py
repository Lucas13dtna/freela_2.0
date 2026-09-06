"""Monta a configuração de scoring e preço a partir de `settings`.

O que MUDOU aqui, em duas etapas:

1. O scoring já calibrou a própria exigência pelo ritmo em relação à meta de
   receita do mês — adiantado ficava seletivo, atrasado perdoava. Essa
   realimentação dependia da tabela de projetos, que se mudou para a MoveSet
   Metrics; manter o Freela consultando o financeiro de outro app só para
   apertar um expoente não valia o acoplamento.

2. A classificação do trabalho era feita DUAS vezes, por dois léxicos
   independentes: um decidia o ranking, outro decidia o preço, e eles já
   divergiam. Agora `build_taxonomy` monta um léxico só, e tanto `price_for`
   quanto `build_score_config` bebem dele.

O score pontua pelo que este app enxerga sozinho: a classe do trabalho
(tipo × público), concorrência, frescor, reputação do cliente e orçamento.
"""

from __future__ import annotations

from sqlmodel import Session

from freela.db.session import get_setting
from freela.services.pricing import BidDecision, price_for_class
from freela.services.scoring import ModifierWeights, ScoreConfig
from freela.services.taxonomy import TaxonomyConfig, WorkClass, classify_work


def build_taxonomy(session: Session) -> TaxonomyConfig:
    """Os léxicos de classificação. Uma verdade só, para score e preço."""
    termos = get_setting(session, "taxonomy_terms") or {}
    return TaxonomyConfig(
        tier_terms={str(k): [str(t) for t in (v or [])] for k, v in termos.items()},
        business_terms=list(get_setting(session, "taxonomy_business_terms") or []),
        person_terms=list(get_setting(session, "taxonomy_person_terms") or []),
        launch_terms=list(get_setting(session, "taxonomy_launch_terms") or []),
    )


def classify_lead(session: Session, lead) -> WorkClass:
    """A classe deste lead, pelo léxico gravado nos Ajustes."""
    return classify_work(
        title=lead.title,
        description=lead.description,
        skills=getattr(lead, "skills", None),
        cfg=build_taxonomy(session),
        client_projects_posted=getattr(lead, "client_projects_posted", None),
    )


def price_for(session: Session, lead, work_class: WorkClass | None = None) -> BidDecision:
    """Quanto propor neste lead.

    `work_class` evita reclassificar quando quem chama já classificou — a rota
    monta o `LeadOut` com uma classificação só, usada para o score e o preço.
    """
    wc = work_class or classify_lead(session, lead)
    return price_for_class(
        work_class=wc,
        amounts_by_tier={
            str(k): float(v)
            for k, v in (get_setting(session, "bid_amounts_by_tier") or {}).items()
        },
        default_amount=float(get_setting(session, "bid_default_amount") or 0),
        announced_max=lead.budget_max,
        hourly=getattr(lead, "budget_hourly", False),
    )


def build_score_config(session: Session) -> ScoreConfig:
    pesos = get_setting(session, "score_modifier_weights") or {}
    bandas = get_setting(session, "score_bands") or {}
    return ScoreConfig(
        modifiers=ModifierWeights(
            freshness=int(pesos.get("frescor", 35)),
            competition=int(pesos.get("concorrencia", 30)),
            client=int(pesos.get("cliente", 20)),
            budget=int(pesos.get("orcamento", 15)),
        ),
        taxonomy=build_taxonomy(session),
        bands={str(k): [float(v[0]), float(v[1])] for k, v in bandas.items() if len(v) == 2},
        freshness_halflife_hours=float(get_setting(session, "score_freshness_halflife_hours")),
        competition_saturation=int(get_setting(session, "score_competition_saturation")),
        budget_floor_ratio=float(get_setting(session, "budget_floor_ratio")),
        min_acceptable_price=float(get_setting(session, "min_acceptable_price")),
    )
