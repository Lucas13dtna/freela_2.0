"""Detecção de sessão expirada.

O modo de falha mais traiçoeiro que existe aqui: deslogado, a Workana devolve a
página de LOGIN com HTTP 200. O parser não encontra card nenhum, a busca
"termina com sucesso" trazendo ZERO projetos, e você conclui que não há trabalho
no mercado — quando na verdade a sua sessão caiu.

Era exatamente o que o v1 fazia. Este teste garante que não volte a acontecer.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.base import NotLoggedIn
from freela.platforms.workana import WorkanaAdapter

#: Uma página de login da Workana, reduzida ao essencial: o link de login que
#: só existe quando NÃO estamos autenticados.
PAGINA_DE_LOGIN = """
<html><body>
  <nav>
    <a href="/login">Entrar</a>
    <a href="/register">Cadastre-se</a>
  </nav>
  <div id="projects"></div>
</body></html>
"""

#: A mesma página, logado: sem link de login, e com um projeto na listagem.
PAGINA_LOGADA = """
<html><body>
  <nav><a href="/dashboard">Meu painel</a></nav>
  <div id="projects">
    <div class="project-item js-project">
      <h2 class="h3 project-title">
        <span title="Vídeo explicativo para SaaS">
          <a href="/job/video-explicativo-saas">Vídeo explicativo...</a>
        </span>
      </h2>
      <div class="project-main-details">
        <span class="date">Publicado: há 2 horas</span>
        <span class="bids">Propostas: 3</span>
      </div>
      <div class="values">R$ 500 - 1.300</div>
      <div class="html-desc project-details">Somos uma plataforma B2B.</div>
      <span class="author-info user-name">Marcelo T.</span>
    </div>
  </div>
</body></html>
"""


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        p = await b.new_page()
        yield p
        await b.close()


class TestSessaoExpirada:
    async def test_deslogado_levanta_erro_em_vez_de_devolver_lista_vazia(self, page):
        await page.set_content(PAGINA_DE_LOGIN)
        adapter = WorkanaAdapter()

        with pytest.raises(NotLoggedIn) as exc:
            await adapter._assert_logged_in(page)

        assert "expirou" in str(exc.value)
        assert exc.value.platform == "Workana"
        assert "login" in exc.value.login_url

    async def test_o_perigo_concreto_zero_leads_parece_sucesso(self, page):
        """A prova de que o erro precisa existir.

        Sem o `_assert_logged_in`, o parser roda na página de login sem reclamar
        e devolve uma lista vazia — indistinguível de "não há projetos hoje".
        """
        await page.set_content(PAGINA_DE_LOGIN)
        leads = await WorkanaAdapter().parse_listing(page)
        assert leads == [], "o parser não acha nada na página de login..."
        # ...e é justamente por isso que a checagem de login não é opcional.

    async def test_logado_nao_levanta_nada(self, page):
        await page.set_content(PAGINA_LOGADA)
        await WorkanaAdapter()._assert_logged_in(page)  # não deve levantar

    async def test_logado_encontra_o_projeto(self, page):
        await page.set_content(PAGINA_LOGADA)
        leads = await WorkanaAdapter().parse_listing(page)
        assert len(leads) == 1
        assert leads[0].title == "Vídeo explicativo para SaaS"


class TestPaginacao:
    def test_a_url_da_segunda_pagina_leva_o_parametro(self):
        from freela.platforms.base import SearchFilters

        adapter = WorkanaAdapter()
        url1 = adapter.search_url(SearchFilters(), page_number=1)
        url2 = adapter.search_url(SearchFilters(), page_number=2)

        assert "page=" not in url1
        assert "page=2" in url2

    def test_paginas_diferentes_geram_urls_diferentes(self):
        from freela.platforms.base import SearchFilters

        adapter = WorkanaAdapter()
        urls = {adapter.search_url(SearchFilters(), page_number=n) for n in (1, 2, 3)}
        assert len(urls) == 3
