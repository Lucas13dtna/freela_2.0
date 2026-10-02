"""Classificação do trabalho: QUE tipo de vídeo é, e para QUEM.

Este módulo é a única fonte de verdade sobre "que trabalho é este". Antes havia
duas, e elas divergiam em silêncio: `score_strong_terms` (que decidia o ranking)
tinha `aplicativo`, e `bid_rules[0].match_any` (que decidia o preço) não —
deliberadamente, com comentário explicando o porquê. Duas listas, dois donos,
duas respostas para a mesma pergunta.

O ranking antigo também tratava tipo de trabalho como uma bolsa plana de termos:
`institucional` valia exatamente o mesmo que `saas`, e `animação` era só reforço
fraco. Não havia hierarquia. E não havia nenhuma noção de empresa vs. pessoa
física — a Workana não expõe esse campo, e ninguém tentava inferi-lo.

Aqui a classificação tem DUAS dimensões independentes:

- **tier** — que tipo de trabalho é:
  `explicativo` > `animado` > `institucional` > `edicao` > `pessoal`
- **publico** — para quem: `empresa` | `pessoa` | `indefinido`

O casamento das duas escolhe a BANDA de score (ver `scoring.score_lead`): o
tipo domina dentro do mesmo público, e o público domina dentro do mesmo tipo.

O casamento de termos vive aqui (`_term_hits`) porque aqui é onde termos são
casados: fronteira de palavra, sem acento, multi-palavra. Antes morava no
scoring, mas quem classifica é este módulo, e scoring/pricing são consumidores.
Não trocar por `in`: foi exatamente o `contains` ingênuo que fazia "demo" casar
dentro de "demonstração de gameplay".
"""

from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from enum import Enum
from functools import lru_cache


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


class ServiceTier(str, Enum):
    """Tipo de trabalho, em ordem DECRESCENTE de valor para o Lucas."""

    EXPLAINER = "explicativo"
    ANIMATED = "animado"
    INSTITUTIONAL = "institucional"
    EDITING = "edicao"
    UNKNOWN = "indefinido"
    PERSONAL = "pessoal"
    #: Não é trabalho de vídeo. Só aparece com o portão de vídeo ligado (ver
    #: `TaxonomyConfig.require_video`), e vai para o fim do ranking.
    NON_VIDEO = "nao_video"


class Audience(str, Enum):
    BUSINESS = "empresa"
    PERSON = "pessoa"
    UNKNOWN = "indefinido"


#: Ordem de VALOR. É por ela que a detecção percorre os tiers: a classe mais
#: valiosa que casar vence. Um "vídeo institucional animado" é um animado.
#: `PERSONAL` fica fora — não se detecta por ordem, se detecta por veto (ver
#: `classify_work`); e `UNKNOWN` é a ausência de detecção.
TIER_ORDER: tuple[ServiceTier, ...] = (
    ServiceTier.EXPLAINER,
    ServiceTier.ANIMATED,
    ServiceTier.INSTITUTIONAL,
    ServiceTier.EDITING,
)

#: Rótulos para a UI. O enum guarda a chave estável (que vai para o JSON do
#: breakdown e para `bid_amounts_by_tier`); isto é só o texto bonito.
TIER_LABELS: dict[ServiceTier, str] = {
    ServiceTier.EXPLAINER: "Explicativo / SaaS",
    ServiceTier.ANIMATED: "Animado",
    ServiceTier.INSTITUTIONAL: "Institucional",
    ServiceTier.EDITING: "Edição",
    ServiceTier.UNKNOWN: "Indefinido",
    ServiceTier.PERSONAL: "Pessoal",
    ServiceTier.NON_VIDEO: "Não é vídeo",
}


@dataclass(slots=True)
class TaxonomyConfig:
    """Os léxicos. Vêm de `settings`, montados em `strategy.build_score_config`."""

    #: tier -> termos que o identificam. As chaves são os *valores* do enum.
    tier_terms: dict[str, list[str]] = field(default_factory=dict)
    business_terms: list[str] = field(default_factory=list)
    person_terms: list[str] = field(default_factory=list)
    launch_terms: list[str] = field(default_factory=list)

    #: O PORTÃO DE VÍDEO. Ligado só nas plataformas que listam trabalho de
    #: todo tipo (o Contra): a vaga precisa provar que é vídeo antes de o
    #: léxico de tipos decidir qualquer coisa. Desligado, nada muda.
    require_video: bool = False
    video_title_terms: list[str] = field(default_factory=list)
    video_role_terms: list[str] = field(default_factory=list)

    def terms_for(self, tier: ServiceTier) -> list[str]:
        return self.tier_terms.get(tier.value, [])


