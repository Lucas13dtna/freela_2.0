"""O contrato de fonte de leads.

A abstração existe por uma assimetria concreta da Upwork: a **coleta** tem API
oficial, o **envio** não tem. Amarrar as duas no mesmo objeto obrigaria a via
API a arrastar um navegador que não usa.

O que estes testes protegem não é "a fonte busca" — é que os METADADOS existem e
são consumidos. Um Protocol declarado e nunca lido é documentação com sintaxe de
código: quando a segunda fonte chegar, ninguém descobre que ele estava errado.

A Workana entra aqui de propósito, antes de a Upwork existir. Um contrato que só
o adapter novo implementa é um contrato que se descobre errado no pior momento.
"""

from __future__ import annotations

import pytest

from freela.platforms.discovery import LeadSource, SourceHealth
from freela.platforms.workana import WorkanaAdapter
from freela.services.leads import ADAPTERS, get_adapter, get_source


class TestContrato:
    def test_a_workana_satisfaz_o_protocolo(self):
        assert isinstance(WorkanaAdapter(), LeadSource)

    @pytest.mark.parametrize("nome", sorted(ADAPTERS))
    def test_toda_plataforma_registrada_e_uma_fonte(self, nome):
        """Vale para as que existem hoje e para as que vierem."""
        assert isinstance(get_source(nome), LeadSource)

    @pytest.mark.parametrize("nome", sorted(ADAPTERS))
    def test_metadados_coerentes(self, nome):
        fonte = get_source(nome)
        assert fonte.platform == nome, "a fonte aponta para outra plataforma"
        assert isinstance(fonte.uses_browser, bool)
        assert fonte.min_poll_seconds > 0, "um piso zerado é varredura sem freio"

    def test_a_fonte_se_identifica_separado_da_plataforma(self):
        """"upwork:api" e "upwork:scraping" são fontes da MESMA plataforma.

        Sem os dois campos, o log diria só "upwork" e não haveria como saber por
        qual caminho a busca foi — que é a primeira pergunta quando ela não acha
        nada.
        """
        fonte = get_source("workana")
        assert fonte.source_name == "workana:scraping"
        assert fonte.platform == "workana"


class TestEscolhaDaFonte:
    def test_plataforma_com_um_caminho_e_a_propria_fonte(self):
        """A Workana só raspa; um embrulho seria indireção sem escolha."""
        assert get_source("workana") is get_adapter("workana")

    def test_plataforma_desconhecida_levanta(self):
        with pytest.raises(LookupError):
            get_source("nao_existe")

    def test_delega_para_source_quando_o_adapter_escolhe(self, monkeypatch):
        """O caminho da Upwork, que terá scraping E API.

        A escolha é relida a cada chamada, e não guardada: com `ADAPTERS` sendo
        singleton de módulo, guardar faria uma troca nos Ajustes só valer no
        próximo restart.
        """
        chamadas = []

        class _FonteFalsa:
            source_name = "falsa:api"
            platform = "falsa"
            uses_browser = False
            min_poll_seconds = 180
            max_search_pages = 1

            async def search(self, filters): return []
            async def fetch_detail(self, url): ...
            async def account_info(self): ...
            async def healthcheck(self): return SourceHealth(True)

        escolhida = _FonteFalsa()

        class _AdapterComEscolha:
            name = "falsa"

            def source(self):
                chamadas.append(1)
                return escolhida

        monkeypatch.setitem(ADAPTERS, "falsa", _AdapterComEscolha())

        assert get_source("falsa") is escolhida
        get_source("falsa")
        assert len(chamadas) == 2, "a escolha foi guardada em vez de relida"

    def test_a_fonte_falsa_tambem_satisfaz_o_protocolo(self):
        """Guarda contra o teste acima passar com um objeto que não serve."""

        class _FonteFalsa:
            source_name = "falsa:api"
            platform = "falsa"
            uses_browser = False
            min_poll_seconds = 180
            max_search_pages = 1

            async def search(self, filters): return []
            async def fetch_detail(self, url): ...
            async def account_info(self): ...
            async def healthcheck(self): return SourceHealth(True)

        assert isinstance(_FonteFalsa(), LeadSource)


class TestPisoDePoll:
    def test_scraping_e_conservador(self):
        """Cada ciclo é uma visita real ao site — não pode ser de minuto em
        minuto. Uma fonte de API poderá ser mais frouxa; esta não."""
        assert get_source("workana").min_poll_seconds >= 300

    def test_o_poller_le_o_piso_da_fonte(self):
        """Sem isto, o metadado seria decorativo."""
        from freela.services.poller import LeadPoller

        assert LeadPoller("workana")._piso_da_fonte() == 300

    def test_piso_cai_no_padrao_quando_a_fonte_falha(self):
        """Uma plataforma sem adapter não pode derrubar o cálculo do intervalo."""
        from freela.services.poller import PISO_ABSOLUTO_SEGUNDOS, LeadPoller

        assert LeadPoller("nao_existe")._piso_da_fonte() == PISO_ABSOLUTO_SEGUNDOS

    def test_toda_fonte_declara_teto_de_paginas(self):
        """As páginas são abertas EM PARALELO, uma aba cada.

        Sem um teto por fonte, a Upwork herdava o `search_pages` global (3, o da
        Workana) e abria três navegações simultâneas contra a Cloudflare — que é
        sinal de robô por si só, e derrubava a busca inteira quando a página 3
        não renderizava (08/09/2026).
        """
        for nome in ADAPTERS:
            teto = get_source(nome).max_search_pages
            assert teto >= 1, f"{nome}: teto de páginas inválido"

    def test_a_upwork_varre_uma_pagina_so(self):
        """A página 1 por recência já traz os 30 mais novos; a 2 e a 3 custam
        duas navegações a mais e não trazem nada que o poll precise."""
        assert get_source("upwork").max_search_pages == 1

    def test_na_duvida_o_poller_assume_navegador(self):
        """Tratar uma fonte de navegador como se não fosse faria o poller
        ignorar o disjuntor — que é como um captcha vira conta suspensa."""
        from freela.services.poller import LeadPoller

        assert LeadPoller("nao_existe")._usa_navegador() is True
