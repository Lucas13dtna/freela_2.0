"""A entrega dos contratos fechados para a MoveSet Metrics.

O cenário que estes testes existem para proteger é o COMUM, não o excepcional:
a Metrics é um app que se abre para olhar um número, então na hora em que você
fecha um contrato ela quase sempre está **fechada**. Um POST direto perderia o
evento justamente aí.

Por isso o evento nasce no banco junto com o fato de negócio, e a entrega é uma
consequência posterior — nunca uma condição de sucesso.
"""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from sqlmodel import Session, SQLModel, create_engine, select

from freela.db.models import Lead, OutboxEvent, Platform, Proposal, ProposalStatus
from freela.db.session import set_setting
from freela.services import followup, outbox


@pytest.fixture
def session():
    engine = create_engine("sqlite://", connect_args={"check_same_thread": False})
    SQLModel.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Platform(name="workana", fee_percent=20.0))
        s.commit()
        yield s


@pytest.fixture
def proposta(session) -> Proposal:
    """Uma proposta já enviada, esperando desfecho."""
    lead = Lead(
        platform_id=1,
        external_id="video-explicativo-saas",
        title="Vídeo explicativo para SaaS de logística",
        url="https://www.workana.com/job/video-explicativo-saas",
        author="Acme Ltda",
        description="Somos uma plataforma B2B.",
    )
    session.add(lead)
    session.commit()
    session.refresh(lead)

    p = Proposal(
        lead_id=lead.id,
        bid_amount=2500.0,
        message="proposta",
        status=ProposalStatus.SENT,
        score_at_send=78,
    )
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


class _Coletor(BaseHTTPRequestHandler):
    """Uma Metrics de mentira: aceita a ingestão e guarda o que recebeu."""

    recebidos: list[dict] = []
    status_code = 200

    def do_POST(self):  # noqa: N802
        tamanho = int(self.headers.get("Content-Length", 0))
        corpo = json.loads(self.rfile.read(tamanho) or b"{}")
        _Coletor.recebidos.append({"path": self.path, "body": corpo,
                                   "key": self.headers.get("X-Api-Key")})
        self.send_response(_Coletor.status_code)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(json.dumps({"deal_id": 1, "action": "created"}).encode())

    def log_message(self, *args):  # silencia o log do servidor nos testes
        pass


@pytest.fixture
def metrics_falsa():
    _Coletor.recebidos = []
    _Coletor.status_code = 200
    servidor = HTTPServer(("127.0.0.1", 0), _Coletor)
    t = threading.Thread(target=servidor.serve_forever, daemon=True)
    t.start()
    yield servidor, _Coletor
    servidor.shutdown()


def _configurar(session, base_url: str, chave: str = "chave-de-teste"):
    set_setting(session, "metrics_base_url", base_url)
    set_setting(session, "metrics_api_key", chave)
    session.commit()


# ----------------------------------------------------------------------
# O fato de negócio e o evento são inseparáveis
# ----------------------------------------------------------------------


def test_ganhar_enfileira_o_contrato(session, proposta):
    followup.mark_won(session, proposta.id, budget=2800.0)

    eventos = session.exec(select(OutboxEvent)).all()
    assert len(eventos) == 1
    assert eventos[0].sent_at is None  # pendente
    assert eventos[0].payload["external_id"] == f"proposal:{proposta.id}"


def test_guarda_o_valor_renegociado_e_nao_o_proposto(session, proposta):
    """O Lucas renegocia antes de fechar — vale o valor fechado."""
    p = followup.mark_won(session, proposta.id, budget=2800.0)

    assert p.bid_amount == 2500.0  # a proposta original não é reescrita
    assert p.won_amount == 2800.0
    assert p.won_at is not None

    evento = session.exec(select(OutboxEvent)).first()
    assert evento.payload["amount"] == 2800.0
    assert evento.payload["meta"]["bid_amount"] == 2500.0


def test_sem_valor_informado_usa_o_da_proposta(session, proposta):
    p = followup.mark_won(session, proposta.id)
    assert p.won_amount == 2500.0


def test_o_payload_leva_cliente_e_contexto(session, proposta):
    followup.mark_won(session, proposta.id, budget=2800.0)
    payload = session.exec(select(OutboxEvent)).first().payload

    assert payload["client"]["name"] == "Acme Ltda"
    assert payload["source_app"] == "freela_copilot"
    assert payload["meta"]["score_at_send"] == 78


def test_a_chave_de_idempotencia_deriva_do_fato(session, proposta):
    """Se mudasse a cada tentativa, não protegeria de reenvio nenhum."""
    followup.mark_won(session, proposta.id)
    evento = session.exec(select(OutboxEvent)).first()

    assert evento.idempotency_key.startswith(
        f"freela_copilot:proposal:{proposta.id}:won:"
    )
    # E é estável: reler o evento devolve a mesma chave.
    session.refresh(evento)
    assert evento.idempotency_key == session.exec(select(OutboxEvent)).first().idempotency_key


