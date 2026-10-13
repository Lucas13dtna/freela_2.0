"""A IA sem teto de gasto: quem diz que acabou o crédito é a API.

Em 13/10/2026 o teto mensal bloqueou a análise com créditos sobrando na conta —
o app somava um custo ESTIMADO, que não enxerga recargas. O teto saiu; a falha
real da API vira uma mensagem que diz o motivo. Sem chamar a API.
"""

from __future__ import annotations

import anthropic
import httpx

from freela.services.ai import _erro_da_api


def _erro_400(mensagem: str) -> anthropic.BadRequestError:
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    corpo = {"type": "error", "error": {"type": "invalid_request_error", "message": mensagem}}
    return anthropic.BadRequestError(
        mensagem, response=httpx.Response(400, request=req, json=corpo), body=corpo
    )


def test_sem_credito_diz_que_falta_credito():
    exc = _erro_400(
        "Your credit balance is too low to access the Anthropic API. "
        "Please go to Plans & Billing to upgrade or purchase credits."
    )
    assert "Sem crédito" in str(_erro_da_api(exc))


def test_chave_recusada():
    req = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    exc = anthropic.AuthenticationError(
        "invalid x-api-key", response=httpx.Response(401, request=req), body=None
    )
    assert "chave" in str(_erro_da_api(exc)).lower()


def test_outro_erro_mostra_a_mensagem_da_api():
    assert "max_tokens: too large" in str(_erro_da_api(_erro_400("max_tokens: too large")))
