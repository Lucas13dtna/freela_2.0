"""A proposta da Upwork sai em inglês.

O bug que motivou: o template era um só, em português, e a IA escrevia na
língua do prompt. Um cliente americano recebia uma proposta que ele não lê — e
como o app "funcionava", nada denunciava o problema a não ser o silêncio do
cliente.

Três peças precisam concordar, e é por isso que um ajuste só (`proposal_language`)
governa as três:

  * qual TEMPLATE é escolhido;
  * em que língua sai a frase de `%service`;
  * a instrução de idioma que vai no prompt da IA.

Um template em inglês com a frase de serviço em português produz uma proposta
que parece descuidada — pior do que qualquer uma das duas escolhas puras.

A invariante de não-regressão: **a Workana não muda nada.** Ela não tem
override de `proposal_language` nem template próprio, então cai no global, que
continua sendo o português de sempre.
"""

from __future__ import annotations

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela import config
from freela.db.models import Lead, Platform, Template
from freela.db.session import (
    _migrate_textos_em_ingles,
    get_setting,
    set_platform_setting,
    set_setting,
)
from freela.services import templates


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana", currency="BRL"))
        s.add(Platform(id=2, name="upwork", currency="USD"))
        for chave, valor in config.DEFAULT_SETTINGS.items():
            set_setting(s, chave, valor)
        s.add(Template(name="Padrão", body="Olá %client, faço %service.", active=True))
        s.commit()
        yield s