# ----------------------------------------------------------------------
# A Metrics fechada não pode quebrar nada
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_sem_integracao_configurada_o_evento_so_espera(session, proposta):
    followup.mark_won(session, proposta.id)

    resultado = await outbox.flush(session)
    assert resultado["sent"] == 0
    assert resultado["pending"] == 1
    assert "não configurada" in resultado["skipped"]


@pytest.mark.asyncio
async def test_metrics_fora_do_ar_mantem_o_evento_na_fila(session, proposta):
    # Porta fechada: ninguém atende.
    _configurar(session, "http://127.0.0.1:9")
    followup.mark_won(session, proposta.id)

    resultado = await outbox.flush(session)
    assert resultado["sent"] == 0
    assert resultado["pending"] == 1

    evento = session.exec(select(OutboxEvent)).first()
    assert evento.sent_at is None
    assert "sem conexão" in evento.last_error


# ----------------------------------------------------------------------
# Entrega
# ----------------------------------------------------------------------


@pytest.mark.asyncio
async def test_ponta_a_ponta_metrics_fechada_depois_aberta(
    session, proposta, metrics_falsa
):
    """O cenário real: fecha o contrato com a Metrics off, abre depois."""
    servidor, coletor = metrics_falsa

    # 1) Metrics fechada — o contrato é registrado e fica esperando.
    _configurar(session, "http://127.0.0.1:9")
    followup.mark_won(session, proposta.id, budget=2800.0)
    assert outbox.pending_count(session) == 1
    assert coletor.recebidos == []

    # 2) Metrics no ar — o evento sai sozinho no próximo flush.
    porta = servidor.server_address[1]
    _configurar(session, f"http://127.0.0.1:{porta}")
    resultado = await outbox.flush(session)

    assert resultado["sent"] == 1
    assert resultado["pending"] == 0
    assert len(coletor.recebidos) == 1

    recebido = coletor.recebidos[0]
    assert recebido["path"] == "/ingest/deal"
    assert recebido["key"] == "chave-de-teste"
    assert recebido["body"]["amount"] == 2800.0
    assert recebido["body"]["idempotency_key"]


@pytest.mark.asyncio
async def test_evento_entregue_nao_e_reenviado(session, proposta, metrics_falsa):
    servidor, coletor = metrics_falsa
    _configurar(session, f"http://127.0.0.1:{servidor.server_address[1]}")

    followup.mark_won(session, proposta.id)
    await outbox.flush(session)
    await outbox.flush(session)

    assert len(coletor.recebidos) == 1


@pytest.mark.asyncio
async def test_erro_de_payload_nao_trava_a_fila_para_sempre(
    session, proposta, metrics_falsa
):
    """Um evento defeituoso retentado sem fim bloquearia todos os posteriores.

    A fila é ordenada de propósito (o contrato precisa chegar antes de qualquer
    evento sobre ele), e é justamente isso que torna um 400 eterno fatal.
    """
    servidor, coletor = metrics_falsa
    coletor.status_code = 400
    _configurar(session, f"http://127.0.0.1:{servidor.server_address[1]}")

    followup.mark_won(session, proposta.id)
    resultado = await outbox.flush(session)

    assert resultado["pending"] == 0  # saiu da fila
    evento = session.exec(select(OutboxEvent)).first()
    assert evento.sent_at is not None
    assert "400" in evento.last_error  # mas o motivo ficou registrado


@pytest.mark.asyncio
async def test_erro_do_servidor_mantem_o_evento_para_tentar_depois(
    session, proposta, metrics_falsa
):
    """500 é problema da Metrics, não do payload: vale insistir."""
    servidor, coletor = metrics_falsa
    coletor.status_code = 500
    _configurar(session, f"http://127.0.0.1:{servidor.server_address[1]}")

    followup.mark_won(session, proposta.id)
    await outbox.flush(session)

    evento = session.exec(select(OutboxEvent)).first()
    assert evento.sent_at is None
    assert evento.attempts == 1

    # Volta ao normal: entrega na próxima.
    coletor.status_code = 200
    resultado = await outbox.flush(session)
    assert resultado["sent"] == 1


@pytest.mark.asyncio
async def test_a_ordem_de_entrega_e_a_de_criacao(session, proposta, metrics_falsa):
    servidor, coletor = metrics_falsa
    _configurar(session, f"http://127.0.0.1:{servidor.server_address[1]}")

    outbox.enqueue(session, {"external_id": "primeiro"}, "k1")
    outbox.enqueue(session, {"external_id": "segundo"}, "k2")
    session.commit()

    await outbox.flush(session)
    ordem = [r["body"]["external_id"] for r in coletor.recebidos]
    assert ordem == ["primeiro", "segundo"]
