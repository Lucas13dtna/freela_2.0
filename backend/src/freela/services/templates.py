"""Mensagem da proposta.

Por enquanto é o template do v1 (`%client` / `%service`), migrado. Quando a
camada de IA entrar, ela substitui isto por uma mensagem escrita de verdade a
partir do briefing — mas o template continua sendo o fallback quando não há
chave da API.
"""

from __future__ import annotations

from sqlmodel import Session, select

from freela.db.models import Lead, Template
from freela.services.strategy import price_for


def active_template(session: Session) -> Template | None:
    return session.exec(select(Template).where(Template.active == True)).first()  # noqa: E712


#: Os marcadores que `render_message` troca. A UI mostra isto para você saber o
#: que pode escrever no texto.
PLACEHOLDERS: dict[str, str] = {
    "%client": "Primeiro nome do cliente (vazio se a plataforma não mostrar).",
    "%service": "A frase do serviço, derivada da regra de preço que casar "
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


#: Frase de serviço por regra de preço. A mensagem diz "eu sou produtor de
#: %service", então %service precisa ser uma FRASE (substantivo no plural), não
#: um adjetivo solto. O v1 preenchia isso à mão; aqui é derivado da mesma
#: classificação que decide o preço, mas com o texto já redondo.
_SERVICE_PHRASES = {
    "Explicativo / SaaS / B2B": "vídeos explicativos e animados",
    "Institucional / VSL": "vídeos institucionais",
    "Animação 2D / 3D / Motion": "animações e motion graphics",
    "Edição simples / Reels / Cortes": "edição de vídeos",
    "Locução / Narração": "produções audiovisuais",
}


def guess_service(session: Session, lead: Lead) -> str:
    """A frase de serviço, para preencher o `%service`. É só o ponto de partida:
    você vê e edita a mensagem antes de enfileirar."""
    decisao = price_for(session, lead)
    return _SERVICE_PHRASES.get(decisao.rule, "vídeos animados e explicativos")


def render_message(session: Session, lead: Lead) -> str:
    template = active_template(session)
    if template is None:
        return ""

    cliente = (lead.author or "").split()[0] if lead.author else ""
    return (
        template.body.replace("%client", cliente)
        .replace("%service", guess_service(session, lead))
        .strip()
    )
