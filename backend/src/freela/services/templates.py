"""Mensagem da proposta.

Por enquanto é o template do v1 (`%client` / `%service`), migrado. Quando a
camada de IA entrar, ela substitui isto por uma mensagem escrita de verdade a
partir do briefing — mas o template continua sendo o fallback quando não há
chave da API.
"""

from __future__ import annotations

from sqlmodel import Session, select

from freela.db.models import Lead, Template
from freela.services.pricing import SERVICE_PHRASES
from freela.services.strategy import classify_lead
from freela.services.taxonomy import WorkClass


def active_template(session: Session) -> Template | None:
    return session.exec(select(Template).where(Template.active == True)).first()  # noqa: E712


#: Os marcadores que `render_message` troca. A UI mostra isto para você saber o
#: que pode escrever no texto.
PLACEHOLDERS: dict[str, str] = {
    "%client": "Primeiro nome do cliente (vazio se a plataforma não mostrar).",
    "%service": "A frase do serviço, derivada do tipo de trabalho detectado "
    "(ex.: 'vídeos explicativos e animados').",
}


def ensure_template(session: Session) -> Template:
    """O template ativo, criando um do zero se não houver nenhum.

    O app precisa funcionar sem nenhum arquivo pré-existente — foi essa
    suposição que quebrava o v1. Aqui a tela de Ajustes sempre tem o que editar.
    """
    atual = active_template(session)
    if atual is not None:
        return atual
    # Existe algum, só que inativo? Reativa em vez de duplicar.
    qualquer = session.exec(select(Template)).first()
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


def guess_service(session: Session, lead: Lead, work_class: WorkClass | None = None) -> str:
    """A frase de serviço, para preencher o `%service`. É só o ponto de partida:
    você vê e edita a mensagem antes de enfileirar.

    A frase vem do TIER da taxonomia, a mesma classificação que decide o score e
    o preço. Antes vinha do NOME da regra de preço, o que amarrava o texto da
    proposta a uma string que o usuário podia renomear nos Ajustes — renomear a
    regra fazia o `%service` silenciosamente virar o fallback genérico.
    """
    wc = work_class or classify_lead(session, lead)
    return SERVICE_PHRASES.get(wc.tier, "vídeos animados e explicativos")


def render_message(session: Session, lead: Lead, work_class: WorkClass | None = None) -> str:
    template = active_template(session)
    if template is None:
        return ""

    cliente = (lead.author or "").split()[0] if lead.author else ""
    return (
        template.body.replace("%client", cliente)
        .replace("%service", guess_service(session, lead, work_class))
        .strip()
    )
