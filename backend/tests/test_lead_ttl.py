"""O descarte de leads intocados, e o defeito que o polling expõe.

`_discard_untouched` apagava QUALQUER lead novo sem proposta antes de cada
varredura; o laço seguinte reencontrava cada um deles e os recriava. Com busca
manual isso é inofensivo — você clica, vê a lista, age.

Com um poller de 15 em 15 minutos, três coisas quebram:

1. O poll varre UMA página e a busca manual varre TRÊS. Cada ciclo apagaria os
   leads que só aparecem nas páginas 2 e 3, e a lista **encolheria sozinha**.
2. Um lead apagado e recriado ganha `first_seen_at` novo, então o critério de
   "apareceu neste ciclo" acharia que tudo é novo e o Lucas levaria um punhado
   de avisos a cada ciclo.
3. O `lead.id` muda a cada ciclo. Um diálogo aberto na tela passa a apontar
   para uma linha que não existe mais, e enfileirar dá 404.

A correção é descartar por IDADE DE ÚLTIMA VISTA. O default (`older_than=None`)
mantém o descarte agressivo, porque para a busca manual ele está certo — é o que
faz `test_lead_hygiene.py` continuar passando sem uma linha de mudança.
"""

from __future__ import annotations

from datetime import datetime, timedelta

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Lead, LeadStatus, Platform, Proposal
from freela.db.session import _migrate_lead_last_seen
from freela.services.leads import _discard_untouched


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(id=1, name="workana"))
        s.commit()
        yield s


def _lead(session, *, visto_ha: timedelta | None = None, status=LeadStatus.NEW) -> Lead:
    agora = datetime.now()
    item = Lead(
        platform_id=1,
        external_id=f"ext-{agora.timestamp()}-{id(visto_ha)}",
        title="Projeto",
        status=status,
        first_seen_at=agora,
        last_seen_at=None if visto_ha is None else agora - visto_ha,
    )
    session.add(item)
    session.commit()
    session.refresh(item)
    return item


def _vivos(session) -> int:
    return len(session.exec(select(Lead)).all())


class TestCompatibilidade:
    """O default preserva o comportamento da busca manual."""

    def test_sem_argumento_descarta_tudo(self, session):
        _lead(session, visto_ha=timedelta(seconds=1))
        _discard_untouched(session, 1)
        assert _vivos(session) == 0

    def test_dispensado_sobrevive(self, session):
        _lead(session, visto_ha=timedelta(days=30), status=LeadStatus.DISMISSED)
        _discard_untouched(session, 1)
        assert _vivos(session) == 1

    def test_lead_com_proposta_sobrevive(self, session):
        item = _lead(session, visto_ha=timedelta(days=30))
        session.add(Proposal(lead_id=item.id, bid_amount=500.0, message="x"))
        session.commit()
        _discard_untouched(session, 1)
        assert _vivos(session) == 1

    def test_nao_toca_em_outra_plataforma(self, session):
        session.add(Platform(id=2, name="upwork"))
        session.commit()
        outro = Lead(platform_id=2, external_id="u1", title="Upwork")
        session.add(outro)
        session.commit()
        _discard_untouched(session, 1)
        assert _vivos(session) == 1


class TestDescartePorIdade:
    """O modo do poller."""

    def test_recem_visto_sobrevive(self, session):
        """Sem isto, a lista encolheria a cada ciclo."""
        _lead(session, visto_ha=timedelta(minutes=5))
        _discard_untouched(session, 1, older_than=timedelta(hours=6))
        assert _vivos(session) == 1

    def test_visto_ha_muito_tempo_e_descartado(self, session):
        _lead(session, visto_ha=timedelta(hours=12))
        _discard_untouched(session, 1, older_than=timedelta(hours=6))
        assert _vivos(session) == 0

    def test_o_id_nao_muda_entre_ciclos(self, session):
        """O que quebrava um diálogo aberto na tela."""
        item = _lead(session, visto_ha=timedelta(minutes=1))
        antes = item.id
        for _ in range(3):
            _discard_untouched(session, 1, older_than=timedelta(hours=6))
        assert session.exec(select(Lead)).first().id == antes

    def test_lead_sem_last_seen_usa_o_first_seen(self, session):
        """Lead anterior à migração não pode ser descartado por engano."""
        _lead(session, visto_ha=None)
        _discard_untouched(session, 1, older_than=timedelta(hours=6))
        assert _vivos(session) == 1


class TestBackfill:
    def test_preenche_o_last_seen_com_o_first_seen(self, session):
        item = _lead(session, visto_ha=None)
        _migrate_lead_last_seen(session)
        session.commit()
        session.refresh(item)
        assert item.last_seen_at == item.first_seen_at

    def test_e_idempotente(self, session):
        _lead(session, visto_ha=None)
        _migrate_lead_last_seen(session)
        session.commit()
        # A segunda passada não pode mexer em nada — o marcador já está gravado.
        _migrate_lead_last_seen(session)
        session.commit()
        assert _vivos(session) == 1

    def test_nao_sobrescreve_quem_ja_tem(self, session):
        item = _lead(session, visto_ha=timedelta(hours=2))
        antes = item.last_seen_at
        _migrate_lead_last_seen(session)
        session.commit()
        session.refresh(item)
        assert item.last_seen_at == antes
