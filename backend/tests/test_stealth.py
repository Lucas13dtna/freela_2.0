"""O navegador se contradiz?

Estes testes substituem uma versão anterior que dava FALSA SEGURANÇA, e a lição
merece ficar registrada. O teste antigo afirmava "o WebGL não é genérico" e
passava — porque o playwright-stealth mentia na *string* do vendor
(`Intel Iris OpenGL Engine`) enquanto o render de fato continuava sendo
SwiftShader por software. O teste media a mentira, não a verdade.

Enquanto isso, o sinal que realmente importava não era medido por ninguém: o
header `Sec-CH-UA`, enviado em TODA requisição, dizia
``"HeadlessChrome";v="149"`` — enquanto o `user_agent=` que passávamos ao
contexto jurava ser `Chrome/131`. O disfarce anunciava, a cada requisição,
exatamente aquilo que tentava esconder.

Daí a regra desta suíte: **não teste sinais isolados, teste a COERÊNCIA entre
eles.** Um navegador que responde `pointer: coarse` num Windows desktop não está
mal disfarçado — está gritando.

São testes lentos (sobem o Chrome real da máquina). Rode com `-m slow`.
"""

from __future__ import annotations

import pytest
import pytest_asyncio

from freela.browser import async_playwright, launch_kwargs

pytestmark = pytest.mark.slow


@pytest_asyncio.fixture
async def sinais(tmp_path):
    """Sobe o navegador com a configuração REAL de produção.

    `launch_kwargs` é importado de `freela.browser`, não recriado aqui: um teste
    que monta a própria configuração testa a si mesmo, não o app. A única coisa
    trocada é o diretório de perfil — nunca tocar no perfil de produção, que
    guarda o login da Workana.

    Escopo de FUNÇÃO de propósito: com escopo de módulo, o pytest-asyncio prende
    o contexto a um event loop que não é o do teste, e a suíte trava sem erro.
    """
    kwargs = {**launch_kwargs(), "user_data_dir": str(tmp_path / "perfil")}

    async with async_playwright() as pw:
        contexto = await pw.chromium.launch_persistent_context(**kwargs)
        page = contexto.pages[0] if contexto.pages else await contexto.new_page()

        enviados: dict[str, str] = {}
        page.on(
            "request",
            lambda req: enviados.update(
                {k.lower(): v for k, v in (req.headers or {}).items()}
                if req.is_navigation_request()
                else {}
            ),
        )
        await page.goto("https://example.com/", wait_until="domcontentloaded")

        dados = await page.evaluate(
            """() => ({
                userAgent: navigator.userAgent,
                brands: navigator.userAgentData
                    ? navigator.userAgentData.brands : null,
                webdriver: navigator.webdriver,
                plugins: navigator.plugins.length,
                temChrome: typeof window.chrome === 'object',
                pointerFine: matchMedia('(pointer: fine)').matches,
                pointerCoarse: matchMedia('(pointer: coarse)').matches,
                hover: matchMedia('(hover: hover)').matches,
                // A barra de rolagem só existe se a página TRANSBORDA — por
                // isso forçamos a altura antes de medir. Medir numa página
                // curta responde "esta página rola?", não "este navegador
                // esconde as barras?", que é a pergunta que interessa.
                barra: (() => {
                    const antes = document.documentElement.style.height;
                    document.documentElement.style.height = '5000px';
                    const largura = innerWidth - document.documentElement.clientWidth;
                    document.documentElement.style.height = antes;
                    return largura;
                })(),
                languages: navigator.languages,
                platform: navigator.platform,
                renderer: (() => {
                    const gl = document.createElement('canvas').getContext('webgl');
                    const e = gl && gl.getExtension('WEBGL_debug_renderer_info');
                    return e ? gl.getParameter(e.UNMASKED_RENDERER_WEBGL) : null;
                })(),
                vestigios: Object.getOwnPropertyNames(window).filter(
                    n => /playwright|puppeteer|pwInitScripts|cdc_/i.test(n)),
            })"""
        )
        dados["secChUa"] = enviados.get("sec-ch-ua", "")
        yield dados
        await contexto.close()


