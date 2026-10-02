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

from freela import config
from freela.db.session import get_platform_setting, get_setting
from freela.services.pricing import BidDecision, price_for_class
from freela.services.scoring import ModifierWeights, ScoreConfig
from freela.services.taxonomy import TaxonomyConfig, WorkClass, classify_work


def build_taxonomy(session: Session, platform: str | None = None) -> TaxonomyConfig:
    """Os léxicos de classificação. Uma verdade só, para score e preço.

    Com `platform`, liga o portão de vídeo onde ele vale
    (`config.PLATFORMS_REQUIRE_VIDEO`).
    """
    termos = get_setting(session, "taxonomy_terms") or {}
    return TaxonomyConfig(
        require_video=platform in config.PLATFORMS_REQUIRE_VIDEO,
        video_title_terms=list(config.VIDEO_TITLE_TERMS),
        video_role_terms=list(config.VIDEO_ROLE_TERMS),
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
        cfg=build_taxonomy(session, platform_of(session, lead)),
        client_projects_posted=getattr(lead, "client_projects_posted", None),
    )


def platform_of(session: Session, lead) -> str:
    """O nome da plataforma deste lead, para ler os ajustes dela.

    Defensivo de propósito: os testes montam `Lead` solto, sem linha em
    `platforms`, e um preço que estoura porque a FK não resolveu seria um jeito
    ruim de descobrir isso.
    """
    from freela.db.models import Platform

    pid = getattr(lead, "platform_id", None)
    if pid is None:
        return ""
    plataforma = session.get(Platform, pid)
    return plataforma.name if plataforma else ""


def price_for(session: Session, lead, work_class: WorkClass | None = None) -> BidDecision:
    """Quanto propor neste lead.

    `work_class` evita reclassificar quando quem chama já classificou — a rota
    monta o `LeadOut` com uma classificação só, usada para o score e o preço.

    Os valores são lidos POR PLATAFORMA: a tabela em reais da Workana não serve
    para a Upwork, que cobra em dólar e tem outra âncora de mercado. Sem
    override, `get_platform_setting` devolve o global — que é exatamente o
    comportamento anterior.
    """
    wc = work_class or classify_lead(session, lead)
    plataforma = platform_of(session, lead)

    def ajuste(chave):
        return get_platform_setting(session, plataforma, chave) if plataforma else get_setting(session, chave)

    return price_for_class(
        work_class=wc,
        amounts_by_tier={
            str(k): float(v) for k, v in (ajuste("bid_amounts_by_tier") or {}).items()
        },
        default_amount=float(ajuste("bid_default_amount") or 0),
        announced_max=lead.budget_max,
        hourly=getattr(lead, "budget_hourly", False),
        hourly_rates_by_tier={
            str(k): float(v) for k, v in (ajuste("hourly_rates_by_tier") or {}).items()
        },
        currency=getattr(lead, "currency", None) or "BRL",
    )


def build_score_config(session: Session, platform: str | None = None) -> ScoreConfig:
    """Os ajustes de pontuação, opcionalmente os DESTA plataforma.

    Os fatores de concorrência são por plataforma porque o custo de errar é: na
    Workana a conexão é barata e sem teto, e a banda da classe é a informação
    que importa; na Upwork a proposta custa 9 connects de um saldo de 32, e um
    projeto saturado é dinheiro jogado fora por melhor que seja o tipo dele.

    Sem `platform`, tudo cai no global — que é o comportamento de sempre e o
    que mantém os testes de pontuação existentes válidos sem uma edição.
    """

    def ajuste(chave):
        if platform:
            return get_platform_setting(session, platform, chave)
        return get_setting(session, chave)

    pesos = ajuste("score_modifier_weights") or {}
    bandas = get_setting(session, "score_bands") or {}
    return ScoreConfig(
        modifiers=ModifierWeights(
            freshness=int(pesos.get("frescor", 35)),
            competition=int(pesos.get("concorrencia", 30)),
            client=int(pesos.get("cliente", 20)),
            budget=int(pesos.get("orcamento", 15)),
        ),
        taxonomy=build_taxonomy(session, platform),
        bands={str(k): [float(v[0]), float(v[1])] for k, v in bandas.items() if len(v) == 2},
        freshness_halflife_hours=float(get_setting(session, "score_freshness_halflife_hours")),
        competition_saturation=int(ajuste("score_competition_saturation")),
        competition_penalty=float(ajuste("score_competition_penalty") or 0.0),
        age_penalty=float(ajuste("score_age_penalty") or 0.0),
        age_grace_days=float(ajuste("score_age_grace_days") or 0.0),
        age_full_days=float(ajuste("score_age_full_days") or 0.0),
        budget_floor_ratio=float(get_setting(session, "budget_floor_ratio")),
        min_acceptable_price=float(get_setting(session, "min_acceptable_price")),
    )
