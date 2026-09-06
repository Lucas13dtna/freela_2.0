"""Sessão do banco, criação do schema e seed inicial."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any

from sqlalchemy import Engine
from sqlmodel import Session, SQLModel, create_engine, select

from freela import config
from freela.db.models import Platform, Setting

_engine: Engine | None = None


def get_engine() -> Engine:
    global _engine
    if _engine is None:
        config.ensure_dirs()
        _engine = create_engine(
            config.database_url(),
            connect_args={"check_same_thread": False},
        )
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
        session.commit()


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
        Platform(name="workana", fee_percent=20.0, active=True),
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


def platform_by_name(session: Session, name: str) -> Platform:
    platform = session.exec(select(Platform).where(Platform.name == name)).first()
    if platform is None:
        raise LookupError(f"plataforma desconhecida: {name!r}")
    return platform