@dataclass(slots=True)
class WorkClass:
    tier: ServiceTier
    audience: Audience
    #: Os termos que DECIDIRAM o tier — o card os mostra como justificativa.
    tier_terms: list[str] = field(default_factory=list)
    audience_terms: list[str] = field(default_factory=list)
    #: "estamos lançando", "novo produto" — o cenário ideal do Lucas.
    launch_signal: bool = False
    #: O tier veio do TÍTULO. O título diz o que o trabalho é; a descrição
    #: divaga. Sinal mais confiável, e por isso entra na confiança.
    from_title: bool = False
    #: O tier subiu de animado/institucional para explicativo pela regra 4.
    upgraded: bool = False
    #: 0–1. NÃO afeta a banda — só a posição DENTRO dela.
    confidence: float = 0.0

    @property
    def label(self) -> str:
        return TIER_LABELS[self.tier]

    @property
    def band_key(self) -> str:
        return f"{self.tier.value}:{self.audience.value}"


def classify_audience(
    haystack: str,
    cfg: TaxonomyConfig,
    client_projects_posted: int | None = None,
) -> tuple[Audience, list[str]]:
    """Empresa ou pessoa física, pelo léxico do briefing.

    "nossa empresa", "nosso produto", "somos uma startup" contra "meu
    casamento", "meu canal", "minha formatura". O lado com mais sinais vence.

    Sem sinal nenhum o resultado é `UNKNOWN`, e isso é deliberado: a descrição
    da LISTAGEM vem truncada pela Workana (o texto completo só chega depois, via
    `ensure_full_description`), então a ausência de sinal quase sempre quer
    dizer "não li o briefing inteiro" — não "é pessoa física". Chutar aqui
    empurraria metade dos leads para a banda errada.

    O histórico do cliente entra só como desempate: quem já publicou 5+ projetos
    está se comportando como comprador recorrente.
    """
    empresa = _term_hits(haystack, cfg.business_terms)
    pessoa = _term_hits(haystack, cfg.person_terms)

    if len(empresa) > len(pessoa):
        return Audience.BUSINESS, empresa
    if len(pessoa) > len(empresa):
        return Audience.PERSON, pessoa

    # Empate (inclusive 0 a 0): o dossiê desempata, e só para cima.
    if (client_projects_posted or 0) >= 5:
        return Audience.BUSINESS, empresa
    if empresa or pessoa:
        return Audience.UNKNOWN, sorted(set(empresa + pessoa))
    return Audience.UNKNOWN, []


def _first_tier(haystack: str, cfg: TaxonomyConfig) -> tuple[ServiceTier | None, list[str]]:
    """A classe mais VALIOSA que casa neste texto."""
    for tier in TIER_ORDER:
        hits = _term_hits(haystack, cfg.terms_for(tier))
        if hits:
            return tier, hits
    return None, []


def video_evidence(title: str, skills: list[str] | None, cfg: TaxonomyConfig) -> list[str]:
    """O que prova que a vaga é de vídeo: termos do TÍTULO, ou o PAPEL PRINCIPAL.

    Título e primeiro papel, e não a descrição: no Contra a listagem não traz
    descrição, e ela só chega quando a vaga é aberta. Se a descrição contasse,
    a mesma vaga mudaria de classe depois de "Analisar briefing" — e "we'll
    discuss it on a video call" bastaria para virar vídeo.

    Só o PRIMEIRO papel porque o Contra enche a lista de papéis acessórios:
    medido nas vagas reais, "Brand Identity Designer" vinha com "Motion
    Designer" em segundo lugar.
    """
    provas = _term_hits(_normalize(title), cfg.video_title_terms)
    principal = (skills or [""])[0]
    provas += [f"papel: {t}" for t in _term_hits(_normalize(principal), cfg.video_role_terms)]
    return provas


def _confidence(wc: WorkClass) -> float:
    """Quanta fé ter nesta classificação. Alimenta a posição na banda."""
    if wc.tier in (ServiceTier.UNKNOWN, ServiceTier.NON_VIDEO):
        return 0.2
    c = 0.35
    if wc.from_title:
        c += 0.25
    # Um termo só pode ser sorte; três é um padrão.
    c += min(0.20, 0.10 * max(0, len(wc.tier_terms) - 1))
    if wc.launch_signal:
        c += 0.10
    if wc.audience is not Audience.UNKNOWN:
        c += 0.10
    return min(1.0, round(c, 2))


