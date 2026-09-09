"""Dinheiro em duas moedas — e o erro espelhado que isso cria.

Os formatos brasileiro e americano são o inverso um do outro: em real o ponto é
milhar e a vírgula é decimal; em dólar é o contrário. O mesmo texto "1,500" vale
mil e quinhentos numa moeda e um e meio na outra, **e as duas leituras são
números plausíveis** — não há como um teste de sanidade genérico pegar isso.

O caso concreto, medido na Upwork em 06/09/2026: `parse_money("$3,000")`
devolvia `(0.0, 3.0)`. Não só o valor errado — uma FAIXA com piso zerado, o que
além do preço envenena `expected_floor` e `score_budget`. Metade dos cards da
listagem traz valor nesse formato.

É o mesmo bug que o `_to_float` já documentava ter custado caro do lado
brasileiro ("R$ 500 - 1.300" virando (1.3, 500.0), com mínimo e máximo
trocados), agora do outro lado do espelho.
"""

from __future__ import annotations

import pytest

from freela.platforms.parsing import parse_currency, parse_money
from freela.services.money import format_amount, parse_amount, symbol


class TestDeteccaoDeMoeda:
    @pytest.mark.parametrize(
        "texto, esperado",
        [
            ("R$ 2.500", "BRL"),
            ("r$ 800,00", "BRL"),
            ("$3,000", "USD"),
            ("US$ 1,200", "USD"),
            ("USD 500", "USD"),
            ("€ 900", "EUR"),
        ],
    )
    def test_detecta_pelo_simbolo(self, texto, esperado):
        assert parse_currency(texto) == esperado

    def test_reais_vence_dolar(self):
        """'R$' CONTÉM '$'. Testado na ordem errada, todo valor da Workana
        viraria dólar — e a conta erraria por um fator de cinco."""
        assert parse_currency("R$ 1.500,00") == "BRL"

    def test_sem_simbolo_assume_brl(self):
        """A Workana veio primeiro e todo dado já gravado é dela: mudar este
        default reinterpretaria o passado."""
        assert parse_currency("2500") == "BRL"


class TestOBugDoMilharAmericano:
    """O que motivou este módulo."""

    def test_tres_mil_dolares_nao_e_tres(self):
        assert parse_money("$3,000") == (3000.0, 3000.0)

    def test_cinco_mil_dolares_nao_e_cinco(self):
        assert parse_money("$5,000") == (5000.0, 5000.0)

    def test_nao_inventa_faixa_com_piso_zero(self):
        """O sintoma exato de antes: (0.0, 3.0) para um projeto de $3.000."""
        minimo, maximo = parse_money("$3,000")
        assert minimo == maximo, "virou faixa onde havia um valor só"
        assert minimo != 0.0, "piso zerado envenena expected_floor e score_budget"

    def test_decimal_americano(self):
        assert parse_money("$1,500.50") == (1500.5, 1500.5)

    def test_valor_pequeno_sem_separador(self):
        assert parse_money("$10") == (10.0, 10.0)

    def test_faixa_em_dolar(self):
        assert parse_money("$3,000 - $5,000") == (3000.0, 5000.0)


class TestWorkanaNaoRegrediu:
    """Nenhuma das dezenas de chamadas existentes passou a mandar a moeda —
    a detecção pelo símbolo é o que mantém tudo isso intacto."""

    @pytest.mark.parametrize(
        "texto, esperado",
        [
            ("R$ 250,00 - R$ 500,00", (250.0, 500.0)),
            ("R$ 2.500 - 5.000", (2500.0, 5000.0)),
            ("Menos de R$ 250,00", (None, 250.0)),
            ("Mais de R$ 5.000,00", (5000.0, None)),
            ("R$ 800,00", (800.0, 800.0)),
            ("", (None, None)),
        ],
    )
    def test_formatos_da_workana(self, texto, esperado):
        assert parse_money(texto) == esperado

    def test_o_bug_brasileiro_continua_consertado(self):
        """'R$ 500 - 1.300' já virou (1.3, 500.0) uma vez. Não pode voltar."""
        minimo, maximo = parse_money("R$ 500 - 1.300")
        assert (minimo, maximo) == (500.0, 1300.0)
        assert minimo < maximo, "mínimo e máximo trocados"


class TestMoedaExplicita:
    def test_moeda_explicita_vence_a_deteccao(self):
        """Um número sem símbolo, num lead que já se sabe ser em dólar."""
        assert parse_money("3,000", "USD") == (3000.0, 3000.0)

    def test_o_mesmo_texto_muda_de_valor_com_a_moeda(self):
        """A razão de tudo isto existir, num teste só."""
        assert parse_money("1,500", "USD") == (1500.0, 1500.0)
        assert parse_money("1,500", "BRL") == (1.5, 1.5)


class TestFormatacao:
    @pytest.mark.parametrize(
        "valor, moeda, esperado",
        [
            (2500, "BRL", "R$ 2.500"),
            (800, "BRL", "R$ 800"),
            (1200, "USD", "US$ 1,200"),
            (3000, "USD", "US$ 3,000"),
            (0, "BRL", "R$ 0"),
        ],
    )
    def test_separador_segue_a_moeda(self, valor, moeda, esperado):
        assert format_amount(valor, moeda) == esperado

    def test_com_centavos(self):
        assert format_amount(1234.5, "USD", 2) == "US$ 1,234.50"
        assert format_amount(1234.5, "BRL", 2) == "R$ 1.234,50"

    def test_moeda_desconhecida_usa_o_codigo(self):
        """Feio, mas honesto — melhor que assumir um símbolo errado."""
        assert symbol("JPY") == "JPY"
        assert format_amount(500, "JPY").startswith("JPY ")

    def test_ida_e_volta(self):
        for valor, moeda in [(2500, "BRL"), (3000, "USD"), (10, "USD")]:
            assert parse_amount(format_amount(valor, moeda)) == float(valor)
