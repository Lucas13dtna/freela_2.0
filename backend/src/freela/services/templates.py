"""Mensagem da proposta.

Por enquanto é o template do v1 (`%client` / `%service`), migrado. Quando a
camada de IA entrar, ela substitui isto por uma mensagem escrita de verdade a
partir do briefing — mas o template continua sendo o fallback quando não há
chave da API.
"""

from __future__ import annotations

from sqlmodel import Session, select

from freela.db.models import Lead, Platform, Template
from freela.db.session import get_platform_setting
from freela.services.pricing import SERVICE_PHRASES, SERVICE_PHRASES_EN
from freela.services.strategy import classify_lead, platform_of
from freela.services.taxonomy import WorkClass


def active_template(session: Session, platform: str | None = None) -> Template | None:
    """O template ativo — o da plataforma, se houver; o global, se não.

    Mesmo padrão de `get_platform_setting`: o específico vence, o global é o
    default. Foi assim que a Upwork ganhou um texto em inglês sem que a Workana
    precisasse de uma única linha nova no banco — os templates que já existiam
    têm `platform_id` nulo e continuam valendo para tudo.
    """
    ativos = list(
        session.exec(select(Template).where(Template.active == True))  # noqa: E712
    )
    if platform:
        plat = session.exec(
            select(Platform).where(Platform.name == platform)
        ).first()
        if plat is not None:
            da_plataforma = [t for t in ativos if t.platform_id == plat.id]
            if da_plataforma:
                return da_plataforma[0]
    globais = [t for t in ativos if t.platform_id is None]
    return globais[0] if globais else None


#: Os marcadores que `render_message` troca. A UI mostra isto para você saber o
#: que pode escrever no texto.
PLACEHOLDERS: dict[str, str] = {
    "%client": "Primeiro nome do cliente (vazio se a plataforma não mostrar).",
    "%service": "A frase do serviço, derivada do tipo de trabalho detectado "
    "(ex.: 'vídeos explicativos e animados').",
}


def ensure_template(session: Session, platform: str | None = None) -> Template:
    """O template que a tela de Ajustes edita para esta plataforma.

    O específico dela se houver; o GLOBAL se não — nunca um terceiro, vazio.

    A primeira versão disto criava um template vinculado quando não achava um, e
    era destrutivo: a Workana não tem template próprio (o global É o dela, pelo
    mesmo desenho de `platform_settings`, em que o global é o DEFAULT). Abrir a
    aba dela criava um template vazio vinculado, e como `active_template`
    prefere o específico, a proposta seguinte sairia EM BRANCO.

    Editar a aba da Workana edita o global, e isso é o certo: é o texto padrão
    de quem não tem um próprio.
    """
    if platform:
        especifico = _template_da_plataforma(session, platform)
        if especifico is not None:
            return especifico

    atual = active_template(session)
    if atual is not None:
        return atual
    # Existe algum, só que inativo? Reativa em vez de duplicar. Só os GLOBAIS:
    # reativar o template em inglês da Upwork porque não há global deixaria a
    # Workana escrevendo em inglês.
    qualquer = session.exec(
        select(Template).where(Template.platform_id.is_(None))  # type: ignore[union-attr]
    ).first()
    if qualquer is not None:
        qualquer.active = True
        session.add(qualquer)
        session.commit()
        session.refresh(qualquer)
        return qualquer
    novo = Template(name="Mensagem padrão", body="", active=True)
    session.add(novo)
    session.commit()
    session.refresh(novo)
    return novo


def _template_da_plataforma(session: Session, platform: str) -> Template | None:
    plat = session.exec(select(Platform).where(Platform.name == platform)).first()
    if plat is None:
        return None
    return session.exec(
        select(Template).where(Template.platform_id == plat.id)
    ).first()


def language_for(session: Session, platform: str | None) -> str:
    """O idioma da proposta nesta plataforma. "pt" quando não configurado.

    Uma decisão só governando três coisas — o template, a frase de serviço e a
    instrução da IA. Separá-las permitiria um template em inglês com a frase de
    serviço em português, que é pior que qualquer uma das duas escolhas puras.
    """
    if not platform:
        return "pt"
    return str(get_platform_setting(session, platform, "proposal_language") or "pt")


def guess_service(
    session: Session,
    lead: Lead,
    work_class: WorkClass | None = None,
    language: str | None = None,
) -> str:
    """A frase de serviço, para preencher o `%service`. É só o ponto de partida:
    você vê e edita a mensagem antes de enfileirar.

    A frase vem do TIER da taxonomia, a mesma classificação que decide o score e
    o preço. Antes vinha do NOME da regra de preço, o que amarrava o texto da
    proposta a uma string que o usuário podia renomear nos Ajustes — renomear a
    regra fazia o `%service` silenciosamente virar o fallback genérico.
    """
    wc = work_class or classify_lead(session, lead)
    idioma = language or language_for(session, platform_of(session, lead))
    if idioma == "en":
        return SERVICE_PHRASES_EN.get(wc.tier, "animated explainer videos")
    return SERVICE_PHRASES.get(wc.tier, "vídeos animados e explicativos")


#: Como saudar quem não tem nome, por idioma.
#:
#: A Upwork NÃO expõe o nome do cliente na listagem — nenhum seletor dela o
#: captura, e não é descuido: o anúncio não o mostra. Sem isto, toda proposta
#: da Upwork começaria com "Hi ,", vírgula solta e tudo, que é pior que
#: qualquer saudação genérica: parece formulário quebrado, não descuido.
#:
#: Em português a solução é OMITIR — "Olá," é natural, e não existe equivalente
#: idiomático de "there" que não soe estranho.
_SEM_NOME: dict[str, str] = {"en": "there", "pt": ""}


def _saudacao(texto: str, cliente: str, idioma: str) -> str:
    """Troca `%client`, tratando o caso de não haver nome."""
    if cliente:
        return texto.replace("%client", cliente)
    substituto = _SEM_NOME.get(idioma, "")
    texto = texto.replace("%client", substituto)
    if not substituto:
        # Sobrou " ," de "Olá %client," — o espaço órfão do marcador vazio.
        texto = texto.replace(" ,", ",").replace(" .", ".").replace("  ", " ")
    return texto


def render_message(session: Session, lead: Lead, work_class: WorkClass | None = None) -> str:
    plataforma = platform_of(session, lead)
    template = active_template(session, plataforma)
    if template is None:
        return ""

    idioma = language_for(session, plataforma)
    cliente = (lead.author or "").split()[0] if lead.author else ""
    corpo = _saudacao(template.body, cliente, idioma)
    return corpo.replace(
        "%service", guess_service(session, lead, work_class, idioma)
    ).strip()
