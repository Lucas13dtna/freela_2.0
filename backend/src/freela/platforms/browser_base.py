"""Base dos adapters que raspam com navegador.

O que mora aqui é o que NÃO é da Workana: detecção de desafio, navegação segura,
casamento de seletores e checagem de login. São idênticos entre plataformas —
só o YAML muda.

A razão de extrair não é elegância, é risco. `_check_challenge` é a peça cujo
falso-negativo custa a conta: sem ela, um captcha vira "a listagem não
renderizou", a busca termina com zero leads como se fosse sucesso, e a fila
segue tentando contra um bloqueio ativo — que é como um captcha vira suspensão.
Copiar essas ~130 linhas para o adapter da Upwork criaria duas cópias de uma
lógica que precisa evoluir junta, e a segunda cópia é sempre a que fica para
trás.

`name` e `display_name` são separados de propósito. `name` é a CHAVE — vai para
o banco, para o disjuntor por plataforma e para `selectors.load()`. `display_name`
é o RÓTULO que o Lucas lê. Hoje `"workana"`/`"Workana"` diferem só na caixa, e
`.lower()` resolveria por acidente; bastaria um "99Freelas" para o acidente
acabar.
"""

from __future__ import annotations

import logging
import random

from patchright.async_api import Locator, Page, Response

from freela.api.events import bus
from freela.browser import browser
from freela.platforms import parsing, selectors
from freela.platforms.base import ChallengeDetected, NotLoggedIn
from freela.services import humanize

log = logging.getLogger("freela.platforms")

#: Quanto esperar um interstitial da Cloudflare passar SOZINHO. Generoso: a
#: alternativa a esperar é a busca nunca funcionar, e o custo é uma sessão de
#: navegador parada — não uma conta em risco.
INTERSTITIAL_TIMEOUT_MS = 25_000

#: Quanto esperar VOCÊ resolver, quando ele não passa sozinho.
#:
#: Mesmo número do captcha da Workana, e pelo mesmo motivo: a alternativa a
#: esperar é parar o app inteiro, o que custa muito mais do que a sessão ficar
#: presa alguns minutos. Ver `WorkanaAdapter._ensure_turnstile`.
INTERSTITIAL_MANUAL_SECONDS = 180


async def first_match(scope: Page | Locator, chain: list[str]) -> Locator | None:
    """Tenta cada seletor da cadeia e devolve o PRIMEIRO ELEMENTO que casar.

    O `.first` no fim não é detalhe: sem ele a função devolvia o locator
    inteiro, com N elementos, e quem chamasse `inner_text()` levava um "strict
    mode violation" do Playwright em vez do texto. O nome da função já prometia
    "o primeiro"; agora ela cumpre.

    Encontrado ao rodar o parser da Upwork contra o HTML real (07/09/2026):
    `a[href*='/jobs/']` casava o título E os oito links de skill do card, e todo
    card falhava. Na Workana o problema estava latente — os seletores de lá são
    específicos o bastante para casar um elemento só, por sorte e não por
    garantia.
    """
    for css in chain:
        locator = scope.locator(css)
        if await locator.count() > 0:
            return locator.first
    return None


async def text_of(scope: Page | Locator, chain: list[str]) -> str:
    locator = await first_match(scope, chain)
    if locator is None:
        return ""
    return parsing.clean(await locator.inner_text())


