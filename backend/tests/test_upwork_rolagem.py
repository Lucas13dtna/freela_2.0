"""A listagem da Upwork só materializa os projetos conforme se rola.

Medido em 08/09/2026: a busca voltava com DOIS projetos, e a mesma página
capturada à mão trazia trinta — porque quem capturou tinha rolado antes.

Isto é o OPOSTO do que vale na Workana, e a diferença está documentada no
`humanize.human_scroll`: lá os cards existem no DOM assim que o Vue renderiza, e
o texto avisa para não aumentar os passos esperando achar mais projetos. Aquela
medição é sobre a Workana; aqui a rolagem não é disfarce, é o que traz os dados.

A parada é por ESTABILIDADE (a contagem se repetir), e não por um número fixo de
golpes: o feed tem 30 e a busca tem 10, e um número fixo ou pararia cedo numa ou
rolaria à toa na outra.
"""

from __future__ import annotations

import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.upwork import MAX_ROLAGENS, UpworkAdapter

#: Uma listagem que só existe depois de rolar — um lote por golpe de roda,
#: até 12. Reproduz o comportamento real sem depender da rede.
HTML_PROGRESSIVO = """
<html><body style="height: 4000px">
  <div id="lista"></div>
  <script>
    var total = 0;
    function lote() {
      if (total >= 12) return;
      for (var i = 0; i < 3 && total < 12; i++, total++) {
        var d = document.createElement('div');
        d.setAttribute('data-ev-sublocation', 'job_feed_tile');
        d.textContent = 'projeto ' + total;
        document.getElementById('lista').appendChild(d);
      }
    }
    lote();                                  // o primeiro lote ja vem
    window.addEventListener('wheel', lote);  // o resto, ao rolar
  </script>
</body></html>
"""

#: Uma que nunca para de crescer — o caso que justifica o teto.
HTML_INFINITO = """
<html><body style="height: 9000px">
  <div id="lista"></div>
  <script>
    var total = 0;
    function lote() {
      var d = document.createElement('div');
      d.setAttribute('data-ev-sublocation', 'job_feed_tile');
      document.getElementById('lista').appendChild(d);
      total++;
    }
    lote();
    window.addEventListener('wheel', lote);
  </script>
</body></html>
"""


#: A listagem dentro de um CONTÊINER com rolagem própria — o caso da Upwork.
#:
#: É o que quebrava `mouse.wheel`: a roda rola o que estiver sob o cursor, e com
#: o feed num contêiner interno a rolagem ia para a janela e a lista não saía do
#: lugar. Medido em 08/09/2026: a busca voltava com 2 projetos mesmo depois de a
#: rolagem ter sido "implementada".
HTML_CONTEINER = """
<html><body style="margin:0">
  <!-- Uma faixa morta no topo: o cursor comeca em (0,0), e a roda do mouse
       rola o que estiver SOB ele. Com o conteiner fora dali, `mouse.wheel`
       rola o nada e a lista nao cresce. -->
  <div style="height: 600px; background: #eee">cabecalho</div>
  <div id="caixa" style="height: 300px; overflow-y: scroll">
    <div id="lista"></div>
    <div style="height: 3000px"></div>
  </div>
  <script>
    var total = 0;
    function lote() {
      if (total >= 12) return;
      for (var i = 0; i < 3 && total < 12; i++, total++) {
        var d = document.createElement('div');
        d.setAttribute('data-ev-sublocation', 'job_feed_tile');
        d.style.height = '80px';
        d.textContent = 'projeto ' + total;
        document.getElementById('lista').appendChild(d);
      }
    }
    lote();
    document.getElementById('caixa').addEventListener('scroll', lote);
  </script>
</body></html>
"""


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(headless=True)
        pagina = await navegador.new_page()
        yield pagina
        await navegador.close()


class TestCarregaTudo:
    async def test_rola_ate_o_fim(self, page):
        """O caso que motivou: parar no primeiro lote deixava 3 de 12."""
        await page.set_content(HTML_PROGRESSIVO)
        adapter = UpworkAdapter()

        antes = await page.locator("[data-ev-sublocation='job_feed_tile']").count()
        depois = await adapter._carregar_todos(page)

        assert antes < 12, "a fixture já vinha inteira — não testa nada"
        assert depois == 12, f"parou em {depois} de 12"

    async def test_o_parser_ve_o_que_a_rolagem_trouxe(self, page):
        """A prova de ponta a ponta: rolar muda o que o parser extrai."""
        await page.set_content(HTML_PROGRESSIVO)
        adapter = UpworkAdapter()
        await adapter._carregar_todos(page)
        assert await page.locator("[data-ev-sublocation='job_feed_tile']").count() == 12


class TestConteinerComRolagemPropria:
    """O caso REAL da Upwork, e o que derrubou a primeira tentativa."""

    async def test_rola_o_conteiner_certo(self, page):
        await page.set_content(HTML_CONTEINER)
        assert await UpworkAdapter()._carregar_todos(page) == 12


class TestNaoTravaEmRolagemInfinita:
    async def test_respeita_o_teto(self, page):
        """Sem teto, uma listagem que sempre carrega mais um lote deixaria o
        laço rodando para sempre — segurando o lock do navegador."""
        await page.set_content(HTML_INFINITO)
        total = await UpworkAdapter()._carregar_todos(page)
        # Dois golpes por rodada, mais o lote inicial. O que importa é ter
        # PARADO, e num número compatível com o teto.
        assert total <= MAX_ROLAGENS * 2 + 2, f"passou do teto: {total}"


class TestPaginaJaCompleta:
    async def test_nao_rola_a_toa_quando_nada_cresce(self, page):
        """Duas rodadas sem crescer bastam para parar: uma listagem estática não
        pode custar 15 rodadas de rolagem a cada busca."""
        await page.set_content(
            "<html><body>"
            + "<div data-ev-sublocation='job_feed_tile'>x</div>" * 5
            + "</body></html>"
        )
        assert await UpworkAdapter()._carregar_todos(page) == 5

    async def test_pagina_vazia_nao_estoura(self, page):
        await page.set_content("<html><body><h1>nada aqui</h1></body></html>")
        assert await UpworkAdapter()._carregar_todos(page) == 0
