"""Lead scoring.

O v1 tinha uma busca binária de substring: se qualquer uma das 18 keywords
aparecesse no título ou na descrição, o projeto era "destaque". Sem nuance, sem
explicação, e ignorando os sinais mais fortes que a plataforma oferece.

Aqui o score é 0–100, decomposto em cinco componentes explicáveis. O breakdown
é gravado e mostrado no card — você vê POR QUE um lead pontuou 87, e pode
discordar.

Duas ideias que sustentam o desenho:

1. **O score prioriza, não barra.** Conexão é barata para o Lucas, então o custo
   de se candidatar é baixo. O score responde "o que faço primeiro", não "posso
   me candidatar".

2. **A seletividade se adapta à meta de receita.** A capacidade dele é elástica
   e depende do tipo de trabalho: explicativo animado de valor alto permite ser
   seletivo; edição simples obriga a volume. Então o peso do orçamento e da
   afinidade sobe quando ele está adiantado na meta, e cai quando está atrasado
   — abrindo a rede exatamente quando ele precisa de volume.
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache
from typing import Any





@dataclass(slots=True)
class ScoreWeights:
    affinity: int = 35
    budget: int = 20
    competition: int = 20
    freshness: int = 15
    client: int = 10

    @property
    def total(self) -> int:
        return self.affinity + self.budget + self.competition + self.freshness + self.client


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
    weights: ScoreWeights = field(default_factory=ScoreWeights)

    #: Termos de NEGÓCIO e FORMATO que definem o trabalho premium (SaaS, B2B,
    #: explicativo). Valem no título E na descrição.
    strong_terms: list[str] = field(default_factory=list)
    #: Termos que aparecem em quase todo projeto de vídeo (animação, motion).
    #: Reforço fraco — não discriminam.
    weak_terms: list[str] = field(default_factory=list)
    commodity_terms: list[str] = field(default_factory=list)

    freshness_halflife_hours: float = 6.0
    competition_saturation: int = 20

    # ---- Orçamento ----
    #: O projeto rende, na prática, um pouco mais que METADE do piso anunciado.
    #: O teto da faixa é inflado e é ignorado.
    budget_floor_ratio: float = 0.55
    #: Abaixo disso o trabalho não compensa.
    min_acceptable_price: float = 250.0



def _normalize(text: str) -> str:
    """Minúsculas e sem acento — 'Animação' casa com 'animacao'."""
    text = text.lower()
    return "".join(c for c in unicodedata.normalize("NFD", text) if not unicodedata.combining(c))


@lru_cache(maxsize=512)
def _term_pattern(term: str) -> re.Pattern[str]:
    """Casa o termo como PALAVRA, não como pedaço de palavra.

    Substring puro produzia falsos positivos silenciosos: "demo" casava dentro
    de "demonstração de gameplay", e "2d" casaria dentro de qualquer código.
    Termos de várias palavras ("motion graphics") continuam funcionando.
    """
    return re.compile(rf"(?<!\w){re.escape(_normalize(term))}(?!\w)")


def _term_hits(haystack: str, terms: list[str]) -> list[str]:
    return [t for t in terms if _term_pattern(t).search(haystack)]


def keyword_hits(text: str, terms: list[str]) -> list[str]:
    """Quais dos `terms` aparecem em `text`, como PALAVRA inteira.

    Wrapper público sobre a mesma máquina do scoring (normaliza acento/caixa,
    casa termos multi-palavra, respeita o limite de palavra). Existe para a
    sugestão de portfólios reaproveitar exatamente o casamento já validado aqui,
    em vez de reinventar um `contains` ingênuo que traria falsos positivos.
    """
    return _term_hits(_normalize(text), terms)


def score_affinity(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """O trabalho é do tipo que ele QUER fazer?

    O eixo não é ONDE o termo aparece — é QUÃO FORTE ele é.

    - **Fortes** (SaaS, B2B, explicativo, plataforma, CRM): termos de negócio e
      de formato. Definem o trabalho premium e valem tanto no título quanto na
      descrição — um briefing que diz "somos uma startup B2B de logística" é
      ouro mesmo que o título seja genérico.
    - **Fracos** (animação, motion, 2D, After Effects): a Workana os atribui a
      quase todo projeto de vídeo, inclusive edição de gameplay. Reforço leve,
      nunca sinal principal. Foi exatamente esse erro que fez "editar gameplay"
      pontuar como explicativo numa versão anterior.
    - **Commodity no título** (reels, gameplay, cortes): diz o que o trabalho é,
      e derruba a afinidade mesmo que a plataforma tenha etiquetado "animação".
    """
    titulo = _normalize(inp.title)
    descricao = _normalize(inp.description)
    skills = _normalize(" ".join(inp.skills))

    fortes_no_titulo = _term_hits(titulo, cfg.strong_terms)
    fortes_na_descricao = _term_hits(descricao, cfg.strong_terms)
    fracos_no_titulo = _term_hits(titulo, cfg.weak_terms)
    fracos_na_descricao = _term_hits(descricao, cfg.weak_terms)
    fracos_nas_skills = _term_hits(skills, cfg.weak_terms)

    commodity_no_titulo = _term_hits(titulo, cfg.commodity_terms)
    commodity_na_descricao = _term_hits(descricao, cfg.commodity_terms)

    # Termos fortes dominam. A descrição vale quase tanto quanto o título:
    # "SaaS" no briefing é sinal independente de onde apareça.
    pontos = (
        4.0 * min(len(fortes_no_titulo), 3)
        + 3.0 * min(len(fortes_na_descricao), 3)
        + 1.0 * min(len(fracos_no_titulo), 2)
        + 0.5 * min(len(fracos_na_descricao), 2)
        + 0.5 * min(len(fracos_nas_skills), 2)
    )
    bruto = min(1.0, pontos / 15.0)

    if commodity_no_titulo and not fortes_no_titulo and not fortes_na_descricao:
        bruto *= 0.35
    elif commodity_no_titulo:
        # Mistura ("animação para reels de uma SaaS"): penalidade leve.
        bruto *= 0.75
    elif commodity_na_descricao and not fortes_no_titulo and not fortes_na_descricao:
        bruto *= 0.7

    valor = round(bruto * cfg.weights.affinity, 1)
    return valor, {
        "fortes_no_titulo": fortes_no_titulo,
        "fortes_na_descricao": fortes_na_descricao,
        "fracos": sorted(set(fracos_no_titulo + fracos_na_descricao + fracos_nas_skills)),
        "commodity_no_titulo": commodity_no_titulo,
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


def score_budget(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """Pontua o PISO real, não o teto anunciado.

    A curva satura: um piso de R$ 2.000 é ótimo, mas um de R$ 4.000 não vale o
    dobro — porque, na prática, o valor anunciado não se sustenta e a negociação
    real acontece depois. Premiar números altos seria premiar inflação.
    """
    piso, motivo = expected_floor(inp, cfg)

    if piso is None:
        return round(cfg.weights.budget * 0.5, 1), {"motivo": motivo}

    minimo = max(cfg.min_acceptable_price, 1.0)
    razao = piso / minimo

    # Curva saturante: razão 1 -> 0.45 | 2 -> 0.63 | 4 -> 0.77 | 8 -> 0.87.
    # Nunca chega a 1.0 — não existe orçamento anunciado bom o bastante para
    # valer nota cheia, dado que o número é pouco confiável.
    bruto = razao / (razao + 1.2)

    # Abaixo do mínimo aceitável, cai forte.
    if piso < minimo:
        bruto *= 0.5

    valor = round(bruto * cfg.weights.budget, 1)
    return valor, {
        "piso_estimado": round(piso, 0),
        "faixa_anunciada": f"{inp.budget_min}-{inp.budget_max}",
        "minimo_aceitavel": minimo,
        "origem": motivo,
        "nota": "o teto anunciado é ignorado — é inflado",
    }


def score_competition(inp: ScoreInput, cfg: ScoreConfig) -> tuple[float, dict[str, Any]]:
    """Poucas propostas concorrentes = muito mais valioso."""
    if inp.bids_count is None:
        return round(cfg.weights.competition * 0.5, 1), {"motivo": "nº de propostas desconhecido"}

    bruto = max(0.0, 1.0 - (inp.bids_count / cfg.competition_saturation))
    valor = round(bruto * cfg.weights.competition, 1)
    return valor, {"propostas": inp.bids_count, "saturacao": cfg.competition_saturation}


def score_freshness(
    inp: ScoreInput, cfg: ScoreConfig, now: datetime | None = None
) -> tuple[float, dict[str, Any]]:
    """Chegar cedo é a alavanca nº1. Decaimento exponencial por meia-vida."""
    if inp.posted_at is None:
        return round(cfg.weights.freshness * 0.5, 1), {"motivo": "data desconhecida"}

    now = now or datetime.now()
    horas = max(0.0, (now - inp.posted_at).total_seconds() / 3600.0)
    bruto = 0.5 ** (horas / cfg.freshness_halflife_hours)
    valor = round(bruto * cfg.weights.freshness, 1)
    return valor, {"horas_desde_publicacao": round(horas, 1)}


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
        return round(cfg.weights.client * 0.5, 1), {"motivo": "sem dossiê do cliente"}

    bruto = sum(componentes) / len(componentes)
    return round(bruto * cfg.weights.client, 1), detalhes


def score_lead(
    inp: ScoreInput, cfg: ScoreConfig | None = None, now: datetime | None = None
) -> tuple[int, dict[str, Any]]:
    """Score 0–100 com breakdown explicável."""
    cfg = cfg or ScoreConfig()

    afinidade, d_af = score_affinity(inp, cfg)
    orcamento, d_or = score_budget(inp, cfg)
    concorrencia, d_co = score_competition(inp, cfg)
    frescor, d_fr = score_freshness(inp, cfg, now)
    cliente, d_cl = score_client(inp, cfg)

    total = afinidade + orcamento + concorrencia + frescor + cliente
    # Normaliza caso os pesos não somem 100 (a UI permite ajustá-los).
    if cfg.weights.total != 100 and cfg.weights.total > 0:
        total = total * 100 / cfg.weights.total

    breakdown = {
        "total": round(total, 1),
        "afinidade": {"pontos": afinidade, "de": cfg.weights.affinity, **d_af},
        "orcamento": {"pontos": orcamento, "de": cfg.weights.budget, **d_or},
        "concorrencia": {"pontos": concorrencia, "de": cfg.weights.competition, **d_co},
        "frescor": {"pontos": frescor, "de": cfg.weights.freshness, **d_fr},
        "cliente": {"pontos": cliente, "de": cfg.weights.client, **d_cl},
    }
    return int(round(max(0.0, min(100.0, total)))), breakdown
