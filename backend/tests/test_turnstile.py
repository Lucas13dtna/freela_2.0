"""O Turnstile dentro do formulário de proposta.

Em 12/08/2026 a Workana passou a exigir um Turnstile COMO CAMPO do formulário de
proposta — não é página de bloqueio, é um checkbox obrigatório, intermitente (a
Cloudflare decide por score de risco). O `_submit` clicava em "Enviar orçamento"
com o campo vazio, a Workana respondia "preencha o CAPTCHA", o formulário ficava
na tela, e o detector de desafio lia isso como bloqueio: **uma proposta que
precisava de um clique parava o app inteiro.**

O que estes testes fixam:

1. o marcador de Turnstile NÃO abre o disjuntor dentro do formulário
   (`embedded_ok`), mas continua abrindo em qualquer outro lugar;
2. o token — não a aparência do checkbox — é o que decide se está resolvido.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.base import ChallengeDetected
from freela.platforms.workana import WorkanaAdapter

#: O formulário real: widget embutido, logo acima do botão de envio.
FORM_COM_TURNSTILE = """
<html><body>
  <form>
    <input id="Amount" value="500">
    <textarea id="BidContent">proposta</textarea>
    <div class="cf-turnstile" data-sitekey="0x4AAA">
      <iframe src="https://challenges.cloudflare.com/cdn-cgi/challenge-platform/turnstile/if/"></iframe>
      <input name="cf-turnstile-response" value="">
    </div>
    <input type="submit" value="Enviar orçamento">
  </form>
</body></html>
"""

FORM_RESOLVIDO = FORM_COM_TURNSTILE.replace(
    'name="cf-turnstile-response" value=""',
    'name="cf-turnstile-response" value="0.abc123token"',
)


@pytest.fixture
def adapter() -> WorkanaAdapter:
    return WorkanaAdapter()


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        p = await b.new_page()
        yield p
        await b.close()


class TestMarcadorEmbutido:
    """O mesmo iframe: campo no formulário, desafio em qualquer outro lugar."""

    async def test_no_formulario_nao_bloqueia(self, page, adapter):
        await page.set_content(FORM_COM_TURNSTILE)
        # Não levanta: aqui o widget é campo, e quem cuida dele é
        # `_ensure_turnstile`.
        await adapter._check_challenge(page, embedded_ok=True)

    async def test_fora_do_formulario_bloqueia(self, page, adapter):
        await page.set_content(FORM_COM_TURNSTILE)
        with pytest.raises(ChallengeDetected) as exc:
            await adapter._check_challenge(page)
        assert "turnstile" in exc.value.evidence

    async def test_embedded_ok_nao_afrouxa_o_resto(self, page, adapter):
        """A exceção vale para o Turnstile, não para desafio de verdade."""
        await page.set_content(
            "<html><body><div id='challenge-running'>Um momento…</div></body></html>"
        )
        with pytest.raises(ChallengeDetected):
            await adapter._check_challenge(page, embedded_ok=True)

    async def test_embedded_ok_nao_afrouxa_status_http(self, page, adapter):
        await page.set_content(FORM_COM_TURNSTILE)

        class _Resp:
            status = 429

        with pytest.raises(ChallengeDetected) as exc:
            await adapter._check_challenge(page, _Resp(), embedded_ok=True)
        assert "429" in exc.value.evidence


class TestToken:
    """O token é a única prova. Checkbox bonito com token vazio é não-resolvido."""

    async def test_sem_token(self, page, adapter):
        await page.set_content(FORM_COM_TURNSTILE)
        assert await adapter._turnstile_token(page) == ""

    async def test_com_token(self, page, adapter):
        await page.set_content(FORM_RESOLVIDO)
        assert await adapter._turnstile_token(page) == "0.abc123token"

    async def test_sem_widget_devolve_vazio(self, page, adapter):
        await page.set_content("<html><body><p>sem widget</p></body></html>")
        assert await adapter._turnstile_token(page) == ""

    async def test_ensure_e_no_op_quando_ja_ha_token(self, page, adapter):
        """Token presente: não toca em nada, não espera, não chama ninguém."""
        await page.set_content(FORM_RESOLVIDO)
        await adapter._ensure_turnstile(page)  # não levanta e retorna na hora

    async def test_ensure_e_no_op_sem_widget(self, page, adapter):
        """O caso COMUM: a maioria das propostas não traz widget nenhum."""
        await page.set_content("<html><body><p>formulário limpo</p></body></html>")
        await adapter._ensure_turnstile(page)