class BrowserPlatform:
    """Comportamento comum a todo adapter que dirige o navegador."""

    #: A CHAVE: "workana". Banco, disjuntor, `selectors.load()`.
    name: str = ""
    #: O RÓTULO: "Workana". O que aparece nas mensagens para o Lucas.
    display_name: str = ""

    def __init__(self) -> None:
        self.sel = selectors.load(self.name)

    # ------------------------------------------------------------------
    # Detecção de bloqueio
    # ------------------------------------------------------------------

    def _challenge(self, evidence: str, url: str = "") -> ChallengeDetected:
        """Monta a exceção já com rótulo E chave — ver a nota do cabeçalho."""
        return ChallengeDetected(self.display_name, evidence, url, key=self.name)

    def _not_logged_in(self) -> NotLoggedIn:
        return NotLoggedIn(
            self.display_name, self.sel.get("meta", "login_url"), key=self.name
        )

    async def _check_challenge(
        self,
        page: Page,
        response: Response | None = None,
        embedded_ok: bool = False,
    ) -> None:
        """Levanta `ChallengeDetected` se a página for um desafio.

        Três camadas, da mais barata para a mais cara:

        1. **Status HTTP.** 403/429/503 são bloqueio, não erro de página. Ninguém
           olhava o `Response` que o `goto` devolve — 429 passava batido.
        2. **Seletores conhecidos** (recaptcha, hcaptcha, turnstile, Cloudflare).
        3. **Texto do body**, sem acento, para o desafio que vier com uma cara
           que a gente ainda não conhece.

        Deliberadamente sensível: um falso positivo custa uma pausa; um falso
        negativo custa a conta.

        `embedded_ok=True` desconsidera os `meta.embedded_markers` — na Workana,
        só o Turnstile. Vale EXCLUSIVAMENTE no formulário de proposta, onde
        desde 12/08/2026 o widget não é bloqueio: é campo obrigatório, que
        `_ensure_turnstile` marca e o envio segue. Sem esta exceção, o marcador
        de Turnstile abre o disjuntor a cada proposta que vier com widget — um
        bloqueio geral por causa de um checkbox. Fora do formulário, um
        Turnstile continua sendo desafio de verdade.
        """
        if response is not None:
            ruins = self.sel.get("meta", "challenge_statuses", default=[])
            if response.status in ruins:
                raise self._challenge(f"HTTP {response.status}", page.url)

        marcadores = list(self.sel.get("meta", "challenge_markers", default=[]))
        if embedded_ok:
            embutidos = set(self.sel.get("meta", "embedded_markers", default=[]))
            marcadores = [m for m in marcadores if m not in embutidos]

        for css in marcadores:
            try:
                if await page.locator(css).count() > 0:
                    raise self._challenge(f"seletor {css}", page.url)
            except ChallengeDetected:
                raise
            except Exception:
                continue  # seletor inválido não pode derrubar a navegação

        textos = self.sel.get("meta", "challenge_texts", default=[])
        if not textos:
            return
        corpo = await self._texto_do_corpo(page)
        if not corpo:
            return
        for frase in textos:
            if parsing.fold(frase) in corpo:
                raise self._challenge(f"texto {frase!r}", page.url)

    # ------------------------------------------------------------------
    # Navegação e leitura
    # ------------------------------------------------------------------

    async def _goto(
        self, page: Page, url: str, embedded_ok: bool = False, alvo: str = ""
    ) -> None:
        """A única forma de navegar. Navega, ESPERA o interstitial, checa, respira.

        `alvo` é o seletor que prova que a página REAL chegou. Quem navega sabe
        o que espera encontrar; sem isso, a espera pelo interstitial só consegue
        afirmar que o obstáculo sumiu — e a Cloudflare tira o widget antes de
        navegar, então isso chega cedo demais.
        """
        response = await page.goto(url, wait_until="domcontentloaded")
        await self._aguardar_interstitial(page, alvo)
        await self._check_challenge(page, response, embedded_ok=embedded_ok)
        await humanize.dwell(page)

    async def _aguardar_interstitial(self, page: Page, alvo: str = "") -> None:
        """Passa pelo "Verificando..." da Cloudflare — sozinho ou com você.

        Duas lições, nesta ordem:

        **08/09/2026, manhã.** O `_check_challenge` rodava no instante seguinte
        ao `goto`, via a tela de verificação e abria o disjuntor. Mas o
        interstitial da Cloudflare se resolve em segundos sem pedir nada: a
        busca falhava com "BLOQUEIO" e a evidência mostrava a página de
        resultados já carregada, porque o screenshot vinha depois. Daí a espera.

        **08/09/2026, tarde.** A espera olhava o WIDGET sumir. Mas a Cloudflare
        remove o widget e SÓ ENTÃO navega — e quando a verificação não conclui,
        sobra uma casca com o Ray ID e mais nada. A espera dava "passou", o
        `_wait_for_content` estourava 20s depois, e o erro apontava para o lugar
        errado: "a listagem não renderizou", quando a verdade era "a Cloudflare
        não deixou entrar".

        Agora a espera é pelo DESTINO, não pela ausência do obstáculo: ela
        termina quando o conteúdo real aparece. E, se não aparecer, a janela vai
        para você — do mesmo jeito que o captcha da Workana, e pelo mesmo
        motivo: um desafio que uma pessoa resolve num clique não deveria parar o
        app inteiro.
        """
        marcadores = self.sel.get("meta", "interstitial_markers", default=[])
        if not marcadores:
            return
        seletor = ", ".join(marcadores)

        try:
            if await page.locator(seletor).count() == 0:
                return
        except Exception:
            return

        log.info("%s: interstitial da Cloudflare, aguardando", self.name)
        if await self._chegou(page, seletor, alvo, INTERSTITIAL_TIMEOUT_MS):
            log.info("%s: interstitial passou sozinho", self.name)
            return

        # Não passou. A pessoa resolve — costuma ser um clique — e a busca segue
        # viva, em vez de virar um bloqueio geral do app.
        browser.show_window()
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await bus.log(
            f"A {self.display_name} pediu verificação da Cloudflare e ela não "
            "passou sozinha. A janela do navegador está aberta: resolva e eu "
            f"sigo (aguardo {INTERSTITIAL_MANUAL_SECONDS // 60} min).",
            level="warn",
        )
        try:
            if await self._chegou(
                page, seletor, alvo, INTERSTITIAL_MANUAL_SECONDS * 1000
            ):
                await bus.log("Verificação resolvida. Seguindo com a busca.")
                return
        finally:
            browser.rehide_window()

        # Ninguém destravou. AGORA é bloqueio: insistir contra um desafio que
        # nem uma pessoa passou é como um captcha vira conta suspensa.
        raise self._challenge(
            "a verificação da Cloudflare não passou nem com ajuda", page.url
        )

    async def _chegou(
        self, page: Page, obstaculo: str, alvo: str, timeout_ms: int
    ) -> bool:
        """O conteúdo real apareceu dentro do prazo?

        Espera o ALVO, e não a ausência do obstáculo: a Cloudflare tira o widget
        antes de navegar, então "o widget sumiu" chega cedo demais e mente.

        Sem alvo declarado, cai no que dá para afirmar sem ele — o obstáculo ter
        sumido —, que é fraco mas melhor que nada.
        """
        if not alvo:
            try:
                await page.locator(obstaculo).first.wait_for(
                    state="detached", timeout=timeout_ms
                )
                return True
            except Exception:
                return False
        try:
            await page.wait_for_selector(alvo, timeout=timeout_ms, state="attached")
            return True
        except Exception:
            return False

    async def _texto_do_corpo(self, page: Page) -> str:
        """O texto visível da página, dobrado (minúsculo, sem acento)."""
        try:
            return parsing.fold(await page.locator("body").inner_text(timeout=3000))
        except Exception:
            return ""

    async def _assert_logged_in(self, page: Page) -> None:
        """Checagem isolada de login, para conteúdo já renderizado (testes)."""
        marker = self.sel.get("meta", "logged_out_marker")
        if await page.locator(marker).count() > 0:
            raise self._not_logged_in()

    # ------------------------------------------------------------------
    # Ritmo
    # ------------------------------------------------------------------

    def _escalonamento(self) -> float:
        """Atraso entre abrir uma aba e a próxima, SORTEADO.

        Três abas nascendo no mesmo milissegundo é a assinatura que nenhum
        disfarce de navegador desfaz.
        """
        from sqlmodel import Session

        from freela.db.session import get_engine, get_setting

        with Session(get_engine()) as session:
            lo = float(get_setting(session, "search_stagger_min_seconds") or 0)
            hi = float(get_setting(session, "search_stagger_max_seconds") or 0)
        return random.uniform(lo, max(lo, hi))