def classify_work(
    title: str,
    description: str,
    skills: list[str] | None,
    cfg: TaxonomyConfig,
    client_projects_posted: int | None = None,
) -> WorkClass:
    """Classifica o lead em (tier, público). Quatro regras, nesta ordem.

    1. **Veto pessoal.** Casamento, anime, TCC, aniversário — se o texto tem um
       desses e NÃO tem evidência lexical de empresa, é `PERSONAL` e acabou.
       A ressalva importa: "vídeo para o evento da nossa empresa" não pode cair
       no fundo por causa da palavra "evento".

    2. **O título decide.** Percorre `TIER_ORDER` (do mais valioso ao menos
       valioso) e fica na primeira classe que casar.

    3. **A descrição decide** se o título não disse nada.

    4. **Upgrade explicativo.** Título `animado`/`institucional` + descrição
       explicativa + cliente empresa → sobe para `explicativo`. Um briefing que
       diz "somos uma startup B2B de logística" é ouro mesmo com título
       genérico. `edicao` NÃO sobe: editar reels para uma SaaS continua sendo
       edição — foi esse exato erro que fazia "editar gameplay" pontuar como
       explicativo numa versão anterior.

    As `skills` da Workana entram só no radar do público, nunca no tier: a
    plataforma etiqueta quase todo projeto de vídeo com "Animação / Motion
    Graphics / After Effects", inclusive edição de gameplay.
    """
    titulo = _normalize(title)
    descricao = _normalize(description)
    texto = f"{titulo} {descricao}"
    skills_txt = _normalize(" ".join(skills or []))
    contexto_publico = f"{texto} {skills_txt}"

    empresa_lexical = _term_hits(texto, cfg.business_terms)
    audience, audience_terms = classify_audience(contexto_publico, cfg, client_projects_posted)
    launch = bool(_term_hits(texto, cfg.launch_terms))

    # ---- 0. portão de vídeo (só onde ligado) ----
    # ANTES de tudo: sem isto, "saas" no título bastava para o léxico chamar
    # de explicativo uma vaga de identidade visual.
    if cfg.require_video and not video_evidence(title, skills, cfg):
        wc = WorkClass(
            tier=ServiceTier.NON_VIDEO,
            audience=audience,
            audience_terms=audience_terms,
            launch_signal=launch,
        )
        wc.confidence = _confidence(wc)
        return wc

    # ---- 1. veto pessoal ----
    pessoais = _term_hits(texto, cfg.terms_for(ServiceTier.PERSONAL))
    if pessoais and not empresa_lexical:
        wc = WorkClass(
            tier=ServiceTier.PERSONAL,
            audience=audience,
            tier_terms=pessoais,
            audience_terms=audience_terms,
            launch_signal=launch,
            from_title=bool(_term_hits(titulo, cfg.terms_for(ServiceTier.PERSONAL))),
        )
        wc.confidence = _confidence(wc)
        return wc

    # ---- 2 e 3. o título decide; se calar, a descrição ----
    tier_titulo, hits_titulo = _first_tier(titulo, cfg)
    tier_desc, hits_desc = _first_tier(descricao, cfg)

    if tier_titulo is not None:
        tier, hits, from_title = tier_titulo, hits_titulo, True
    elif tier_desc is not None:
        tier, hits, from_title = tier_desc, hits_desc, False
    else:
        tier, hits, from_title = ServiceTier.UNKNOWN, [], False

    # ---- 4. upgrade explicativo ----
    upgraded = False
    if (
        tier in (ServiceTier.ANIMATED, ServiceTier.INSTITUTIONAL)
        and tier_desc is ServiceTier.EXPLAINER
        and audience is Audience.BUSINESS
    ):
        tier = ServiceTier.EXPLAINER
        hits = sorted(set(hits + hits_desc))
        upgraded = True

    wc = WorkClass(
        tier=tier,
        audience=audience,
        tier_terms=hits,
        audience_terms=audience_terms,
        launch_signal=launch,
        from_title=from_title,
        upgraded=upgraded,
    )
    wc.confidence = _confidence(wc)
    return wc
