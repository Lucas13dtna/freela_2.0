"""O "Verificando..." da Cloudflare, que passa sozinho.

Caso real de 08/09/2026: a busca na Upwork falhava com BLOQUEIO, e a evidência
salva mostrava a página de resultados JÁ CARREGADA. A explicação era que a
Cloudflare interpõe um interstitial que se resolve em segundos: o
`_check_challenge` rodava no instante seguinte ao `goto`, via a tela de
verificação e abria o disjuntor; o screenshot, tirado depois, já pegava a página
real. Um bloqueio cuja foto mostra tudo funcionando é indepurável.

A distinção que estes testes protegem:

* um interstitial que se resolve sozinho é o que um navegador de verdade também
  espera — desistir dele e tentar mais tarde não passa NUNCA;
* um desafio que exige interação continua parando tudo.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.base import ChallengeDetected
from freela.platforms.upwork import UpworkAdapter
from freela.platforms.workana import WorkanaAdapter

#: Um interstitial que some sozinho depois de 300ms, como o da Cloudflare.
HTML_QUE_PASSA = """
<html><body>
  <div id="cf-chl-widget">Verificando...</div>
  <script>
    setTimeout(function () {
      document.getElementById('cf-chl-widget').remove();
      document.body.insertAdjacentHTML('beforeend', '<div id="pronto">ok</div>');
    }, 300);
  </script>
</body></html>
"""

#: Um que fica na tela — bloqueio de verdade.
HTML_QUE_FICA = """
<html><body><div id="cf-chl-widget">Verificando...</div></body></html>
"""


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(headless=True)
        pagina = await navegador.new_page()
        yield pagina
        await navegador.close()


class TestInterstitialQuePassa:
    async def test_espera_e_segue(self, page, monkeypatch):
        """O caso que quebrava a busca."""
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_TIMEOUT_MS", 5000
        )
        await page.set_content(HTML_QUE_PASSA)
        adapter = UpworkAdapter()

        await adapter._aguardar_interstitial(page)

        assert await page.locator("#cf-chl-widget").count() == 0
        assert await page.locator("#pronto").count() == 1

    async def test_depois_de_passar_nao_ha_desafio(self, page, monkeypatch):
        """A prova do fim ao fim: esperar transforma "bloqueio" em página boa."""
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_TIMEOUT_MS", 5000
        )
        await page.set_content(HTML_QUE_PASSA)
        adapter = UpworkAdapter()

        await adapter._aguardar_interstitial(page)
        await adapter._check_challenge(page)  # não pode levantar


class TestInterstitialQueFica:
    async def test_continua_sendo_bloqueio(self, page, monkeypatch):
        """Esperar não pode virar "ignorar": o que não passa ainda para tudo."""
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_TIMEOUT_MS", 400
        )
        # E o manual junto: sem isto, o teste espera os 3 minutos que o app
        # daria a uma PESSOA para resolver, e a suíte trava.
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_MANUAL_SECONDS", 0.4
        )
        await page.set_content(HTML_QUE_FICA)

        with pytest.raises(ChallengeDetected) as exc:
            await UpworkAdapter()._aguardar_interstitial(page)
        assert "cloudflare" in exc.value.evidence.lower()

    async def test_o_erro_diz_quanto_esperou(self, page, monkeypatch):
        """"Bloqueado" sem dizer o que aconteceu é indepurável."""
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_TIMEOUT_MS", 400
        )
        # E o manual junto: sem isto, o teste espera os 3 minutos que o app
        # daria a uma PESSOA para resolver, e a suíte trava.
        monkeypatch.setattr(
            "freela.platforms.browser_base.INTERSTITIAL_MANUAL_SECONDS", 0.4
        )
        await page.set_content(HTML_QUE_FICA)
        with pytest.raises(ChallengeDetected) as exc:
            await UpworkAdapter()._aguardar_interstitial(page)
        assert "não passou" in exc.value.evidence


class TestPaginaLimpa:
    async def test_sem_interstitial_nao_espera(self, page):
        await page.set_content("<html><body><h1>Resultados</h1></body></html>")
        await UpworkAdapter()._aguardar_interstitial(page)  # retorna na hora

    async def test_workana_nao_paga_por_isto(self, page):
        """Sem `interstitial_markers` no YAML, a função é um no-op — a Workana
        não precisa e não pode ficar mais lenta por causa da Upwork."""
        assert WorkanaAdapter().sel.get(
            "meta", "interstitial_markers", default=[]
        ) == []
        await page.set_content(HTML_QUE_FICA)
        await WorkanaAdapter()._aguardar_interstitial(page)
