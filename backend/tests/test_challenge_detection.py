"""Detecção de desafio (captcha) — o buraco que deixava um bloqueio escalar.

O modo de falha antigo, um degrau acima do "sessão expirada": a Workana devolve
um captcha, `_wait_for_content` espera 20s, registra "a listagem não renderizou"
e devolve LISTA VAZIA. A busca "termina com sucesso" com zero projetos, e a fila
segue tentando de 30 em 30 segundos contra um bloqueio ativo — que é exatamente
como um captcha vira uma conta suspensa.

Mesmo padrão dos outros testes de parser: HTML fixo com `page.set_content()`,
exercitando o código que roda em produção.
"""

from __future__ import annotations

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.base import ChallengeDetected
from freela.platforms.workana import WorkanaAdapter

PAGINA_COM_RECAPTCHA = """
<html><body>
  <h1>Verificação de segurança</h1>
  <iframe src="https://www.google.com/recaptcha/api2/anchor?k=abc"></iframe>
</body></html>
"""

PAGINA_CLOUDFLARE = """
<html><body>
  <div id="challenge-running">Um momento...</div>
</body></html>
"""

#: Sem nenhum seletor que a gente conheça — só o texto. É o caso que garante
#: que um desafio novo não passe batido só porque mudou de HTML.
PAGINA_SO_COM_TEXTO = """
<html><body>
  <main><p>Verifique que você é humano antes de continuar.</p></main>
</body></html>
"""

PAGINA_NORMAL = """
<html><body>
  <nav><a href="/dashboard">Meu painel</a></nav>
  <div class="project-item js-project">
    <h2 class="h3 project-title">
      <span title="Vídeo explicativo para SaaS">
        <a href="/job/video-explicativo-saas">Vídeo...</a>
      </span>
    </h2>
    <div class="values">R$ 500 - 1.300</div>
  </div>
</body></html>
"""


class _RespostaFalsa:
    def __init__(self, status: int) -> None:
        self.status = status


@pytest_asyncio.fixture
async def page():
    async with async_playwright() as pw:
        b = await pw.chromium.launch(headless=True)
        p = await b.new_page()
        yield p
        await b.close()


@pytest.fixture
def adapter() -> WorkanaAdapter:
    return WorkanaAdapter()


class TestPeloSeletor:
    async def test_recaptcha(self, page, adapter):
        await page.set_content(PAGINA_COM_RECAPTCHA)
        with pytest.raises(ChallengeDetected) as exc:
            await adapter._check_challenge(page)
        assert "recaptcha" in exc.value.evidence

    async def test_cloudflare(self, page, adapter):
        await page.set_content(PAGINA_CLOUDFLARE)
        with pytest.raises(ChallengeDetected):
            await adapter._check_challenge(page)


class TestPeloTexto:
    async def test_desafio_sem_seletor_conhecido_ainda_e_pego(self, page, adapter):
        """A rede de segurança: um desafio novo muda de HTML, não de recado."""
        await page.set_content(PAGINA_SO_COM_TEXTO)
        with pytest.raises(ChallengeDetected) as exc:
            await adapter._check_challenge(page)
        assert "texto" in exc.value.evidence

    async def test_o_casamento_ignora_acento_e_caixa(self, page, adapter):
        await page.set_content(
            "<html><body>VERIFIQUE QUE VOCE E HUMANO</body></html>"
        )
        with pytest.raises(ChallengeDetected):
            await adapter._check_challenge(page)


class TestPeloStatusHttp:
    async def test_429_e_bloqueio_nao_erro_de_pagina(self, page, adapter):
        # Ninguém olhava o Response que o goto devolve — um 429 passava batido.
        await page.set_content(PAGINA_NORMAL)
        with pytest.raises(ChallengeDetected) as exc:
            await adapter._check_challenge(page, _RespostaFalsa(429))
        assert "429" in exc.value.evidence

    async def test_403_tambem(self, page, adapter):
        await page.set_content(PAGINA_NORMAL)
        with pytest.raises(ChallengeDetected):
            await adapter._check_challenge(page, _RespostaFalsa(403))

    async def test_200_passa(self, page, adapter):
        await page.set_content(PAGINA_NORMAL)
        await adapter._check_challenge(page, _RespostaFalsa(200))  # não levanta


