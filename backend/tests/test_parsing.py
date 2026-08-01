"""Testes das utilidades de parsing.

Vários destes existem para travar bugs concretos do v1 — se alguém reintroduzir
o `str.strip()` no lugar do `removesuffix`, um teste quebra.
"""

from __future__ import annotations

from datetime import datetime

import pytest

from freela.platforms import parsing


class TestStripSuffix:
    def test_remove_o_sufixo_de_verdade(self):
        assert parsing.strip_suffix("Um projeto legal... Ver mais detalhes", "... Ver mais detalhes") == "Um projeto legal"

    def test_nao_corroi_o_texto_como_o_str_strip_do_v1_fazia(self):
        # O bug do v1: "vídeo institucional".strip("... Ver mais detalhes")
        # removia as letras finais porque strip() trata o argumento como um
        # CONJUNTO de caracteres, não como sufixo.
        texto = "Preciso de um vídeo institucional"
        assert parsing.strip_suffix(texto, "... Ver mais detalhes") == texto
        # Prova de que o comportamento do v1 realmente destruía o texto:
        assert texto.strip("... Ver mais detalhes") != texto

    def test_sem_o_sufixo_devolve_intacto(self):
        assert parsing.strip_suffix("Animação 2D", "... Ver mais") == "Animação 2D"


class TestParseMoney:
    @pytest.mark.parametrize(
        "texto,esperado",
        [
            ("R$ 250,00 - R$ 500,00", (250.0, 500.0)),
            ("R$ 800,00 - R$ 1.500,00", (800.0, 1500.0)),
            ("Menos de R$ 250,00", (None, 250.0)),
            ("Mais de R$ 5.000,00", (5000.0, None)),
            ("R$ 800,00", (800.0, 800.0)),
            ("A combinar", (None, None)),
            ("", (None, None)),
        ],
    )
    def test_formatos_da_workana(self, texto, esperado):
        assert parsing.parse_money(texto) == esperado

    def test_milhar_brasileiro_nao_vira_decimal(self):
        # "1.500,00" são mil e quinhentos, não um e meio.
        assert parsing.parse_money("R$ 1.500,00") == (1500.0, 1500.0)

    @pytest.mark.parametrize(
        "texto,esperado",
        [
            # Formatos REAIS capturados da Workana (sem centavos). Um float()
            # ingênuo lia "2.500" como 2.5 e destruía a faixa.
            ("R$ 2.500 - 5.000", (2500.0, 5000.0)),
            ("R$ 500 - 1.300", (500.0, 1300.0)),
            ("R$ 250 - 500", (250.0, 500.0)),
            ("Menos de R$ 250", (None, 250.0)),
            ("R$ 10.000 - 20.000", (10000.0, 20000.0)),
        ],
    )
    def test_faixas_sem_centavos_do_site_real(self, texto, esperado):
        assert parsing.parse_money(texto) == esperado

    def test_minimo_e_maximo_nao_trocam_de_lugar(self):
        # O bug: "R$ 500 - 1.300" virava (1.3, 500.0) porque 1.3 < 500.
        minimo, maximo = parsing.parse_money("R$ 500 - 1.300")
        assert minimo < maximo
        assert (minimo, maximo) == (500.0, 1300.0)


class TestTrabalhoPorHora:
    """Formatos reais capturados da Workana.

    Tratar valor/hora como orçamento de projeto levaria o app a propor R$ 1.200
    num trabalho cobrado por hora.
    """

    @pytest.mark.parametrize(
        "texto",
        [
            "Menos de R$ 80 / hora",
            "R$ 100 - 230 / hora",
            "R$ 50/hora",
            "Less than $20 / hour",
        ],
    )
    def test_detecta_valor_por_hora(self, texto):
        assert parsing.is_hourly(texto) is True

    @pytest.mark.parametrize(
        "texto",
        ["R$ 500 - 1.300", "Menos de R$ 250", "R$ 2.500 - 5.000", "A combinar"],
    )
    def test_nao_confunde_projeto_com_hora(self, texto):
        assert parsing.is_hourly(texto) is False


class TestParseBids:
    @pytest.mark.parametrize(
        "texto,esperado",
        [("2 propostas", 2), ("0 propostas", 0), ("14 propostas", 14), ("sem propostas", None)],
    )
    def test_extrai_numero(self, texto, esperado):
        assert parsing.parse_bids(texto) == esperado


class TestParseRelativeDate:
    def test_minutos(self):
        agora = datetime(2026, 7, 14, 12, 0)
        resultado = parsing.parse_relative_date("Publicado há 8 minutos", now=agora)
        assert resultado == datetime(2026, 7, 14, 11, 52)

    def test_horas(self):
        agora = datetime(2026, 7, 14, 12, 0)
        assert parsing.parse_relative_date("há 3 horas", now=agora) == datetime(2026, 7, 14, 9, 0)

    def test_dias(self):
        agora = datetime(2026, 7, 14, 12, 0)
        assert parsing.parse_relative_date("há 1 dia", now=agora) == datetime(2026, 7, 13, 12, 0)

    def test_ingles_tambem(self):
        agora = datetime(2026, 7, 14, 12, 0)
        assert parsing.parse_relative_date("2 hours ago", now=agora) == datetime(2026, 7, 14, 10, 0)

    def test_texto_irreconhecivel_devolve_none_em_vez_de_mentir(self):
        assert parsing.parse_relative_date("uma eternidade atrás") is None


class TestExternalId:
    def test_slug_estavel_da_url(self):
        assert (
            parsing.external_id_from_url("https://www.workana.com/job/video-explicativo-saas")
            == "video-explicativo-saas"
        )

    def test_ignora_querystring(self):
        assert (
            parsing.external_id_from_url("https://www.workana.com/job/abc?ref=listing") == "abc"
        )
