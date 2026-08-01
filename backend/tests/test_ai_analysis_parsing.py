"""A análise da IA precisa aguentar o que o modelo REALMENTE devolve.

Bug real (500 intermitente na cara do usuário, DEPOIS da chamada já paga): os
refs de portfólio da Workana são índices numéricos, então o modelo às vezes
devolve `[1, 3]` (números JSON) em vez de `["1", "3"]`. O Pydantic v2 não
converte int→str, e a análise estourava — mas só às vezes, dependendo do humor
do modelo. Estes testes travam a normalização.
"""

from __future__ import annotations

import pytest

from freela.services.ai import BriefingAnalysis


def test_refs_de_portfolio_como_inteiros_sao_aceitos():
    """O caso EXATO que quebrou em produção: suggested_portfolio_refs=[1, 3]."""
    a = BriefingAnalysis.model_validate(
        {
            "service_type": "Explicativo",
            "budget_realism": "inflado",
            "suggested_portfolio_refs": [1, 3],
            "summary": "resumo",
        }
    )
    assert a.suggested_portfolio_refs == ["1", "3"]


def test_strings_continuam_funcionando():
    a = BriefingAnalysis.model_validate(
        {
            "service_type": "Explicativo",
            "budget_realism": "realista",
            "suggested_portfolio_refs": ["0"],
            "suggested_attachment_names": ["CoinOTC_SAAS.mp4"],
            "summary": "resumo",
        }
    )
    assert a.suggested_portfolio_refs == ["0"]
    assert a.suggested_attachment_names == ["CoinOTC_SAAS.mp4"]


def test_listas_ausentes_ou_nulas_viram_vazio():
    a = BriefingAnalysis.model_validate(
        {
            "service_type": "Edição",
            "budget_realism": "por_hora",
            "red_flags": None,
            "summary": "x",
        }
    )
    assert a.red_flags == []
    assert a.suggested_portfolio_refs == []


def test_valor_solto_fora_de_lista_e_normalizado():
    a = BriefingAnalysis.model_validate(
        {
            "service_type": "X",
            "budget_realism": "baixo",
            "suggested_portfolio_refs": 2,  # não é lista
            "summary": "y",
        }
    )
    assert a.suggested_portfolio_refs == ["2"]


@pytest.mark.parametrize(
    "entrada,esperado",
    [("5", 5), (5.0, 5), (-30, -20), (99, 20), ("lixo", 0), (None, 0)],
)
def test_score_adjustment_e_coagido_e_limitado(entrada, esperado):
    a = BriefingAnalysis.model_validate(
        {
            "service_type": "X",
            "budget_realism": "realista",
            "score_adjustment": entrada,
            "summary": "y",
        }
    )
    assert a.score_adjustment == esperado