class TestPaginaNormal:
    async def test_nao_da_falso_positivo(self, page, adapter):
        """O outro lado: sensível demais pararia o app sem motivo."""
        await page.set_content(PAGINA_NORMAL)
        await adapter._check_challenge(page)  # não deve levantar

    async def test_a_pagina_de_login_nao_e_desafio(self, page, adapter):
        # Sessão expirada tem tratamento PRÓPRIO e oposto (é só logar de novo).
        # Confundir os dois faria o app parar tudo quando bastava fazer login.
        await page.set_content(
            '<html><body><a href="/login">Entrar</a></body></html>'
        )
        await adapter._check_challenge(page)


class TestOBuracoAntigo:
    async def test_listagem_que_nao_renderiza_vira_bloqueio_nao_sucesso(
        self, page, adapter, monkeypatch
    ):
        """A regressão que motivou tudo isto.

        Antes: espera estoura -> log "não renderizou" -> `return` -> parser lê
        zero cards -> a busca termina BEM com 0 leads. Agora: levanta.
        """
        await page.set_content("<html><body>página em branco</body></html>")

        # Encurta a espera de 20s do wait_for_selector — o que importa aqui é o
        # que acontece DEPOIS que ela estoura.
        async def estoura_rapido(*args, **kwargs):
            raise TimeoutError("simulando o estouro da espera")

        monkeypatch.setattr(page, "wait_for_selector", estoura_rapido)

        with pytest.raises(ChallengeDetected) as exc:
            await adapter._wait_for_content(page)
        assert "não renderizou" in str(exc.value)


class TestBuscaParalela:
    """Quando as abas falham por motivos DIFERENTES, qual erro vence?

    Importa porque o tratamento de cada um é oposto: desafio abre o disjuntor e
    para o app inteiro; sessão expirada só pede login. Deixar o `asyncio.gather`
    escolher pela ordem em que as abas falharam entregaria o tratamento certo
    por sorteio — e o caso ruim (tratar um bloqueio como "só faça login", e
    seguir batendo na mesma parede) é exatamente o que queremos impedir.
    """

    def test_desafio_vence_sessao_expirada(self, adapter):
        from freela.platforms.base import NotLoggedIn

        resultados = [
            [],
            NotLoggedIn("Workana", "https://www.workana.com/login"),
            ChallengeDetected("Workana", "seletor iframe[src*=recaptcha]"),
        ]
        with pytest.raises(ChallengeDetected):
            adapter._juntar(resultados)

    def test_sessao_expirada_vence_erro_qualquer(self, adapter):
        from freela.platforms.base import NotLoggedIn

        resultados = [
            RuntimeError("aba 1 caiu"),
            NotLoggedIn("Workana", "https://www.workana.com/login"),
        ]
        with pytest.raises(NotLoggedIn):
            adapter._juntar(resultados)

    def test_uma_aba_com_erro_isolado_nao_joga_fora_as_outras(self, adapter):
        """A página 3 fora do ar não pode anular os 40 leads das páginas 1 e 2."""
        from freela.platforms.base import LeadRaw

        bons = [LeadRaw(external_id="a", title="A", url="/job/a")]
        leads = adapter._juntar([bons, RuntimeError("página 3 fora do ar")])

        assert [x.external_id for x in leads] == ["a"]

    def test_se_TODAS_falharem_o_erro_sobe(self, adapter):
        """Zero leads porque tudo quebrou não pode virar 'não há trabalho'."""
        with pytest.raises(RuntimeError):
            adapter._juntar([RuntimeError("caiu"), RuntimeError("caiu também")])

    def test_deduplica_entre_paginas(self, adapter):
        """A listagem reordena entre requisições e repete projeto."""
        from freela.platforms.base import LeadRaw

        p1 = [LeadRaw(external_id="a", title="A", url="/job/a"),
              LeadRaw(external_id="b", title="B", url="/job/b")]
        p2 = [LeadRaw(external_id="b", title="B", url="/job/b"),
              LeadRaw(external_id="c", title="C", url="/job/c")]

        leads = adapter._juntar([p1, p2])
        assert [x.external_id for x in leads] == ["a", "b", "c"]
