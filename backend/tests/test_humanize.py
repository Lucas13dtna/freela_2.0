"""Preenchimento humanizado — sem truncar o texto.

Estes testes existem por causa de um bug real e caro: `human_type` passava um
timeout CONSTANTE de 5000ms para `press_sequentially`, cuja duração é
proporcional ao tamanho do texto. Qualquer campo acima de ~45 caracteres
estourava.

O modo de falha tinha dois rostos. No campo de prazo, a exceção subia e
derrubava o envio inteiro — chato, mas visível. Nas perguntas do formulário,
onde o `except` era tolerante, ela **truncava a resposta no meio** e seguia em
frente: a proposta ia para o cliente pela metade e nada no app dizia nada.

Por isso os casos abaixo usam os TEXTOS REAIS do `workana.yaml` em vez de
strings inventadas — o bug morava justamente no tamanho deles.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms import selectors
from freela.services import humanize

pytestmark = pytest.mark.slow

FORMULARIO = """
<html><body>
  <input id="curto" type="text" />
  <input id="prazo" type="text" />
  <input id="pergunta" type="text" />
  <textarea id="mensagem"></textarea>
</body></html>
"""


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        p = await b.new_page()
        await p.set_content(FORMULARIO)
        yield p
        await b.close()


@pytest.fixture
def sel():
    return selectors.load("workana")


class TestTimeoutProporcional:
    def test_o_timeout_cresce_com_o_texto(self):
        curto = humanize._typing_timeout("ok", 100)
        longo = humanize._typing_timeout("x" * 200, 100)
        assert longo > curto * 5, "o timeout não acompanha o tamanho do texto"

    def test_o_timeout_cobre_a_digitacao_no_pior_caso(self):
        """A conta que faltava: duração = nº de teclas × cadência."""
        pior = max(humanize.TYPING_DELAY_MS)
        for n in (10, 45, humanize.TYPING_MAX_CHARS):
            texto = "x" * n
            duracao = n * pior
            assert humanize._typing_timeout(texto, pior) > duracao, (
                f"{n} caracteres a {pior}ms levam {duracao}ms e o timeout é menor"
            )


class TestTextosReaisDoFormulario:
    """Os textos que de fato quebraram, vindos do YAML de produção."""

    async def test_o_prazo_e_preenchido_inteiro(self, page, sel):
        # 37 caracteres: era este que derrubava o envio da proposta.
        texto = sel.get("proposal", "deadline_text")
        await humanize.human_type(page.locator("#prazo"), texto)
        assert await page.locator("#prazo").input_value() == texto

    @pytest.mark.parametrize(
        "chave",
        [
            "availability_to_start",
            "delivery_time_needed",
            "experience_on_this_type_of_projects",  # 172 chars: truncava SEMPRE
            "similar_project_example",
            "data_needed_to_start",
            "chosen_one_reason",  # 126 chars: truncava SEMPRE
        ],
    )
    async def test_cada_resposta_de_pergunta_vai_inteira(self, page, sel, chave):
        texto = sel.get("proposal", "questions")[chave]["answer"]
        await humanize.human_type(page.locator("#pergunta"), texto)

        atual = await page.locator("#pergunta").input_value()
        assert atual == texto, (
            f"resposta truncada: {len(atual)} de {len(texto)} caracteres"
        )


#: Conta só as teclas de CARACTERE. Teclas de controle ficam de fora porque o
#: `fill("")` que limpa o campo dispara um `Delete` de verdade — e isso é
#: correto, é o Ctrl+A/Delete que uma pessoa daria antes de colar. O que
#: distingue digitar de colar é o caractere, não a tecla.
_CONTA_CARACTERES = """(sel) => {
    window.__chars = 0;
    document.querySelector(sel).addEventListener('keydown', (e) => {
        if (e.key.length === 1) window.__chars++;
    });
}"""


class TestCurtoDigitaLongoCola:
    async def test_texto_curto_e_digitado_tecla_a_tecla(self, page):
        await page.evaluate(_CONTA_CARACTERES, "#curto")
        await humanize.human_type(page.locator("#curto"), "1500")

        assert await page.evaluate("window.__chars") == 4, "não digitou de verdade"
        assert await page.locator("#curto").input_value() == "1500"

    async def test_texto_longo_e_colado(self, page):
        """Ninguém digita uma resposta pronta de 200 caracteres tecla a tecla —
        levaria mais de 20 segundos e não pareceria mais humano, só mais lento."""
        await page.evaluate(_CONTA_CARACTERES, "#pergunta")
        texto = "a" * 200
        await humanize.human_type(page.locator("#pergunta"), texto)

        assert await page.evaluate("window.__chars") == 0, "digitou em vez de colar"
        assert await page.locator("#pergunta").input_value() == texto

    async def test_a_mensagem_da_proposta_e_colada_inteira(self, page):
        texto = "Olá! " + ("Sobre o seu projeto de vídeo explicativo. " * 40)
        await humanize.paste_text(page.locator("#mensagem"), texto)
        assert await page.locator("#mensagem").input_value() == texto


class TestConfirmacao:
    async def test_campo_incompleto_e_corrigido(self, page):
        """A rede de segurança: se ainda assim faltar texto, o app conserta.

        Mesma disciplina de portfólios e anexos — agir e VERIFICAR, não agir e
        torcer.
        """
        campo = page.locator("#curto")
        await campo.fill("pela metade")
        await humanize._confirmar(campo, "texto completo aqui")
        assert await campo.input_value() == "texto completo aqui"
