"""A análise do briefing: portfólios primeiro, texto curto.

Pedido do Lucas em 02/10/2026: a função principal de "Analisar briefing" é
escolher os portfólios; o texto deve dizer só a entrega esperada e os pontos de
atenção, de forma objetiva. Os limites vão no pedido ao modelo E no código,
porque o modelo descumpre limite em silêncio. Sem chamar a API.
"""

from __future__ import annotations

from freela.services.ai import (
    _ANALYSIS_SCHEMA,
    PORTFOLIO_MAX_SUGERIDOS,
    RED_FLAGS_MAX,
    BriefingAnalysis,
    _aparar,
)


def _analise(**kw) -> BriefingAnalysis:
    base = dict(service_type="Explicativo", budget_realism="realista", summary="Um vídeo.")
    return BriefingAnalysis(**{**base, **kw})


def test_portfolios_sao_o_primeiro_campo_e_obrigatorio():
    schema = _ANALYSIS_SCHEMA
    assert next(iter(schema["properties"])) == "suggested_portfolio_refs"
    assert "suggested_portfolio_refs" in schema["required"]


def test_corta_portfolios_no_teto_mantendo_a_ordem():
    a = _analise(suggested_portfolio_refs=["a", "b", "c", "d", "e"])
    _aparar(a, PORTFOLIO_MAX_SUGERIDOS["contra"])
    assert a.suggested_portfolio_refs == ["a", "b", "c"]


def test_corta_pontos_de_atencao():
    a = _analise(red_flags=[f"p{i}" for i in range(6)])
    _aparar(a, 3)
    assert len(a.red_flags) == RED_FLAGS_MAX


def test_abaixo_do_teto_nao_mexe():
    a = _analise(suggested_portfolio_refs=["a"], red_flags=["x"])
    _aparar(a, 4)
    assert a.suggested_portfolio_refs == ["a"]
    assert a.red_flags == ["x"]


def test_schema_valido_para_saida_estruturada():
    """A saída estruturada exige objeto fechado; o `tool_choice` forçado, que
    o Claude Opus 5.5 recusa com 400, não pode voltar."""
    assert _ANALYSIS_SCHEMA["additionalProperties"] is False
    assert set(_ANALYSIS_SCHEMA["required"]) == set(_ANALYSIS_SCHEMA["properties"])
