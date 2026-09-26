"""O parser do Contra, contra os dados REAIS da conta.

O feed do Contra não é lido do HTML — os cards de lá não têm link nem id da
vaga. É lido da resposta GraphQL que o próprio site recebe ao abrir o feed,
capturada em 24/09/2026 com `scripts/capture_network.py` e recortada em
`fixtures/contra_feed.json` (150 vagas, For You).

Estes testes são puros: JSON entra, `LeadRaw` sai, sem navegador.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path

import pytest

from freela.platforms.contra import (
    blocknote_to_text,
    parse_apply_response,
    parse_budget,
    parse_feed,
    parse_job_page,
    parse_money,
)

FIXTURES = Path(__file__).parent / "fixtures"
BASE = "https://contra.com"


def _json(nome: str) -> dict:
    return json.loads((FIXTURES / nome).read_text(encoding="utf-8"))


def _contexto_da_pagina(nome: str) -> dict:
    html = (FIXTURES / nome).read_text(encoding="utf-8")
    bruto = re.search(r'<script[^>]*id="vike_pageContext"[^>]*>(.*?)</script>', html, re.S)
    return json.loads(bruto.group(1))


@pytest.fixture(scope="module")
def leads():
    return parse_feed(_json("contra_feed.json"), BASE)


class TestFeed:
    def test_nenhuma_vaga_se_perde(self, leads):
        """Contagem EXATA: 150 entradas na resposta, 150 leads. Uma vaga que o
        parser derrubasse em silêncio seria uma vaga que você nunca vê."""
        assert len(leads) == 150

    def test_ids_unicos_e_urls_da_vaga(self, leads):
        assert len({lead.external_id for lead in leads}) == 150
        assert all(lead.url.startswith(f"{BASE}/opportunity/") for lead in leads)

    def test_primeira_vaga_campo_a_campo(self, leads):
        """A mesma vaga de `contra_job.html`, conferida contra a página dela."""
        lead = leads[0]
        assert lead.external_id == "WyJKb2IiLDk3NzI3XQ=="
        assert lead.title == (
            "Freelance B2B Content Specialist for Insights Article (First of Many)"
        )
        assert lead.url == (
            "https://contra.com/opportunity/"
            "qY2RsMqq-freelance-b2-b-content-specialist-for-insights-article-first-of-many"
        )
        assert lead.author == "Moconvo"
        assert (lead.budget_min, lead.budget_max, lead.currency) == (300.0, 500.0, "USD")
        assert lead.budget_raw == "$300 - $500"
        assert lead.budget_hourly is False
        assert lead.skills[:3] == ["Content Writer", "Copywriter", "AI Content Editor"]
        assert "NotionAI" in lead.skills  # as ferramentas entram junto com os papéis
        assert lead.already_applied is False

    def test_data_e_a_da_aprovacao_em_hora_local(self, leads):
        """O card mostrava "19m" às 15:01 UTC: bate com `approvedAt` (14:41Z),
        não com `createdAt` (14:33Z)."""
        esperado = (
            datetime.fromisoformat("2026-09-24T14:41:37.581+00:00")
            .astimezone()
            .replace(tzinfo=None)
        )
        assert leads[0].posted_at == esperado
        assert leads[0].posted_at.tzinfo is None  # o banco guarda hora local sem fuso

    def test_todas_em_dolar(self, leads):
        assert {lead.currency for lead in leads} == {"USD"}

    def test_por_hora_e_so_o_por_hora(self, leads):
        """42 vagas por hora no feed capturado. Mensal e semanal NÃO ligam o
        `budget_hourly`: o caminho de hora compararia "$2,500/mês" com as suas
        taxas horárias."""
        por_hora = [lead for lead in leads if lead.budget_hourly]
        assert len(por_hora) == 42
        assert all("/ hr" in lead.budget_raw for lead in por_hora)

        mensais = [lead for lead in leads if "/ mo" in lead.budget_raw]
        assert len(mensais) == 29
        assert not any(lead.budget_hourly for lead in mensais)
        assert len([lead for lead in leads if "/ wk" in lead.budget_raw]) == 2

    def test_pessoa_fisica_usa_o_nome_do_perfil(self, leads):
        """Sem organização, o cliente vem em `owner.userProfile`, com espaço
        sobrando no primeiro nome ("Nidex " + "Design")."""
        assert any(lead.author == "Nidex Design" for lead in leads)
        assert all(lead.author == lead.author.strip() for lead in leads)
        assert all(lead.author for lead in leads)

    def test_pula_anuncio_e_vaga_dispensada(self):
        entrada = _json("contra_feed.json")["data"]["jobFeed"]["edges"][0]
        anuncio = {"node": {"job": None, "ad": {"id": "x"}}}
        dispensada = json.loads(json.dumps(entrada))
        dispensada["node"]["visitorDidDismiss"] = True
        payload = {"data": {"jobFeed": {"edges": [anuncio, dispensada, entrada]}}}
        assert len(parse_feed(payload, BASE)) == 1

    def test_ja_candidatado_vem_do_feed(self):
        entrada = json.loads(
            json.dumps(_json("contra_feed.json")["data"]["jobFeed"]["edges"][0])
        )
        entrada["node"]["visitorDidApply"] = True
        payload = {"data": {"jobFeed": {"edges": [entrada]}}}
        assert parse_feed(payload, BASE)[0].already_applied is True

    def test_resposta_de_erro_e_erro_e_nao_feed_vazio(self):
        """Uma resposta GraphQL com `errors` e sem dados não pode virar "zero
        vagas" — seria o site recusando passando por feed vazio."""
        with pytest.raises(RuntimeError, match="sem dados"):
            parse_feed({"errors": [{"message": "Unauthorized"}], "data": None}, BASE)

    def test_uma_entrada_quebrada_nao_derruba_as_outras(self):
        edges = _json("contra_feed.json")["data"]["jobFeed"]["edges"][:3]
        quebrada = {"node": {"job": {"title": "sem slug nem id"}}}
        payload = {"data": {"jobFeed": {"edges": [edges[0], quebrada, *edges[1:]]}}}
        assert len(parse_feed(payload, BASE)) == 3


