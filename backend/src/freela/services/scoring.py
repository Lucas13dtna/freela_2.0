"""Lead scoring por BANDAS.

O v1 tinha uma busca binária de substring: se qualquer uma das 18 keywords
aparecesse no título ou na descrição, o projeto era "destaque". O v2 trocou isso
por uma soma ponderada de cinco componentes explicáveis — melhor, mas com um
defeito estrutural que só aparece olhando os pesos somados:

    afinidade 35  |  orçamento 20 + concorrência 20 + frescor 15 + cliente 10 = 65

O TIPO DE TRABALHO valia menos que as CIRCUNSTÂNCIAS. Na prática isso queria
dizer que um casamento recém-publicado, sem concorrência e com cliente 5★
ganhava uns 45 pontos de graça e passava na frente de um explicativo de SaaS
publicado há 8 horas com 12 propostas. A penalidade de commodity existia, mas
mexia só nos 35 da afinidade — os outros 65 seguiam intactos.

Aqui a lógica se inverte. A CLASSE do trabalho (ver `taxonomy.classify_work`)
escolhe uma BANDA — um piso e um teto de score. Tudo o mais só decide a posição
dentro dela:

    final = piso + (teto − piso) × qualidade

Consequência, que é o ponto: as circunstâncias ordenam, mas nunca invertem a
hierarquia. Um explicativo animado para uma empresa lançando um SaaS não sai do
topo por estar velho, concorrido e mal pago. Um casamento não sobe por estar
fresquinho.

Duas ideias que sobrevivem do desenho anterior e continuam valendo:

1. **O score prioriza, não barra.** Conexão é barata para o Lucas, então o custo
   de se candidatar é baixo. O score responde "o que faço primeiro", não "posso
   me candidatar". Nada some da lista por causa do score.

2. **O breakdown é gravado e mostrado no card.** Você vê POR QUE um lead pontuou
   87 — a classe, a banda, os termos que a decidiram — e pode discordar.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from freela.services.taxonomy import (
    Audience,
    ServiceTier,
    TaxonomyConfig,
    WorkClass,
    classify_work,
)


@dataclass(slots=True)
class ModifierWeights:
    """Peso RELATIVO dos fatores circunstanciais, dentro da banda.

    O orçamento é de propósito o menor de todos. A faixa anunciada na Workana é
    majoritariamente ficção — os clientes publicam o valor que a plataforma
    sugere e não se prendem a ele. Ele ainda entra, porque um piso de R$ 3.000
    diz *alguma* coisa; só não pode reordenar a lista.
    """

    freshness: int = 35
    competition: int = 30
    client: int = 20
    budget: int = 15

    @property
    def total(self) -> int:
        return self.freshness + self.competition + self.client + self.budget


#: Quanto da posição na banda vem da CONFIANÇA na classificação (o resto vem das
#: circunstâncias). Um explicativo com "saas" e "explicativo" no título e sinal
#: de lançamento merece ficar acima de um explicativo detectado por um termo
#: solto perdido na descrição — mesmo que o segundo esteja mais fresco.
CONFIDENCE_SHARE = 0.4

#: Banda de quem não casou em nenhuma banda configurada. Espelha
#: `indefinido:indefinido`: um lead que o app não soube classificar não deve ser
#: nem promovido nem enterrado.
FALLBACK_BAND: tuple[float, float] = (26.0, 40.0)


@dataclass(slots=True)
class ScoreInput:
    """Tudo que o scoring precisa. Nada de banco, nada de navegador."""

    title: str = ""
    description: str = ""
    skills: list[str] = field(default_factory=list)
    budget_min: float | None = None
    budget_max: float | None = None
    bids_count: int | None = None
    posted_at: datetime | None = None
    client_rating: float | None = None
    client_paid_percent: float | None = None
    client_projects_posted: int | None = None


@dataclass(slots=True)
class ScoreConfig:
    modifiers: ModifierWeights = field(default_factory=ModifierWeights)
    taxonomy: TaxonomyConfig = field(default_factory=TaxonomyConfig)

    #: "tier:publico" -> [piso, teto]. Vem de `settings["score_bands"]`.
    bands: dict[str, list[float]] = field(default_factory=dict)

    freshness_halflife_hours: float = 6.0
    competition_saturation: int = 20

    #: Pontos descontados do total quando a concorrência está SATURADA.
    #:
    #: Diferente dos modificadores, que só reordenam DENTRO da banda: este sai
    #: do total e portanto atravessa bandas. Existe porque na Upwork a proposta
    #: custa dinheiro — 9 connects de um saldo de 32 —, e ali "o projeto é do
    #: tipo que eu quero" deixa de bastar: um explicativo de SaaS com 50+
    #: propostas é pior aposta que uma edição fresca com duas.
    #:
    #: ZERO por padrão, e isso é a não-regressão: a Workana continua pontuando
    #: exatamente como antes, porque lá a conexão é barata e sem teto, e a
    #: banda da classe é a informação que importa.
    competition_penalty: float = 0.0

    # ---- Idade ----
    #: Pontos descontados do total quando a vaga ficou VELHA. Como a
    #: penalidade de concorrência, sai do total e atravessa a banda.
    #:
    #: Existe porque o frescor não distingue o velho do muito velho: com meia-
    #: vida de 6h ele já está em ~0 com dois dias, e uma vaga de 3 dias empata
    #: com uma de 30. Dentro da banda isso não mudava nada — um explicativo de
    #: SaaS de um mês seguia no topo, embora quase certamente já tenha fechado.
    #: Pedido do Lucas em 02/10/2026, olhando a lista do Contra: 78 de 146
    #: vagas tinham mais de 14 dias.
    #:
    #: Linear: nada até `age_grace_days`, a penalidade cheia a partir de
    #: `age_full_days`. ZERO por padrão — a Workana e a Upwork listam por
    #: recência e quase não mostram vaga velha; o Contra recebe um valor de
    #: verdade por `platform_settings`.
    age_penalty: float = 0.0
    age_grace_days: float = 3.0
    age_full_days: float = 21.0

    # ---- Orçamento ----
    #: O projeto rende, na prática, um pouco mais que METADE do piso anunciado.
    #: O teto da faixa é inflado e é ignorado.
    budget_floor_ratio: float = 0.55
    #: Abaixo disso o trabalho não compensa.
    min_acceptable_price: float = 250.0

    def band_for(self, wc: WorkClass) -> tuple[float, float]:
        """A banda desta classe, com degraus de fallback.

        Tenta `tier:publico`, depois `tier:indefinido` (o público é o eixo mais
        fácil de errar), depois a banda neutra. Nunca estoura por uma chave
        ausente: uma banda que o usuário apagou dos Ajustes não pode derrubar a
        busca inteira.
        """
        for chave in (wc.band_key, f"{wc.tier.value}:{Audience.UNKNOWN.value}"):
            faixa = self.bands.get(chave)
            if faixa and len(faixa) == 2:
                piso, teto = float(faixa[0]), float(faixa[1])
                return (piso, teto) if teto >= piso else (teto, piso)
        return FALLBACK_BAND


def score_budget(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """Fração 0–1 pelo PISO real, não pelo teto anunciado.

    A curva satura: um piso de R$ 2.000 é ótimo, mas um de R$ 4.000 não vale o
    dobro — porque, na prática, o valor anunciado não se sustenta e a negociação
    real acontece depois. Premiar números altos seria premiar inflação.
    """
    piso, motivo = expected_floor(inp, cfg)

    if piso is None:
        return 0.5, {"motivo": motivo}

    minimo = max(cfg.min_acceptable_price, 1.0)
    razao = piso / minimo

    # Curva saturante: razão 1 -> 0.45 | 2 -> 0.63 | 4 -> 0.77 | 8 -> 0.87.
    # Nunca chega a 1.0 — não existe orçamento anunciado bom o bastante para
    # valer nota cheia, dado que o número é pouco confiável.
    bruto = razao / (razao + 1.2)

    # Abaixo do mínimo aceitável, cai forte.
    if piso < minimo:
        bruto *= 0.5

    return bruto, {
        "piso_estimado": round(piso, 0),
        "faixa_anunciada": f"{inp.budget_min}-{inp.budget_max}",
        "minimo_aceitavel": minimo,
        "origem": motivo,
        "nota": "o teto anunciado é ignorado — é inflado",
    }


def expected_floor(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float | None, str]:
    """O piso REAL que o projeto tende a render.

    A faixa anunciada na Workana é majoritariamente ficção: o cliente publica
    "R$ 2.500 - 5.000" e quer pagar R$ 100. O TETO não significa nada e é
    descartado.

    O único sinal confiável é um piso: o projeto rende, na prática, um pouco
    mais que metade do piso anunciado. Então:

        "R$ 500 - 1.300"  -> piso real ~ R$ 275
        "R$ 2.500 - 5.000" -> piso real ~ R$ 1.375
        "Menos de R$ 250"  -> faixa é [0, 250]; não há piso. Assume-se pouco.
    """
    if inp.budget_min is not None and inp.budget_min > 0:
        return inp.budget_min * cfg.budget_floor_ratio, "piso da faixa"

    if inp.budget_max is not None and inp.budget_max > 0:
        # "Menos de R$ X": a faixa começa em zero. O piso é desconhecido e baixo.
        # Usa uma fração pequena do teto, apenas para não zerar o componente.
        return inp.budget_max * cfg.budget_floor_ratio * 0.5, "sem piso ('menos de')"

    return None, "orçamento não informado"


def score_competition(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """Poucas propostas concorrentes = muito mais valioso."""
    if inp.bids_count is None:
        return 0.5, {"motivo": "nº de propostas desconhecido"}

    bruto = max(0.0, 1.0 - (inp.bids_count / cfg.competition_saturation))
    return bruto, {"propostas": inp.bids_count, "saturacao": cfg.competition_saturation}


def score_freshness(
    inp: ScoreInput, cfg: ScoreConfig, now: datetime | None = None
) -> tuple[float, dict[str, Any]]:
    """Chegar cedo é a alavanca nº1. Decaimento exponencial por meia-vida."""
    if inp.posted_at is None:
        return 0.5, {"motivo": "data desconhecida"}

    now = now or datetime.now()
    horas = max(0.0, (now - inp.posted_at).total_seconds() / 3600.0)
    bruto = 0.5 ** (horas / cfg.freshness_halflife_hours)
    return bruto, {"horas_desde_publicacao": round(horas, 1)}


def score_client(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """Qualidade do cliente.

    A NOTA é o sinal principal (é o pior cenário que o Lucas identifica). A taxa
    de pagamento entra como proxy de "esse cliente realmente contrata alguém" —
    quem publica e nunca paga costuma estar só sondando preço, e a proposta ali
    é esforço desperdiçado. Não é risco de calote: na Workana o valor é
    confirmado antes do início.
    """
    detalhes: dict[str, Any] = {}
    componentes: list[float] = []

    if inp.client_rating is not None:
        detalhes["nota"] = inp.client_rating
        if inp.client_projects_posted in (None, 0):
            componentes.append(0.5)  # sem histórico: neutro, não punir
        elif inp.client_rating == 0 and inp.client_projects_posted <= 1:
            componentes.append(0.5)  # cliente novo, ainda sem avaliação
        else:
            componentes.append(min(1.0, inp.client_rating / 5.0))

    if inp.client_paid_percent is not None:
        detalhes["taxa_pagamento"] = inp.client_paid_percent
        detalhes["projetos_publicados"] = inp.client_projects_posted
        if inp.client_projects_posted and inp.client_projects_posted >= 3:
            # Só é sinal quando há histórico suficiente.
            componentes.append(inp.client_paid_percent / 100.0)
        else:
            componentes.append(0.5)

    if not componentes:
        return 0.5, {"motivo": "sem dossiê do cliente"}

    return sum(componentes) / len(componentes), detalhes


def age_penalty(
    inp: ScoreInput, cfg: ScoreConfig, now: datetime | None = None
) -> tuple[float, float | None]:
    """(pontos a descontar, dias desde a publicação). Sem data, não pune."""
    if cfg.age_penalty <= 0 or inp.posted_at is None:
        return 0.0, None
    now = now or datetime.now()
    dias = max(0.0, (now - inp.posted_at).total_seconds() / 86400.0)
    janela = max(cfg.age_full_days - cfg.age_grace_days, 0.001)
    fracao = min(1.0, max(0.0, (dias - cfg.age_grace_days) / janela))
    return cfg.age_penalty * fracao, dias


def classify(inp: ScoreInput, cfg: ScoreConfig) -> WorkClass:
    """A classe deste lead. Mesma chamada que o pricing usa — uma verdade só."""
    return classify_work(
        title=inp.title,
        description=inp.description,
        skills=inp.skills,
        cfg=cfg.taxonomy,
        client_projects_posted=inp.client_projects_posted,
    )


def score_lead(
    inp: ScoreInput,
    cfg: ScoreConfig | None = None,
    now: datetime | None = None,
    work_class: WorkClass | None = None,
) -> tuple[int, dict[str, Any]]:
    """Score 0–100 com breakdown explicável.

    `work_class` pode ser passado por quem já classificou (a rota classifica uma
    vez e usa a mesma resposta para o score e para o preço) — evita refazer o
    casamento de termos duas vezes por lead.
    """
    cfg = cfg or ScoreConfig()
    wc = work_class or classify(inp, cfg)
    piso, teto = cfg.band_for(wc)

    f_orc, d_or = score_budget(inp, cfg)
    f_con, d_co = score_competition(inp, cfg)
    f_fre, d_fr = score_freshness(inp, cfg, now)
    f_cli, d_cl = score_client(inp, cfg)

    w = cfg.modifiers
    if w.total > 0:
        circunstancias = (
            f_fre * w.freshness + f_con * w.competition + f_cli * w.client + f_orc * w.budget
        ) / w.total
    else:
        circunstancias = 0.5

    posicao = CONFIDENCE_SHARE * wc.confidence + (1 - CONFIDENCE_SHARE) * circunstancias
    posicao = max(0.0, min(1.0, posicao))
    total = piso + (teto - piso) * posicao

    # A penalidade por concorrência, que ATRAVESSA a banda.
    #
    # Proporcional ao quanto a concorrência já saturou: `f_con == 1` (ninguém
    # se candidatou) não desconta nada, `f_con == 0` (saturado) desconta tudo.
    # Aplicada depois da banda de propósito — dentro dela, um projeto do tipo
    # certo com 50+ propostas continuaria acima de um do tipo pior com duas, e
    # é exatamente essa ordem que faz gastar connects à toa.
    penalidade = cfg.competition_penalty * (1.0 - f_con)
    total -= penalidade

    # A penalidade por IDADE, também depois da banda — ver
    # `ScoreConfig.age_penalty`.
    penalidade_idade, dias = age_penalty(inp, cfg, now)
    total -= penalidade_idade

    breakdown = {
        "total": round(total, 1),
        "classe": {
            "tipo": wc.tier.value,
            "rotulo": wc.label,
            "publico": wc.audience.value,
            "banda": [piso, teto],
            "posicao": round(posicao, 3),
            "confianca": wc.confidence,
            "termos_tipo": wc.tier_terms,
            "termos_publico": wc.audience_terms,
            "lancamento": wc.launch_signal,
            "pelo_titulo": wc.from_title,
            "promovido": wc.upgraded,
        },
        # Os quatro modificadores. `fracao` é 0–1; `peso` é o quanto ela conta
        # na posição dentro da banda. Nenhum deles pode tirar o lead da banda.
        "frescor": {
            "fracao": round(f_fre, 3),
            "peso": w.freshness,
            # Explicitado pelo mesmo motivo da penalidade de concorrência: uma
            # queda de 40 pontos sem origem no breakdown seria score mágico.
            "penalidade_idade": round(penalidade_idade, 1),
            **({"dias_desde_publicacao": round(dias, 1)} if dias is not None else {}),
            **d_fr,
        },
        "concorrencia": {
            "fracao": round(f_con, 3),
            "peso": w.competition,
            # Explicitado no breakdown: sem isto, um lead que caiu 25 pontos
            # pela penalidade não teria como explicar de onde veio a queda, e a
            # tela mostra o breakdown justamente para não haver score mágico.
            "penalidade": round(penalidade, 1),
            **d_co,
        },
        "cliente": {"fracao": round(f_cli, 3), "peso": w.client, **d_cl},
        "orcamento": {"fracao": round(f_orc, 3), "peso": w.budget, **d_or},
    }
    return int(round(max(0.0, min(100.0, total)))), breakdown


#: Reexportado por conveniência para quem só quer o enum sem importar taxonomy.
__all__ = [
    "Audience",
    "ModifierWeights",
    "age_penalty",
    "ScoreConfig",
    "ScoreInput",
    "ServiceTier",
    "classify",
    "expected_floor",
    "score_budget",
    "score_client",
    "score_competition",
    "score_freshness",
    "score_lead",
]