def lead(session, platform_id: int, titulo="Explainer video for our SaaS") -> Lead:
    item = Lead(
        platform_id=platform_id,
        external_id=f"x{platform_id}{titulo}",
        title=titulo,
        description="animated explainer video for a B2B software platform",
        author="Sarah Miller",
        score=80,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


class TestAMigracao:
    def test_semeia_o_idioma_e_os_textos_da_upwork(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()

        upwork = (get_setting(session, "platform_settings") or {})["upwork"]
        assert upwork["proposal_language"] == "en"
        assert "American English" in upwork["ai_profile"]
        assert "perfect fit" in upwork["ai_draft_guidance"]

    def test_cria_o_template_vinculado_a_upwork(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()

        t = session.exec(select(Template).where(Template.platform_id == 2)).first()
        assert t is not None
        assert t.language == "en"
        assert "%client" in t.body and "%service" in t.body

    def test_nao_encosta_no_template_global(self, session):
        """O global é o da Workana. Um `platform_id` gravado nele faria a
        Workana perder o template dela."""
        _migrate_textos_em_ingles(session)
        session.commit()

        global_ = session.exec(
            select(Template).where(Template.platform_id.is_(None))  # type: ignore[union-attr]
        ).all()
        assert len(global_) == 1
        assert global_[0].body.startswith("Olá")

    def test_nao_sobrescreve_o_que_ele_ja_escreveu(self, session):
        set_platform_setting(session, "upwork", "ai_profile", "o meu texto")
        session.commit()
        _migrate_textos_em_ingles(session)
        session.commit()

        upwork = (get_setting(session, "platform_settings") or {})["upwork"]
        assert upwork["ai_profile"] == "o meu texto"

    def test_e_idempotente(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        _migrate_textos_em_ingles(session)
        session.commit()

        assert len(session.exec(select(Template)).all()) == 2


class TestEscolhaDoTemplate:
    def test_a_upwork_pega_o_dela(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        assert templates.active_template(session, "upwork").language == "en"

    def test_a_workana_continua_no_global(self, session):
        """A não-regressão. Ela não tem template próprio e não deve ganhar um."""
        _migrate_textos_em_ingles(session)
        session.commit()
        t = templates.active_template(session, "workana")
        assert t.platform_id is None
        assert t.language == "pt"

    def test_sem_plataforma_e_o_global(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        assert templates.active_template(session).platform_id is None


class TestFraseDeServico:
    def test_em_ingles_na_upwork(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        frase = templates.guess_service(session, lead(session, 2))
        assert frase.isascii(), f"saiu em português: {frase}"
        assert "video" in frase.lower()

    def test_em_portugues_na_workana(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        assert "vídeo" in templates.guess_service(session, lead(session, 1)).lower()


class TestMensagemRenderizada:
    def test_a_da_upwork_sai_inteira_em_ingles(self, session):
        """O caso que a separação em três ajustes teria estragado: template em
        inglês com a frase de serviço em português."""
        _migrate_textos_em_ingles(session)
        session.commit()
        msg = templates.render_message(session, lead(session, 2))

        assert msg.startswith("Hi Sarah")
        assert "%service" not in msg
        assert "vídeo" not in msg.lower(), f"vazou português: {msg}"

    def test_a_da_workana_nao_muda(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        msg = templates.render_message(session, lead(session, 1, "Vídeo explicativo"))
        assert msg.startswith("Olá")
        assert "vídeo" in msg.lower()


class TestIdioma:
    def test_default_e_portugues(self, session):
        assert templates.language_for(session, "workana") == "pt"

    def test_plataforma_desconhecida_cai_no_global(self, session):
        """Uma plataforma nova não pode escrever em inglês por acidente."""
        assert templates.language_for(session, "99freelas") == "pt"

    def test_sem_plataforma_e_portugues(self, session):
        assert templates.language_for(session, None) == "pt"


class TestClienteSemNome:
    """A Upwork NÃO expõe o nome do cliente na listagem.

    Nenhum seletor dela o captura, e não é descuido: o anúncio não o mostra.
    Descoberto rodando o render contra o banco real — toda proposta da Upwork
    começava com "Hi ,", vírgula solta e tudo. Parece formulário quebrado, que é
    pior que qualquer saudação genérica.
    """

    def test_em_ingles_vira_hi_there(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        item = lead(session, 2)
        # String VAZIA, não `None`: a coluna é NOT NULL, e é assim que os
        # leads da Upwork chegam de verdade — foi o que produziu o "Hi ,".
        item.author = ""
        session.add(item)
        session.commit()

        msg = templates.render_message(session, item)
        assert msg.startswith("Hi there,"), msg[:40]
        assert "Hi ," not in msg

    def test_em_portugues_apenas_omite(self, session):
        """Não existe equivalente idiomático de "there" que não soe estranho;
        "Olá," sozinho é natural."""
        _migrate_textos_em_ingles(session)
        session.commit()
        item = lead(session, 1, "Vídeo institucional")
        # String VAZIA, não `None`: a coluna é NOT NULL, e é assim que os
        # leads da Upwork chegam de verdade — foi o que produziu o "Hi ,".
        item.author = ""
        session.add(item)
        session.commit()

        msg = templates.render_message(session, item)
        assert msg.startswith("Olá,"), msg[:40]
        assert "Olá ," not in msg

    def test_com_nome_nada_muda(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()
        assert templates.render_message(session, lead(session, 2)).startswith(
            "Hi Sarah,"
        )


class TestEditarPelaTela:
    """`ensure_template(platform)` — o que a aba dos Ajustes edita.

    A primeira versão disto criava um template vinculado quando não achava um, e
    era DESTRUTIVA: a Workana não tem template próprio (o global é o dela, pelo
    mesmo desenho de `platform_settings`, em que o global é o DEFAULT). Abrir a
    aba dela criava um template vazio vinculado, e como `active_template` prefere
    o específico, a proposta seguinte sairia EM BRANCO.

    Achado rodando contra uma cópia do banco real, não por um teste — daí este.
    """

    def test_a_workana_edita_o_global(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()

        t = templates.ensure_template(session, "workana")
        assert t.platform_id is None
        assert t.body.startswith("Olá")

    def test_a_upwork_edita_o_dela(self, session):
        _migrate_textos_em_ingles(session)
        session.commit()

        t = templates.ensure_template(session, "upwork")
        assert t.platform_id == 2
        assert t.language == "en"

    def test_nao_cria_template_vazio(self, session):
        """O bug, no exato instante em que ele aconteceria."""
        _migrate_textos_em_ingles(session)
        session.commit()
        antes = len(session.exec(select(Template)).all())

        templates.ensure_template(session, "workana")
        templates.ensure_template(session, "99freelas")
        session.commit()

        assert len(session.exec(select(Template)).all()) == antes

    def test_a_mensagem_da_workana_sobrevive(self, session):
        """A consequência que importa: depois de abrir a aba, a proposta dela
        continua saindo com texto."""
        _migrate_textos_em_ingles(session)
        session.commit()
        templates.ensure_template(session, "workana")
        session.commit()

        msg = templates.render_message(session, lead(session, 1, "Vídeo"))
        assert msg.strip(), "a proposta da Workana ficaria em branco"
        assert msg.startswith("Olá")