class TestOrcamento:
    def test_dinheiro_do_contra(self):
        assert parse_money("USD:300.00000000") == ("USD", 300.0)
        assert parse_money("USD:1500.5") == ("USD", 1500.5)
        assert parse_money("") == ("", None)
        assert parse_money("300") == ("", None)

    def test_milhar_com_virgula_no_texto(self):
        campos = parse_budget(
            {
                "__typename": "MonthlyRateJobBudget",
                "feeMin": "USD:2500.00000000",
                "feeMax": "USD:3000.00000000",
                "estimatedHours": 0,
            }
        )
        assert campos["budget_raw"] == "$2,500 - $3,000 / mo"
        assert campos["budget_hourly"] is False

    def test_por_hora_com_horas_estimadas(self):
        campos = parse_budget(
            {
                "__typename": "HourlyRateJobBudget",
                "feeMin": "USD:25.00000000",
                "feeMax": "USD:35.00000000",
                "estimatedHours": 20,
            }
        )
        assert campos["budget_raw"] == "$25 - $35 / hr · ~20h"
        assert campos["budget_hourly"] is True

    def test_valor_unico(self):
        campos = parse_budget(
            {"__typename": "FixedPriceJobBudget", "feeMin": "USD:800.00000000",
             "feeMax": "USD:800.00000000"}
        )
        assert campos["budget_raw"] == "$800"

    def test_tipo_desconhecido_nao_derruba(self):
        campos = parse_budget({"__typename": "EquityJobBudget"})
        assert campos["budget_raw"] == "EquityJobBudget"
        assert campos["budget_min"] is None and campos["budget_max"] is None

    def test_sem_orcamento(self):
        assert parse_budget(None)["budget_raw"] == ""


class TestPaginaDaVaga:
    def test_briefing_completo_com_estrutura(self):
        detalhe, fatos = parse_job_page(_contexto_da_pagina("contra_job.html"))
        assert detalhe.description.startswith("Overview:\nWe are seeking a skilled")
        assert "\n• " in detalhe.description  # a lista de expectativas
        assert detalhe.extra == {"duration": "1 week", "client": "Moconvo"}
        assert detalhe.client_verified is False
        assert fatos == {"can_apply": True, "already_applied": False, "status": "POSTED"}

    def test_outra_vaga_por_hora_sem_prazo(self):
        """`contra_applied.html` é o registro de outra vaga (por hora, sem
        `duration`). Sem prazo, a chave não aparece — em vez de "None weeks"."""
        detalhe, _ = parse_job_page(_contexto_da_pagina("contra_applied.html"))
        assert "duration" not in detalhe.extra
        assert detalhe.description.startswith("Introduction:")

    def test_ja_candidatado_pela_pagina(self):
        contexto = _contexto_da_pagina("contra_job.html")
        registros = contexto["publicAppConfiguration"]["relayRecordMap"]
        job = next(r for r in registros.values() if r.get("__typename") == "Job")
        job["visitorJobCandidate"] = {"__ref": "x"}
        _, fatos = parse_job_page(contexto)
        assert fatos["already_applied"] is True

    def test_pagina_sem_vaga(self):
        with pytest.raises(ValueError):
            parse_job_page({"publicAppConfiguration": {"relayRecordMap": {}}})


class TestBlocknote:
    def test_numerada_aninhada_e_link(self):
        blocos = [
            {"type": "numberedListItem", "content": [{"type": "text", "text": "um"}]},
            {
                "type": "numberedListItem",
                "content": [
                    {"type": "text", "text": "veja "},
                    {"type": "link", "href": "x", "content": [{"type": "text", "text": "aqui"}]},
                ],
                "children": [
                    {"type": "bulletListItem", "content": [{"type": "text", "text": "filho"}]}
                ],
            },
            {"type": "paragraph", "content": []},
            {"type": "paragraph", "content": [{"type": "text", "text": "fim"}]},
        ]
        assert blocknote_to_text(blocos) == "1. um\n2. veja aqui\n  • filho\nfim"

    def test_vazio(self):
        assert blocknote_to_text(None) == ""


class TestRespostaDoEnvio:
    def test_a_resposta_real_de_um_envio(self):
        """A mutação capturada no envio de verdade de 24/09/2026."""
        resultado = parse_apply_response(_json("contra_apply_response.json"))
        assert resultado.ok is True

    def test_erro_do_servidor_vira_motivo(self):
        resultado = parse_apply_response(
            {"errors": [{"message": "You have already applied"}], "data": None}
        )
        assert resultado.ok is False
        assert "already applied" in resultado.message

    def test_sem_confirmacao_nao_e_sucesso(self):
        """`visitorHasApplied` ausente ou falso NÃO é sucesso: é o único sinal."""
        payload = {"data": {"applyForJobPosting": {"jobPosting": {"visitorHasApplied": False}}}}
        assert parse_apply_response(payload).ok is False
        assert parse_apply_response({}).ok is False
