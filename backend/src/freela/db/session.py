"""Sessão do banco, criação do schema e seed inicial."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import Engine, event
from sqlmodel import Session, SQLModel, create_engine, select

from freela import config
from freela.db.models import Platform, Setting

_engine: Engine | None = None


def _sqlite_pragmas(dbapi_conn, _record) -> None:
    """WAL + espera por lock: o app grava de várias threads (requests, pollers,
    fila, bot) e, no modo padrão, uma escrita concorrente dava "database is locked"."""
    cur = dbapi_conn.cursor()
    cur.execute("PRAGMA journal_mode=WAL")
    cur.execute("PRAGMA busy_timeout=5000")
    cur.execute("PRAGMA synchronous=NORMAL")
    cur.close()


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        config.ensure_dirs()
        _engine = create_engine(
            config.database_url(),
            connect_args={"check_same_thread": False},
        )
        if config.database_url().startswith("sqlite"):
            event.listen(_engine, "connect", _sqlite_pragmas)
    return _engine


def get_session() -> Iterator[Session]:
    with Session(get_engine()) as session:
        yield session


#: Colunas adicionadas depois que já havia dados em produção. Como não usamos
#: Alembic ainda, esta migração leve adiciona o que faltar sem apagar nada.
#: `create_all` NÃO altera tabelas existentes — daí a necessidade.
_LIGHTWEIGHT_MIGRATIONS: list[tuple[str, str, str]] = [
    ("proposals", "outcome", "ALTER TABLE proposals ADD COLUMN outcome VARCHAR"),
    ("leads", "detail_fetched", "ALTER TABLE leads ADD COLUMN detail_fetched BOOLEAN DEFAULT 0"),
    # Registro mínimo do contrato fechado, depois que o financeiro se mudou
    # para a MoveSet Metrics.
    ("proposals", "won_amount", "ALTER TABLE proposals ADD COLUMN won_amount FLOAT"),
    ("proposals", "won_at", "ALTER TABLE proposals ADD COLUMN won_at DATETIME"),
    # A data do desfecho (que faltava para as perdidas) e a marca de quem
    # decidiu. O DEFAULT 0 importa: as propostas que já estão no banco foram
    # decididas por você, e precisam continuar assim depois da migração.
    ("proposals", "outcome_at", "ALTER TABLE proposals ADD COLUMN outcome_at DATETIME"),
    (
        "proposals",
        "outcome_auto",
        "ALTER TABLE proposals ADD COLUMN outcome_auto BOOLEAN DEFAULT 0",
    ),
    # Moeda, quando o app deixou de ter uma so. O DEFAULT 'BRL' e o que torna
    # esta migracao segura sem UPDATE nenhum: tudo o que ja existe e da Workana,
    # em reais, e continua sendo depois do ALTER.
    ("platforms", "currency", "ALTER TABLE platforms ADD COLUMN currency VARCHAR DEFAULT 'BRL'"),
    ("leads", "currency", "ALTER TABLE leads ADD COLUMN currency VARCHAR DEFAULT 'BRL'"),
    ("proposals", "currency", "ALTER TABLE proposals ADD COLUMN currency VARCHAR DEFAULT 'BRL'"),
    ("leads", "last_seen_at", "ALTER TABLE leads ADD COLUMN last_seen_at DATETIME"),
    # O destaque de "novos desta varredura". DEFAULT 0: tudo o que ja existe
    # deixou de ser novidade ha muito, e nascer marcado destacaria a lista
    # inteira na primeira abertura.
    (
        "leads",
        "is_new_batch",
        "ALTER TABLE leads ADD COLUMN is_new_batch BOOLEAN DEFAULT 0",
    ),
    # Template por plataforma. NULL = vale para todas, que e o que todo template
    # ja gravado passa a ser -- por isso nao ha UPDATE nenhum aqui.
    ("templates", "platform_id", "ALTER TABLE templates ADD COLUMN platform_id INTEGER"),
    # Campos do formulario da Upwork. Os DEFAULTs sao o que torna a migracao
    # segura sem UPDATE nenhum: toda proposta ja gravada e da Workana, que nao
    # tem marcos nem leilao, e "project"/""/0 e exatamente o que ela era.
    (
        "proposals",
        "payment_mode",
        "ALTER TABLE proposals ADD COLUMN payment_mode VARCHAR DEFAULT 'project'",
    ),
    (
        "proposals",
        "project_duration",
        "ALTER TABLE proposals ADD COLUMN project_duration VARCHAR DEFAULT ''",
    ),
    (
        "proposals",
        "boost_connects",
        "ALTER TABLE proposals ADD COLUMN boost_connects INTEGER DEFAULT 0",
    ),
    # "Schedule a rate increase", das vagas por hora. Vazio = nao propor, que e
    # a verdade de toda proposta ja gravada.
    (
        "proposals",
        "rate_increase_every",
        "ALTER TABLE proposals ADD COLUMN rate_increase_every VARCHAR DEFAULT ''",
    ),
    (
        "proposals",
        "rate_increase_percent",
        "ALTER TABLE proposals ADD COLUMN rate_increase_percent VARCHAR DEFAULT ''",
    ),
]


def _run_lightweight_migrations() -> None:
    from sqlalchemy import inspect, text

    engine = get_engine()
    inspector = inspect(engine)
    with engine.begin() as conn:
        for tabela, coluna, ddl in _LIGHTWEIGHT_MIGRATIONS:
            if tabela not in inspector.get_table_names():
                continue
            existentes = {c["name"] for c in inspector.get_columns(tabela)}
            if coluna not in existentes:
                conn.execute(text(ddl))


def init_db() -> None:
    """Cria o schema, aplica migrações leves e semeia defaults. Idempotente."""
    SQLModel.metadata.create_all(get_engine())
    _run_lightweight_migrations()
    with Session(get_engine()) as session:
        _seed_platforms(session)
        _seed_settings(session)
        _migrate_taxonomy(session)
        _migrate_queue_pacing(session)
        _migrate_lead_last_seen(session)
        _migrate_taxonomy_en(session)
        _migrate_upwork_defaults(session)
        _migrate_interruptores_por_plataforma(session)
        _migrate_remove_autopilot(session)
        _migrate_textos_em_ingles(session)
        _migrate_concorrencia_upwork(session)
        _migrate_orcamento_de_connects(session)
        _migrate_recusar_aumento_programado(session)
        _migrate_contra(session)
        _migrate_banda_nao_video(session)
        _migrate_idade_contra(session)
        _migrate_sem_teto_de_ia(session)
        session.commit()


def _migrate_sem_teto_de_ia(session: Session) -> None:
    """Apaga o teto mensal de gasto da IA, removido em 13/10/2026.

    O teto comparava um custo ESTIMADO pelo app com um valor fixo e bloqueou a
    IA com créditos sobrando na conta. Agora quem diz que acabou o crédito é a
    própria API. A linha sai do banco pelo mesmo motivo de
    `_migrate_recusar_aumento_programado`: `PATCH /settings` rejeita chave
    desconhecida. Idempotente sem marcador — apagar o que não existe é no-op.
    """
    linha = session.get(Setting, "ai_monthly_budget_usd")
    if linha is not None:
        session.delete(linha)


def _migrate_idade_contra(session: Session) -> None:
    """O Contra passa a descontar vagas velhas (02/10/2026).

    O Contra mostra vagas de semanas — 78 de 146 tinham mais de 14 dias — e o
    frescor só reordena dentro da banda: um explicativo de um mês seguia no
    topo. Até 40 pontos fora do total, nada até 3 dias, cheio a partir de 21.
    Medido no banco do dia: as vagas de vídeo de 1-4 dias passam à frente das
    de motion de 15-28 dias, que caem para 12-26.

    Versionada e com `setdefault`: se ele já calibrou, não encosta.
    """
    marcador = session.get(Setting, "idade_contra_v1")
    if marcador is not None and marcador.value:
        return
    overrides = dict(get_setting(session, "platform_settings") or {})
    do_contra = dict(overrides.get("contra") or {})
    do_contra.setdefault("score_age_penalty", 40.0)
    do_contra.setdefault("score_age_grace_days", 3.0)
    do_contra.setdefault("score_age_full_days", 21.0)
    overrides["contra"] = do_contra
    set_setting(session, "platform_settings", overrides)
    set_setting(session, "idade_contra_v1", True)


def _migrate_banda_nao_video(session: Session) -> None:
    """As bandas do tipo `nao_video`, o fundo do ranking do Contra (01/10/2026).

    `score_bands` é uma setting só, gravada no banco na primeira execução —
    `_seed_settings` não acrescenta chave nova a ela. Sem esta migração, o tipo
    novo cairia em `FALLBACK_BAND` (26-40): logo e site ficariam ACIMA da edição
    de vídeo, exatamente o que o tipo existe para impedir.

    `setdefault`: uma banda que o Lucas já tenha ajustado à mão não é tocada.
    """
    marcador = session.get(Setting, "banda_nao_video_v1")
    if marcador is not None and marcador.value:
        return
    bandas = dict(get_setting(session, "score_bands") or {})
    for chave, faixa in config.DEFAULT_SETTINGS["score_bands"].items():
        if chave.startswith("nao_video:"):
            bandas.setdefault(chave, faixa)
    set_setting(session, "score_bands", bandas)
    set_setting(session, "banda_nao_video_v1", True)


def _migrate_contra(session: Session) -> None:
    """O Contra ganha adapter (24/09/2026): a linha dele deixa de ser só rótulo.

    Ela existia desde a fundação, semeada por `_seed_platforms` SEM moeda — e
    o default do modelo é BRL. Como a moeda de um lead novo vem da linha da
    plataforma (`leads._apply_raw`), toda vaga do Contra nasceria em reais
    com valores em dólar: US$ 3.000/mês exibidos como R$ 3.000. Daí corrigir a
    LINHA, e não só semear o que falta — `_seed_platforms` nunca atualiza linha
    existente.

    O resto é o que a Upwork recebeu em três migrações, junto: tabelas de
    preço vazias (o valor no Contra nem é enviado — fica só como referência
    sua), textos em inglês sem menção a preço e o template próprio.

    Versionada e sem sobrescrever o que já existe em `platform_settings`.
    """
    marcador = session.get(Setting, "contra_v1")
    if marcador is not None and marcador.value:
        return

    linha = session.exec(select(Platform).where(Platform.name == "contra")).first()
    if linha is not None:
        linha.currency = "USD"
        linha.fee_percent = 0.0
        session.add(linha)

    overrides = dict(get_setting(session, "platform_settings") or {})
    do_contra = dict(overrides.get("contra") or {})
    do_contra.setdefault("bid_amounts_by_tier", {})
    do_contra.setdefault("bid_default_amount", 0)
    do_contra.setdefault("hourly_rates_by_tier", {})
    do_contra.setdefault("search_pages", 1)
    do_contra.setdefault("polling_interval_minutes", 15)
    do_contra.setdefault("proposal_language", "en")
    do_contra.setdefault("ai_profile", config.CONTRA_AI_PROFILE_EN)
    do_contra.setdefault("ai_draft_guidance", config.CONTRA_AI_DRAFT_GUIDANCE_EN)
    overrides["contra"] = do_contra
    set_setting(session, "platform_settings", overrides)

    _seed_template_da_plataforma(
        session, "contra", "Contra (English)", config.CONTRA_TEMPLATE_EN
    )
    set_setting(session, "contra_v1", True)


def _migrate_orcamento_de_connects(session: Session) -> None:
    """O freio de CAIXA da Upwork, que o plano previa e nunca foi construído.

    Descoberto auditando o plano em 09/09/2026, junto com dois defeitos: o teto
    diário era lido global (apesar de `queue_max_per_day` ser sobrescrevível) e
    a contagem misturava plataformas. Com o global em 0 — "sem limite" — a fila
    escoaria até o saldo acabar.

    **18 connects/dia**: duas propostas na vaga medida (9 cada), de um saldo de
    32. Não é um número tirado do ar; é o que sobra sendo capaz de repor. E é
    editável, porque a calibragem certa depende de quanto ele compra por mês.

    **3 propostas/dia** como teto de volume, para o caso das vagas baratas: um
    orçamento de 18 connects daria nove propostas de 2 connects, e nove
    propostas por dia numa conta nova é o padrão de volume que a Upwork bane.
    Os dois tetos existem porque medem coisas diferentes.

    Só a Upwork. Na Workana a conexão é barata e sem teto, e `connects_spent` é
    gravado como 1 fixo — um orçamento ali não significaria nada.
    """
    marcador = session.get(Setting, "orcamento_connects_v1")
    if marcador is not None and marcador.value:
        return

    overrides = dict(get_setting(session, "platform_settings") or {})
    da_upwork = dict(overrides.get("upwork") or {})
    da_upwork.setdefault("connects_budget_per_day", 18)
    da_upwork.setdefault("queue_max_per_day", 3)
    overrides["upwork"] = da_upwork
    set_setting(session, "platform_settings", overrides)
    set_setting(session, "orcamento_connects_v1", True)


def _migrate_concorrencia_upwork(session: Session) -> None:
    """A concorrência pesa MUITO mais onde a proposta custa dinheiro.

    Pedido do Lucas em 08/09/2026: "preciso usar meus bids apenas em projetos
    que ainda não têm centenas de propostas".

    Três ajustes, e o terceiro é o que de fato entrega o pedido:

      * **saturação 30** (global: 20) — a Upwork informa a concorrência em
        FAIXA, e `parse_bids_range` devolve o teto. Escolhida medindo as faixas
        reais: "Fewer than 5" perde 4 pontos, "5 to 10" perde 8, "10 to 15"
        perde 12, e só "20 to 50" e "50+" levam a punição cheia. Com 12 — a
        primeira tentativa — "10 to 15" era punido igual a "50+", o que apaga
        justamente a distinção que interessa: moderado não é lotado;
      * **peso 45** (global: 30) — dentro da banda, a concorrência passa a
        mandar mais que o frescor;
      * **penalidade 25** — a única que ATRAVESSA a banda. Sem ela, um
        explicativo de SaaS com 50+ propostas continuaria acima de uma edição
        fresca, porque a banda da classe é decidida antes dos modificadores. É
        justamente essa ordem que faria gastar connects à toa.

    Versionada e sem sobrescrever: se ele já calibrou, esta migração não encosta.
    """
    marcador = session.get(Setting, "concorrencia_upwork_v1")
    if marcador is not None and marcador.value:
        return

    overrides = dict(get_setting(session, "platform_settings") or {})
    da_upwork = dict(overrides.get("upwork") or {})
    da_upwork.setdefault("score_competition_saturation", 30)
    da_upwork.setdefault("score_competition_penalty", 25.0)
    da_upwork.setdefault(
        "score_modifier_weights",
        {"frescor": 25, "concorrencia": 45, "cliente": 20, "orcamento": 10},
    )
    overrides["upwork"] = da_upwork
    set_setting(session, "platform_settings", overrides)
    set_setting(session, "concorrencia_upwork_v1", True)


def _migrate_textos_em_ingles(session: Session) -> None:
    """A Upwork passa a escrever em inglês.

    Três coisas, e as três precisam concordar ou o resultado é pior que
    qualquer uma delas sozinha: o `proposal_language`, o template, e os textos
    que a IA recebe. Um template em inglês com a frase de `%service` em
    português produz uma proposta que parece descuidada — que é exatamente a
    impressão que a proposta existe para não dar.

    Versionada e sem sobrescrever: se o Lucas já escreveu o texto dele em
    inglês, esta migração não encosta. `_seed_settings` não serviria — ele não
    mexe em chave existente, e `platform_settings` já existe desde que a Upwork
    ganhou as tabelas vazias.
    """
    marcador = session.get(Setting, "textos_em_ingles_v1")
    if marcador is not None and marcador.value:
        return

    overrides = dict(get_setting(session, "platform_settings") or {})
    da_upwork = dict(overrides.get("upwork") or {})
    da_upwork.setdefault("proposal_language", "en")
    da_upwork.setdefault("ai_profile", config.UPWORK_AI_PROFILE_EN)
    da_upwork.setdefault("ai_draft_guidance", config.UPWORK_AI_DRAFT_GUIDANCE_EN)
    overrides["upwork"] = da_upwork
    set_setting(session, "platform_settings", overrides)

    _seed_template_da_upwork(session)
    set_setting(session, "textos_em_ingles_v1", True)


def _seed_template_da_upwork(session: Session) -> None:
    _seed_template_da_plataforma(
        session, "upwork", "Upwork (English)", config.UPWORK_TEMPLATE_EN
    )


def _seed_template_da_plataforma(
    session: Session, plataforma: str, nome: str, corpo: str
) -> None:
    """Um template em inglês, vinculado à plataforma. Não mexe no global.

    `active=True` aqui não conflita com o template global ativo: `active_template`
    filtra por plataforma primeiro, e um template com `platform_id` preenchido
    nunca é candidato a global.

    Não cria se a plataforma JÁ TEM qualquer template: um que o Lucas tenha
    escrito vale mais que a semente.
    """
    from freela.db.models import Template

    linha = session.exec(select(Platform).where(Platform.name == plataforma)).first()
    if linha is None:
        return
    ja = session.exec(
        select(Template).where(Template.platform_id == linha.id)
    ).first()
    if ja is not None:
        return
    session.add(
        Template(
            name=nome,
            platform_id=linha.id,
            body=corpo,
            language="en",
            active=True,
        )
    )


def _migrate_remove_autopilot(session: Session) -> None:
    """Apaga os restos do preparo automático, removido em 08/09/2026.

    Ele decidia mas nunca redigiu — `consider()` jamais foi ligado à IA —, então
    tudo o que produziu foram propostas em branco. Saiu inteiro; isto limpa o
    que ele deixou no banco.

    **As propostas `vetoable` viram CANCELADAS, e isso não é uma escolha de
    conveniência.** Depois que o valor sai do enum, o ORM não consegue mais
    carregar essas linhas — daí o SQL cru, e daí esta migração rodar no
    `init_db`, antes de qualquer consulta. Promovê-las para a fila seria pior
    que deixá-las: estão sem valor e sem texto, e sairiam como propostas vazias,
    algumas custando 9 connects.

    **As chaves são apagadas em DOIS lugares**, e o segundo é o que
    `_migrate_queue_pacing` não faz: `platform_settings` é uma coluna JSON, e
    `auto_enqueue_enabled` foi movido para dentro dela por
    `_migrate_interruptores_por_plataforma` horas antes desta remoção. Apagar só
    as linhas de `Setting` deixaria a chave viva no dicionário aninhado, e o
    `PATCH /settings` responderia 400 na primeira vez que a tela reenviasse os
    ajustes daquela plataforma.
    """
    from sqlalchemy import text as sql_text

    marcador = session.get(Setting, "autopilot_removido_v1")
    if marcador is not None and marcador.value:
        return

    session.exec(  # type: ignore[call-overload]
        sql_text(
            "UPDATE proposals SET status = 'cancelled', error = :motivo "
            "WHERE status = 'vetoable'"
        ),
        params={"motivo": "O preparo automático foi removido do app."},
    )

    mortas = (
        "auto_enqueue_enabled",
        "auto_min_score",
        "auto_tiers",
        "auto_min_client_paid_percent",
        "auto_max_per_day",
        "auto_requires_price",
        "veto_minutes",
        "send_min_delay_after_post_seconds",
    )
    for chave in mortas:
        linha = session.get(Setting, chave)
        if linha is not None:
            session.delete(linha)

    overrides = dict(get_setting(session, "platform_settings") or {})
    limpos = {
        plataforma: {k: v for k, v in (valores or {}).items() if k not in mortas}
        for plataforma, valores in overrides.items()
    }
    if limpos != overrides:
        set_setting(session, "platform_settings", limpos)

    set_setting(session, "autopilot_removido_v1", True)


def _migrate_recusar_aumento_programado(session: Session) -> None:
    """Apaga a lista de percentuais do aumento programado, órfã em 09/09/2026.

    O app passou a sempre recusar o aumento ("Never" na frequência), então o
    percentual deixou de ser escolhido por alguém — e a lista de opções dele
    deixou de ter leitor. A frequência FICA, como diagnóstico do rótulo da
    recusa; só o percentual sai.

    Precisa de migração e não só de sair do `DEFAULT_SETTINGS` porque a linha já
    existe no banco: `PATCH /settings` valida contra as chaves conhecidas, e a
    primeira tela que reenviasse os ajustes levaria 400 por causa de uma chave
    que ninguém mais usa. É o mesmo cuidado de `_migrate_remove_autopilot`, e
    pela mesma razão desce também no JSON de `platform_settings`.
    """
    marcador = session.get(Setting, "aumento_sempre_recusado_v1")
    if marcador is not None and marcador.value:
        return

    morta = "upwork_rate_increase_percent_options"
    linha = session.get(Setting, morta)
    if linha is not None:
        session.delete(linha)

    overrides = dict(get_setting(session, "platform_settings") or {})
    limpos = {
        plataforma: {k: v for k, v in (valores or {}).items() if k != morta}
        for plataforma, valores in overrides.items()
    }
    if limpos != overrides:
        set_setting(session, "platform_settings", limpos)

    set_setting(session, "aumento_sempre_recusado_v1", True)


def _migrate_interruptores_por_plataforma(session: Session) -> None:
    """Move os interruptores globais para a Workana, onde eles sempre foram.

    `config.PLATFORM_EXCLUSIVE` acabou de tirar o global do caminho: sem
    override, agora, é desligado. Sem esta migração, quem tinha a busca
    automática ligada a veria PARAR no próximo start — e sem aviso, que é a pior
    forma de acertar um bug.

    Só a Workana recebe. Quando esses globais foram gravados, ela era a única
    plataforma automatizada; atribuí-los à Upwork seria confirmar exatamente o
    engano que a mudança existe para desfazer.

    Nunca sobrescreve um override existente: se o Lucas já configurou uma
    plataforma pela aba, a escolha dele vale sobre a herança.

    O global é zerado depois. Deixá-lo `true` numa chave que ninguém mais lê
    faria `GET /settings` afirmar que algo está ligado quando não está — a
    mesma classe de mentira que `set_platform_setting` recusa cometer.
    """
    marcador = session.get(Setting, "interruptores_por_plataforma_v1")
    if marcador is not None and marcador.value:
        return

    overrides = dict(get_setting(session, "platform_settings") or {})
    da_workana = dict(overrides.get("workana") or {})

    for chave in sorted(config.PLATFORM_EXCLUSIVE):
        if get_setting(session, chave):
            da_workana.setdefault(chave, True)
        set_setting(session, chave, False)

    overrides["workana"] = da_workana
    set_setting(session, "platform_settings", overrides)
    set_setting(session, "interruptores_por_plataforma_v1", True)


def _migrate_taxonomy_en(session: Session) -> None:
    """Acrescenta o léxico em inglês ao que já está gravado.

    Precisa existir porque `_seed_settings` NÃO sobrescreve chave que já está no
    banco — e o léxico é uma dessas. Sem esta migração, só instalação nova
    receberia os termos, e a Upwork continuaria classificando
    "Gaming Video Editor" como "Explicativo / SaaS" (medido em 08/09/2026).

    ACRESCENTA, nunca substitui: o que o Lucas tiver ajustado no editor de tags
    permanece, e um termo que ele tenha REMOVIDO de propósito não volta — por
    isso o marcador versionado, e não uma fusão a cada start.
    """
    marcador = session.get(Setting, "taxonomy_en_migrated_v1")
    if marcador is not None and marcador.value:
        return

    termos = dict(get_setting(session, "taxonomy_terms") or {})
    for tier, extras in config.TAXONOMY_TERMS_EN.items():
        atual = list(termos.get(tier) or [])
        atual.extend(t for t in extras if t not in atual)
        termos[tier] = atual
    set_setting(session, "taxonomy_terms", termos)

    for chave, extras in (
        ("taxonomy_business_terms", config.TAXONOMY_BUSINESS_TERMS_EN),
        ("taxonomy_person_terms", config.TAXONOMY_PERSON_TERMS_EN),
        ("taxonomy_launch_terms", config.TAXONOMY_LAUNCH_TERMS_EN),
    ):
        atual = list(get_setting(session, chave) or [])
        atual.extend(t for t in extras if t not in atual)
        set_setting(session, chave, atual)

    set_setting(session, "taxonomy_en_migrated_v1", True)


def _migrate_upwork_defaults(session: Session) -> None:
    """Ajustes iniciais da Upwork, para ela não herdar os da Workana.

    O caso que motivou: `bid_amounts_by_tier` é global e está em REAIS. Sem
    override, um projeto da Upwork anunciado a US$ 100 recebia "US$ 1.500" de
    sugestão — o R$ 1.500 do explicativo, com o símbolo trocado. Não é um valor
    aproximado; é cinco vezes o certo.

    As tabelas entram VAZIAS de propósito. Um número inventado por mim seria
    plausível e errado, e plausível-e-errado é pior que ausente: `price_for_class`
    trata tabela vazia como "não sei" e manda para revisão, dizendo o que
    configurar. É a mesma distinção do trabalho por hora.

    Versionado, e sem sobrescrever o que já existe: se o Lucas já configurou a
    Upwork, esta migração não encosta.
    """
    marcador = session.get(Setting, "upwork_defaults_v1")
    if marcador is not None and marcador.value:
        return

    overrides = dict(get_setting(session, "platform_settings") or {})
    da_upwork = dict(overrides.get("upwork") or {})
    da_upwork.setdefault("bid_amounts_by_tier", {})
    da_upwork.setdefault("bid_default_amount", 0)
    da_upwork.setdefault("hourly_rates_by_tier", {})
    # Uma página, dez projetos: é o tamanho da página da busca, e cada
    # navegação a mais é um Cloudflare a mais.
    da_upwork.setdefault("search_pages", 1)
    da_upwork.setdefault("polling_interval_minutes", 15)
    overrides["upwork"] = da_upwork

    set_setting(session, "platform_settings", overrides)
    set_setting(session, "upwork_defaults_v1", True)


def _migrate_lead_last_seen(session: Session) -> None:
    """Backfill de `last_seen_at`: quem já existe foi visto pela última vez
    quando foi visto pela primeira.

    Versionado com marcador, como as outras: o seed de defaults só corrige
    chaves de `settings`, nunca conteúdo de coluna. Sem o backfill, todo lead
    já gravado teria `last_seen_at` nulo e seria descartado no primeiro poll —
    a lista sumiria de uma vez.
    """
    from sqlalchemy import text as sql_text

    marcador = session.get(Setting, "lead_last_seen_migrated_v1")
    if marcador is not None and marcador.value:
        return
    session.exec(  # type: ignore[call-overload]
        sql_text("UPDATE leads SET last_seen_at = first_seen_at WHERE last_seen_at IS NULL")
    )
    set_setting(session, "lead_last_seen_migrated_v1", True)


def _migrate_queue_pacing(session: Session) -> None:
    """Converte o ritmo antigo (intervalo fixo) para a faixa sorteada.

    Uma instalação existente tem `queue_interval_seconds` gravado, e o banco é a
    fonte da verdade depois do primeiro seed — sem esta conversão o Lucas
    continuaria com o intervalo antigo, só que agora ignorado em silêncio, que é
    o pior dos dois mundos.

    O valor antigo (30s por padrão) vira o PISO da nova faixa apenas se já era
    maior que o novo piso; caso contrário fica o default novo. Escoar mais
    devagar é o ponto da mudança, então a conversão nunca acelera a fila.
    """
    # Versionado: a v1 esquecia o teto diário, e o seed de defaults NÃO corrige
    # uma chave que já existe no banco — uma instalação existente ficaria com
    # "sem limite", que era parte do problema que estamos consertando.
    marcador = session.get(Setting, "queue_pacing_migrated_v4")
    if marcador is not None and marcador.value:
        return

    # Chaves de recursos que deixaram de existir. Precisam SAIR do banco, não só
    # do config: `PATCH /settings` rejeita chave desconhecida, então uma UI que
    # ainda as reenviasse levaria 400 — e um `GET /settings` continuaria
    # anunciando ajustes que não fazem mais nada.
    orfas = (
        # O preenchimento/escoamento automático da fila, arrancados quando o
        # Lucas congelou o app no desenho "eu enfileiro, a fila escoa".
        "queue_autofill",
        "queue_autodrain",
        "autofill_amount",
        "autofill_min_score",
        "autofill_min_client_rating",
        "autofill_skip_hourly",
        "autofill_platforms",
        # A janela de horário: o que entra na fila é para ser enviado.
        "queue_active_hour_start",
        "queue_active_hour_end",
    )
    for chave in orfas:
        linha = session.get(Setting, chave)
        if linha is not None:
            session.delete(linha)

    # A busca voltou a ser PARALELA, então a "pausa entre páginas" (segundos)
    # deu lugar ao "escalonamento entre abas" (décimos). Não dá para converter:
    # são grandezas diferentes. As chaves antigas saem e os defaults novos
    # entram — um valor de 12s herdado como escalonamento anularia o paralelismo
    # que acabamos de restaurar.
    for morta in ("search_page_delay_min_seconds", "search_page_delay_max_seconds"):
        linha = session.get(Setting, morta)
        if linha is not None:
            session.delete(linha)

    antigo = session.get(Setting, "queue_interval_seconds")
    if antigo is not None and isinstance(antigo.value, (int, float)):
        piso_novo = config.DEFAULT_SETTINGS["queue_interval_min_seconds"]
        if antigo.value > piso_novo:
            teto = max(
                float(antigo.value) * 2.5,
                float(config.DEFAULT_SETTINGS["queue_interval_max_seconds"]),
            )
            set_setting(session, "queue_interval_min_seconds", int(antigo.value))
            set_setting(session, "queue_interval_max_seconds", int(teto))
        session.delete(antigo)

    # "Sem limite" era um dos ajustes que nos custaram caro: volume é sinal por
    # si só, independente de qualquer disfarce de navegador. Quem estava sem
    # teto ganha o novo padrão; quem já tinha escolhido um número, mantém.
    teto = session.get(Setting, "queue_max_per_day")
    if teto is not None and not teto.value:
        set_setting(
            session, "queue_max_per_day", config.DEFAULT_SETTINGS["queue_max_per_day"]
        )

    # O headless deixou de existir. NÃO herdamos o valor antigo: "headless=True"
    # queria dizer "não quero navegador nenhum aparecendo", e a chave nova quer
    # dizer outra coisa ("a janela fica num canto"). Estrear com a janela à
    # vista é o que deixa a mudança visível — dá para conferir com os próprios
    # olhos que agora é UMA janela, UMA aba, uma página de cada vez. Quem
    # preferir esconder tem o interruptor nos Ajustes.
    headless = session.get(Setting, "browser_headless")
    if headless is not None:
        set_setting(session, "browser_offscreen", False)
        session.delete(headless)

    # Marcadores de versões anteriores desta mesma migração saem junto.
    for velho in (
        "queue_pacing_migrated",
        "queue_pacing_migrated_v2",
        "queue_pacing_migrated_v3",
    ):
        linha = session.get(Setting, velho)
        if linha is not None:
            session.delete(linha)
    session.add(Setting(key="queue_pacing_migrated_v4", value=True))


#: Nome da regra de preço antiga -> tier da taxonomia. A tabela de preço deixou
#: de ser uma lista ordenada de regras com léxico próprio e virou uma consulta
#: por tier; isto preserva os valores que o Lucas já tinha ajustado.
#:
#: "Locução / Narração" não está aqui de propósito: ela já vinha sendo removida
#: por uma migração anterior, e no desenho novo locução é `edicao`.
_REGRA_ANTIGA_PARA_TIER: dict[str, str] = {
    "Explicativo / SaaS / B2B": "explicativo",
    "Institucional / VSL": "institucional",
    "Animação 2D / 3D / Motion": "animado",
    "Edição simples / Reels / Cortes": "edicao",
}

#: Chaves do ranking por soma ponderada e do preço por lista de regras. Precisam
#: SAIR do banco, não só do config: `PATCH /settings` rejeita chave desconhecida,
#: então uma UI que ainda as reenviasse levaria 400 — e um `GET /settings`
#: continuaria anunciando ajustes que não fazem mais nada.
_ORFAS_TAXONOMIA = (
    # Os cinco pesos da soma ponderada. Não há conversão possível: "afinidade
    # vale 35 de 100" e "a classe escolhe uma banda" são modelos diferentes.
    "score_weight_affinity",
    "score_weight_budget",
    "score_weight_competition",
    "score_weight_freshness",
    "score_weight_client",
    # O léxico plano (forte/fraco/commodity), substituído por `taxonomy_terms`.
    "score_strong_terms",
    "score_weak_terms",
    "score_commodity_terms",
    # A tabela de regras de preço e o marcador da migração que a limpava.
    "bid_rules",
    "bid_rules_locucao_removed",
)


def _migrate_taxonomy(session: Session) -> None:
    """Converte o ranking por soma ponderada para o ranking por bandas.

    O banco é a fonte da verdade depois do primeiro seed, e `_seed_settings` NÃO
    sobrescreve chave existente — sem esta conversão, uma instalação existente
    ficaria com os pesos e os léxicos velhos gravados, agora ignorados em
    silêncio, que é o pior dos dois mundos.

    O que se preserva são os VALORES de proposta, que o Lucas calibra com os
    números reais dele. Os pesos e os léxicos não se convertem — o modelo mudou.
    """
    marcador = session.get(Setting, "taxonomy_migrated_v1")
    if marcador is not None and marcador.value:
        return

    regras = session.get(Setting, "bid_rules")
    if regras is not None and isinstance(regras.value, list):
        valores = dict(config.DEFAULT_SETTINGS["bid_amounts_by_tier"])  # type: ignore[arg-type]
        convertida = False
        for regra in regras.value:
            if not isinstance(regra, dict):
                continue
            tier = _REGRA_ANTIGA_PARA_TIER.get(str(regra.get("name", "")))
            valor = regra.get("amount")
            if tier and isinstance(valor, (int, float)):
                valores[tier] = float(valor)
                convertida = True
        if convertida:
            set_setting(session, "bid_amounts_by_tier", valores)

    for chave in _ORFAS_TAXONOMIA:
        linha = session.get(Setting, chave)
        if linha is not None:
            session.delete(linha)

    session.add(Setting(key="taxonomy_migrated_v1", value=True))


def _seed_platforms(session: Session) -> None:
    defaults = [
        # A comissão da Workana varia por plano/nível — 20% é o ponto de partida
        # que o v1 tinha hard-coded. Agora é editável na UI.
        Platform(name="workana", fee_percent=20.0, currency="BRL", active=True),
        # A Upwork cobra 10% do freelancer (era escalonado; hoje é linear).
        # Editável na UI, como as outras.
        Platform(name="upwork", fee_percent=10.0, currency="USD", active=True),
        Platform(name="contra", fee_percent=0.0, active=True),
        Platform(name="direct", fee_percent=0.0, active=True),
    ]
    for platform in defaults:
        existing = session.exec(select(Platform).where(Platform.name == platform.name)).first()
        if existing is None:
            session.add(platform)


def _seed_settings(session: Session) -> None:
    for key, value in config.DEFAULT_SETTINGS.items():
        existing = session.get(Setting, key)
        if existing is None:
            session.add(Setting(key=key, value=value))


def get_setting(session: Session, key: str) -> Any:
    """Lê uma configuração, caindo no default quando ausente do banco."""
    row = session.get(Setting, key)
    if row is None:
        return config.DEFAULT_SETTINGS.get(key)
    return row.value


def set_setting(session: Session, key: str, value: Any) -> None:
    row = session.get(Setting, key)
    if row is None:
        session.add(Setting(key=key, value=value))
    else:
        row.value = value
        session.add(row)


def get_platform_setting(session: Session, platform: str, key: str) -> Any:
    """O valor de `key` para `platform`, caindo no global quando não há override.

    O global NÃO é "o valor da Workana": é o DEFAULT. A Workana simplesmente não
    tem overrides — foi assim que introduzir isto não precisou tocar em nenhuma
    linha da tabela `settings`, e é por isso que os valores efetivos dela são
    idênticos antes e depois da mudança.

    Uma chave fora de `PLATFORM_OVERRIDABLE` é global por decisão, não por
    esquecimento: a chave da API da Anthropic não tem por que variar entre
    plataformas, e deixá-la sobrescrevível só criaria um jeito de configurar
    errado.

    **A exceção são os interruptores** (`config.PLATFORM_EXCLUSIVE`): para eles
    não existe global, e a ausência de override é DESLIGADO. Ver o comentário
    daquela constante — herdar "o app pode agir sozinho" de uma plataforma para
    outra é o modo de falha que ligou o preparo automático da Upwork sem que
    ninguém o tivesse pedido.
    """
    if key in config.PLATFORM_OVERRIDABLE:
        overrides = get_setting(session, "platform_settings") or {}
        por_plataforma = overrides.get(platform) or {}
        if key in por_plataforma:
            return por_plataforma[key]
        if key in config.PLATFORM_EXCLUSIVE:
            return None
    return get_setting(session, key)


def set_platform_setting(session: Session, platform: str, key: str, value: Any) -> None:
    """Grava um override. Recusa chave que não é sobrescrevível.

    Recusa em vez de gravar em silêncio porque um override numa chave que
    ninguém lê é indistinguível, para quem configurou, de um que funciona.
    """
    if key not in config.PLATFORM_OVERRIDABLE:
        raise ValueError(f"{key!r} não é sobrescrevível por plataforma")
    overrides = dict(get_setting(session, "platform_settings") or {})
    da_plataforma = dict(overrides.get(platform) or {})
    da_plataforma[key] = value
    overrides[platform] = da_plataforma
    # Reatribui o dicionário INTEIRO: a coluna é JSON, e o SQLAlchemy não
    # detecta mutação de um dict aninhado que já estava carregado — o valor
    # ficaria só na memória e sumiria no próximo start.
    set_setting(session, "platform_settings", overrides)


def clear_platform_setting(session: Session, platform: str, key: str) -> None:
    """Tira o override; a plataforma volta a herdar o global."""
    overrides = dict(get_setting(session, "platform_settings") or {})
    da_plataforma = dict(overrides.get(platform) or {})
    if da_plataforma.pop(key, None) is None:
        return
    if da_plataforma:
        overrides[platform] = da_plataforma
    else:
        overrides.pop(platform, None)
    set_setting(session, "platform_settings", overrides)


def platform_by_name(session: Session, name: str) -> Platform:
    platform = session.exec(select(Platform).where(Platform.name == name)).first()
    if platform is None:
        raise LookupError(f"plataforma desconhecida: {name!r}")
    return platform