class TestCoerencia:
    """A parte que o disfarce anterior errava — e que nenhum teste cobria."""

    def test_o_sec_ch_ua_nao_diz_headless(self, sinais):
        # A regressão que motivou tudo isto. Se este teste falhar, estamos de
        # novo anunciando "sou um robô" em toda requisição HTTP.
        assert "headless" not in sinais["secChUa"].lower(), (
            f"Sec-CH-UA={sinais['secChUa']!r} — o navegador está se denunciando "
            "no header de toda requisição"
        )

    def test_o_sec_ch_ua_bate_com_o_user_agent(self, sinais):
        ua = sinais["userAgent"]
        assert "Chrome/" in ua
        versao = ua.split("Chrome/")[1].split(".")[0]
        assert f'v="{versao}"' in sinais["secChUa"], (
            f"UA diz Chrome/{versao} mas o header manda {sinais['secChUa']!r} — "
            "é a contradição que o user_agent= sobrescrito criava"
        )

    def test_userAgentData_bate_com_o_user_agent(self, sinais):
        ua = sinais["userAgent"]
        versao = ua.split("Chrome/")[1].split(".")[0]
        versoes = {b["version"] for b in (sinais["brands"] or [])}
        assert versao in versoes, (
            f"navigator.userAgent diz {versao}; userAgentData diz {versoes}"
        )

    def test_se_apresenta_como_chrome_e_nao_como_chromium(self, sinais):
        # Chromium avulso anuncia só "Chromium"; o Chrome de verdade anuncia
        # "Google Chrome". É a diferença entre um navegador de usuário e um
        # navegador de automação.
        assert "Google Chrome" in sinais["secChUa"], sinais["secChUa"]


class TestSinaisDeDesktop:
    """Um "Windows desktop" precisa se comportar como um."""

    def test_ponteiro_fino_e_com_hover(self, sinais):
        # Em headless o Playwright empurra um --blink-settings que faz o Chrome
        # se declarar TOUCHSCREEN. Um desktop com ponteiro grosso é detecção de
        # uma linha de JavaScript.
        assert sinais["pointerFine"] and not sinais["pointerCoarse"]
        assert sinais["hover"]

    def test_tem_barra_de_rolagem(self, sinais):
        # --hide-scrollbars (headless) zera esta diferença. Chrome real no
        # Windows reserva ~15px.
        assert sinais["barra"] > 0, (
            "innerWidth == clientWidth significa --hide-scrollbars, que é headless"
        )

    def test_webgl_por_hardware(self, sinais):
        # Aqui está a lição: agora medimos o renderer DE VERDADE, e ele passa
        # porque a GPU é real — não porque alguém trocou a string.
        renderer = str(sinais["renderer"] or "")
        assert renderer, "sem WEBGL_debug_renderer_info"
        assert "swiftshader" not in renderer.lower()
        assert "llvmpipe" not in renderer.lower()


class TestSinaisDeAutomacao:
    def test_navigator_webdriver_esta_escondido(self, sinais):
        assert sinais["webdriver"] in (False, None)

    def test_tem_plugins(self, sinais):
        assert sinais["plugins"] > 0

    def test_chrome_object_existe(self, sinais):
        assert sinais["temChrome"]

    def test_sem_vestigios_da_automacao_no_window(self, sinais):
        assert sinais["vestigios"] == []

    def test_idioma_coerente_com_o_locale_do_contexto(self, sinais):
        assert sinais["languages"][0].startswith("pt")

    def test_plataforma_coerente_com_o_user_agent(self, sinais):
        assert "Windows" in sinais["userAgent"]
        assert sinais["platform"] == "Win32"
