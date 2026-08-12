"""Adapter da Workana.

O parsing da listagem (`parse_listing`) é uma função PURA sobre um `Page` — os
testes carregam HTML fixo com `page.set_content()` e exercitam exatamente o
mesmo código que roda em produção, com o mesmo motor de seletores.

Duas mudanças estruturais em relação à primeira versão:

**Toda navegação passa por `_goto`**, que checa status HTTP e marcadores de
desafio. Antes, um captcha era indistinguível de uma página lenta: a espera
estourava, o parser não achava card nenhum, e a busca terminava com zero leads
como se fosse sucesso — enquanto a fila seguia tentando.

**O paralelismo tem dono.** As páginas da listagem seguem sendo carregadas em
paralelo, uma aba por página — isso nunca foi o problema. O que mudou é que elas
vivem dentro de UMA sessão de navegador: enquanto a busca roda, nada mais toca a
sessão. Antes, um envio de proposta podia acontecer no meio de uma varredura.
"""

from __future__ import annotations

import asyncio
import logging
import random

from patchright.async_api import Locator, Page, Response

from freela.api.events import bus
from freela.browser import browser
from freela.platforms import parsing, selectors
from freela.platforms.base import (
    AccountInfo,
    ChallengeDetected,
    LeadDetail,
    LeadRaw,
    NotLoggedIn,
    ProposalDraft,
    ProposalResult,
    SearchFilters,
)
from freela.services import humanize

log = logging.getLogger("freela.workana")

#: Quanto esperar o token depois de a automação marcar o checkbox. O Turnstile
#: costuma responder em 1-3s; a folga é para o desafio interativo, que às vezes
#: pede uma segunda etapa.
TURNSTILE_AUTO_SECONDS = 20

#: Quanto esperar o Lucas marcar à mão, depois de a automação não conseguir.
#: Generoso de propósito: a alternativa a esperar é parar o app inteiro, que
#: custa muito mais do que a sessão ficar presa alguns minutos.
TURNSTILE_MANUAL_SECONDS = 180


async def _first_match(scope: Page | Locator, chain: list[str]) -> Locator | None:
    """Tenta cada seletor da cadeia e devolve o primeiro que casar."""
    for css in chain:
        locator = scope.locator(css).first
        if await locator.count() > 0:
            return locator
    return None


async def _text(scope: Page | Locator, chain: list[str]) -> str:
    locator = await _first_match(scope, chain)
    if locator is None:
        return ""
    return parsing.clean(await locator.inner_text())


class WorkanaAdapter:
    name = "workana"

    def __init__(self) -> None:
        self.sel = selectors.load("workana")

    # ------------------------------------------------------------------
    # Detecção de bloqueio — a checagem que faltava
    # ------------------------------------------------------------------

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

        `embedded_ok=True` desconsidera os `meta.embedded_markers` — hoje só o
        Turnstile. Vale EXCLUSIVAMENTE no formulário de proposta, onde desde
        12/08/2026 o widget não é bloqueio: é campo obrigatório, que
        `_ensure_turnstile` marca e o envio segue. Sem esta exceção, o marcador
        de Turnstile abre o disjuntor e para o app inteiro a cada proposta que
        vier com widget — um bloqueio geral por causa de um checkbox. Fora do
        formulário, um Turnstile continua sendo desafio de verdade.
        """
        if response is not None:
            ruins = self.sel.get("meta", "challenge_statuses", default=[])
            if response.status in ruins:
                raise ChallengeDetected(
                    "Workana", f"HTTP {response.status}", page.url
                )

        marcadores = list(self.sel.get("meta", "challenge_markers", default=[]))
        if embedded_ok:
            embutidos = set(self.sel.get("meta", "embedded_markers", default=[]))
            marcadores = [m for m in marcadores if m not in embutidos]

        for css in marcadores:
            try:
                if await page.locator(css).count() > 0:
                    raise ChallengeDetected("Workana", f"seletor {css}", page.url)
            except ChallengeDetected:
                raise
            except Exception:
                continue  # seletor inválido não pode derrubar a navegação

        textos = self.sel.get("meta", "challenge_texts", default=[])
        if not textos:
            return
        try:
            corpo = parsing.fold(await page.locator("body").inner_text(timeout=3000))
        except Exception:
            return
        for frase in textos:
            if parsing.fold(frase) in corpo:
                raise ChallengeDetected("Workana", f"texto {frase!r}", page.url)

    async def _goto(self, page: Page, url: str, embedded_ok: bool = False) -> None:
        """A única forma de navegar. Navega, checa bloqueio, respira."""
        response = await page.goto(url, wait_until="domcontentloaded")
        await self._check_challenge(page, response, embedded_ok=embedded_ok)
        await humanize.dwell(page)

    # ------------------------------------------------------------------
    # Busca
    # ------------------------------------------------------------------

    def search_url(self, filters: SearchFilters, page_number: int | None = None) -> str:
        urls = self.sel.get("search_urls")
        base = urls.get(filters.category, urls["default"])
        n = page_number or filters.page
        if n > 1:
            joiner = "&" if "?" in base else "?"
            return f"{base}{joiner}page={n}"
        return base

    async def search(self, filters: SearchFilters) -> list[LeadRaw]:
        """Busca N páginas EM PARALELO, uma aba por página.

        Abrir três abas para ler três páginas de uma listagem é o que qualquer
        pessoa faz com Ctrl+clique — não é o sinal que nos custou caro. O que
        nos custou caro foi anunciar `Sec-CH-UA: "HeadlessChrome"`, e isso está
        resolvido no navegador, não aqui.

        Duas diferenças em relação ao paralelismo original, ambas baratas:

        - As abas são abertas com um **escalonamento** de fração de segundo, em
          vez de as três dispararem no mesmo milissegundo. Um humano com dedos
          rápidos ainda leva uns décimos entre um Ctrl+clique e o próximo.
        - Tudo acontece dentro de UMA sessão de navegador, então a busca não
          disputa a sessão com um envio de proposta. O lock é por operação, não
          por aba.
        """
        numeros = [filters.page + i for i in range(max(1, filters.pages))]
        escalonamento = self._escalonamento()

        async with browser.session_pages(len(numeros), "busca na Workana") as pages:
            resultados = await asyncio.gather(
                *(
                    self._search_page(page, filters, numero, atraso=i * escalonamento)
                    for i, (page, numero) in enumerate(zip(pages, numeros, strict=True))
                ),
                # Sem isto, a primeira exceção escapa enquanto as OUTRAS abas
                # continuam navegando — e o `finally` da sessão fecharia páginas
                # com trabalho em curso. Colhemos tudo e decidimos depois.
                return_exceptions=True,
            )

        leads = self._juntar(resultados)
        log.info("workana: %d leads em %d páginas", len(leads), len(numeros))
        return leads

    def _juntar(self, resultados: list) -> list[LeadRaw]:
        """Junta as páginas, deduplica, e escolhe QUAL erro propagar.

        A prioridade importa: um desafio abre o disjuntor e para o app inteiro,
        então ele vence uma sessão expirada, que por sua vez vence um erro
        qualquer de uma aba. Deixar o `gather` escolher pela ordem em que as
        abas falharam entregaria o tratamento errado por sorteio.
        """
        erros = [r for r in resultados if isinstance(r, BaseException)]
        for tipo in (ChallengeDetected, NotLoggedIn):
            for erro in erros:
                if isinstance(erro, tipo):
                    raise erro
        if erros and len(erros) == len(resultados):
            # Todas falharam por outro motivo: não há o que devolver.
            raise erros[0]
        for erro in erros:
            # Uma aba isolada falhou (página 3 fora do ar, por exemplo). As
            # outras trouxeram leads de verdade; não jogamos fora por causa dela.
            log.warning("uma página da busca falhou: %s", erro)

        vistos: set[str] = set()
        leads: list[LeadRaw] = []
        for pagina in resultados:
            if isinstance(pagina, BaseException):
                continue
            for lead in pagina:
                # Deduplica: um projeto pode aparecer em duas páginas se a
                # listagem reordenar entre uma requisição e outra.
                if lead.external_id not in vistos:
                    vistos.add(lead.external_id)
                    leads.append(lead)
        return leads

    def _escalonamento(self) -> float:
        from sqlmodel import Session

        from freela.db.session import get_engine, get_setting

        with Session(get_engine()) as session:
            lo = float(get_setting(session, "search_stagger_min_seconds") or 0)
            hi = float(get_setting(session, "search_stagger_max_seconds") or 0)
        return random.uniform(lo, max(lo, hi))

    async def _search_page(
        self, page: Page, filters: SearchFilters, page_number: int, atraso: float = 0
    ) -> list[LeadRaw]:
        if atraso:
            await asyncio.sleep(atraso)
        await self._goto(page, self.search_url(filters, page_number))
        await self._wait_for_content(page)
        # Rolar aqui é SÓ disfarce — não muda o que o parser enxerga. Medido em
        # 04/08/2026: terminada a renderização do Vue, os 22 cards da página já
        # estão todos no DOM, e `parse_listing` extrai os 22 sem rolagem nenhuma.
        # Quem limita a varredura é `search_pages`, não isto.
        await humanize.human_scroll(page)
        return await self.parse_listing(page)

    async def _wait_for_content(self, page: Page) -> None:
        """Espera a página REALMENTE renderizar, e decide o que aconteceu.

        Três armadilhas resolvidas de uma vez:

        1. **A listagem da Workana é renderizada por JavaScript** (é um app Vue).
           O `domcontentloaded` dispara ANTES dos projetos existirem no DOM — um
           parser que rode nesse instante lê zero cards e conclui, alegremente,
           que não há trabalho.

        2. **Deslogado, a Workana devolve a página de login com HTTP 200.** A
           checagem de login precisa acontecer DEPOIS da renderização, senão dá
           falso-positivo (nem o card nem o link de login existem ainda).

        3. **Um desafio também renderiza "nada".** Era o buraco: o `except`
           registrava "a listagem não renderizou em 20s" e devolvia lista vazia,
           então um captcha virava "busca bem-sucedida, 0 projetos". Agora o
           estouro da espera é tratado como suspeito e passa pelo detector.
        """
        card = self.sel.chain("listing", "card")[0]
        login = self.sel.get("meta", "logged_out_marker")

        try:
            await page.wait_for_selector(
                f"{card}, {login}", timeout=20000, state="attached"
            )
        except Exception:
            # Nem card nem login em 20s. Antes isto era "página vazia"; é aqui
            # que o captcha cai. Deixa o detector dar o veredito — e, se ele não
            # reconhecer nada, aí sim erra para o lado seguro: bloqueio, não
            # sucesso silencioso com zero leads.
            await self._check_challenge(page)
            raise ChallengeDetected(
                "Workana",
                "a listagem não renderizou em 20s (nem projetos, nem login)",
                page.url,
            )

        if await page.locator(login).count() > 0:
            raise NotLoggedIn("Workana", self.sel.get("meta", "login_url"))

    async def _assert_logged_in(self, page: Page) -> None:
        """Checagem isolada de login, para conteúdo já renderizado (testes)."""
        marker = self.sel.get("meta", "logged_out_marker")
        if await page.locator(marker).count() > 0:
            raise NotLoggedIn("Workana", self.sel.get("meta", "login_url"))

    async def parse_listing(self, page: Page) -> list[LeadRaw]:
        """Extrai os leads da página de listagem. Testável com HTML fixo."""
        base_url = self.sel.get("meta", "base_url")
        cards = page.locator(self.sel.chain("listing", "card")[0])
        count = await cards.count()

        leads: list[LeadRaw] = []
        for i in range(count):
            card = cards.nth(i)
            try:
                lead = await self._parse_card(card, base_url)
            except Exception as exc:  # um card quebrado não derruba a busca inteira
                log.warning("card %d ilegível: %s", i, exc)
                continue
            if lead is not None:
                leads.append(lead)

        log.info("workana: %d cards, %d leads válidos", count, len(leads))
        return leads

    async def _parse_card(self, card: Locator, base_url: str) -> LeadRaw | None:
        # A Workana TRUNCA o título visível ("...para E-commerc..."). O título
        # completo está no atributo `title`. Ler o texto daria um título cortado.
        title = ""
        title_locator = await _first_match(card, self.sel.chain("listing", "title_full"))
        if title_locator is not None:
            title = parsing.clean(
                await title_locator.get_attribute(self.sel.get("listing", "title_attribute"))
            )
        if not title:
            title = await _text(card, self.sel.chain("listing", "title_fallback"))
        if not title:
            return None

        link_locator = await _first_match(card, self.sel.chain("listing", "link"))
        href = await link_locator.get_attribute("href") if link_locator else None
        if not href:
            return None
        url = href if href.startswith("http") else f"{base_url}{href}"

        raw_description = await _text(card, self.sel.chain("listing", "description"))
        # O v1 usava str.strip() aqui, o que corroía o texto. Ver parsing.strip_suffix.
        description = parsing.strip_suffix(raw_description, "... Ver mais detalhes")

        budget_raw = await _text(card, self.sel.chain("listing", "budget"))
        budget_min, budget_max = parsing.parse_money(budget_raw)
        budget_hourly = parsing.is_hourly(budget_raw)

        bids_raw = await _text(card, self.sel.chain("listing", "bids"))
        date_raw = await _text(card, self.sel.chain("listing", "date"))

        skills: list[str] = []
        skills_locator = card.locator(self.sel.chain("listing", "skills")[0])
        for i in range(await skills_locator.count()):
            skill = parsing.clean(await skills_locator.nth(i).inner_text())
            if skill:
                skills.append(skill)

        # Reputação do cliente, do popover escondido no card.
        dossier: dict = {}
        dossier_locator = await _first_match(card, self.sel.chain("listing", "client_dossier"))
        if dossier_locator is not None:
            raw = await dossier_locator.get_attribute(
                self.sel.get("listing", "client_dossier_attribute")
            )
            dossier = parsing.parse_client_dossier(raw or "")

        applied = False
        applied_locator = await _first_match(card, self.sel.chain("listing", "applied_marker"))
        if applied_locator is not None:
            marker_text = parsing.clean(await applied_locator.inner_text())
            applied = marker_text == self.sel.get("listing", "applied_text")

        return LeadRaw(
            external_id=parsing.external_id_from_url(url),
            title=title,
            url=url,
            author=await _text(card, self.sel.chain("listing", "author")),
            description=description,
            budget_raw=budget_raw,
            budget_min=budget_min,
            budget_max=budget_max,
            budget_hourly=budget_hourly,
            bids_count=parsing.parse_bids(bids_raw),
            posted_at=parsing.parse_relative_date(date_raw),
            skills=skills,
            client_rating=dossier.get("rating"),
            client_projects_posted=dossier.get("projects_posted"),
            client_projects_paid=dossier.get("projects_paid"),
            client_paid_percent=dossier.get("paid_percent"),
            client_country=dossier.get("country"),
            already_applied=applied,
        )

    async def fetch_detail(self, lead_url: str) -> LeadDetail:
        async with browser.session(f"briefing de {lead_url}") as page:
            return await self._read_detail(page, lead_url)

    async def _read_detail(self, page: Page, lead_url: str) -> LeadDetail:
        await self._goto(page, lead_url)
        # A página do projeto também devolve o login com HTTP 200 quando a
        # sessão cai. Antes, este caminho devolvia descrição vazia em silêncio —
        # e o `except NotLoggedIn` das rotas /description e /analyze nunca
        # disparava, porque nunca havia exceção.
        await self._assert_logged_in(page)
        await humanize.human_scroll(page, passos=2)
        description = await _text(page, self.sel.chain("detail", "description"))
        return LeadDetail(description=description)

    async def fetch_details(self, urls: list[str]) -> list[LeadDetail]:
        """Vários briefings em paralelo, uma aba por projeto."""
        if not urls:
            return []
        escalonamento = self._escalonamento()

        async def um(page: Page, url: str, atraso: float) -> LeadDetail:
            if atraso:
                await asyncio.sleep(atraso)
            return await self._read_detail(page, url)

        async with browser.session_pages(len(urls), f"{len(urls)} briefings") as pages:
            resultados = await asyncio.gather(
                *(
                    um(page, url, i * escalonamento)
                    for i, (page, url) in enumerate(zip(pages, urls, strict=True))
                ),
                return_exceptions=True,
            )

        for tipo in (ChallengeDetected, NotLoggedIn):
            for r in resultados:
                if isinstance(r, tipo):
                    raise r
        # Um briefing ilegível não pode derrubar os outros: devolve vazio, e
        # `leads.ensure_full_description` não marca o lead como capturado.
        return [
            r if not isinstance(r, BaseException) else LeadDetail(description="")
            for r in resultados
        ]

    # ------------------------------------------------------------------
    # Proposta
    # ------------------------------------------------------------------

    def _form_url(self, lead_url: str) -> str:
        rules = self.sel.get("proposal", "url_from_job")
        return lead_url.replace(rules["find"], rules["replace"])

    async def send_proposal(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche e envia, do começo ao fim, numa sessão só.

        Antes eram dois passos com uma página de vida longa entre eles, aberta
        direto no contexto (furando o pool). Aquilo existia para o antigo "modo
        assistido", em que o Lucas revisava o formulário preenchido antes de
        aprovar — fluxo que a Fila aposentou. Uma aba parada segurando a sessão
        enquanto o resto do app segue navegando é exatamente o tipo de estado
        concorrente que queremos deixar de produzir.
        """
        async with browser.session(f"proposta para {draft.lead_url}") as page:
            await self._fill_proposal(page, draft)
            return await self._submit(page)

    async def _fill_proposal(self, page: Page, draft: ProposalDraft) -> None:
        form_url = self._form_url(draft.lead_url)
        # `embedded_ok`: aqui dentro o Turnstile é campo do formulário, não
        # bloqueio — quem cuida dele é `_ensure_turnstile`, no envio.
        await self._goto(page, form_url, embedded_ok=True)

        # O formulário da Workana é renderizado por JavaScript. O v1 dava um
        # `time.sleep(1)` cego aqui; nós esperamos o campo de valor EXISTIR — se
        # começarmos a preencher antes disso, os campos ainda não estão no DOM e
        # tudo é silenciosamente pulado (foi o que quebrou o envio).
        form_ready = self.sel.chain("proposal", "form_ready")[0]
        try:
            await page.locator(form_ready).wait_for(state="visible", timeout=20000)
        except Exception:
            # Mesma lógica da listagem: o formulário não aparecer pode ser um
            # desafio, não uma página lenta.
            await self._check_challenge(page, embedded_ok=True)
            log.warning("o formulário de proposta não renderizou: %s", form_url)
            raise

        # Uma pessoa lê o projeto antes de responder.
        await humanize.human_scroll(page, passos=3)

        # Fecha janelas de chat que se sobrepõem ao formulário.
        for css in self.sel.chain("proposal", "close_chat"):
            chats = page.locator(css)
            for i in range(await chats.count()):
                try:
                    await chats.nth(i).click(timeout=2000)
                except Exception:
                    pass

        # Perguntas padrão do formulário (agora vindas do YAML, não do código).
        #
        # A falha aqui é tolerada (a Workana envia a proposta sem elas), mas NÃO
        # é silenciosa: este `except` já escondeu um bug em que as respostas
        # longas eram truncadas no meio por um timeout mal calculado, e a
        # proposta saía pela metade sem ninguém perceber. Falha tolerada tem que
        # ser falha VISÍVEL.
        for key, question in self.sel.get("proposal", "questions").items():
            field = page.locator(question["selector"])
            if await field.count() > 0:
                try:
                    await humanize.human_type(field.first, question["answer"])
                except Exception as exc:
                    log.warning("pergunta %s não preenchida: %s", key, exc)
                    await bus.log(
                        f"A pergunta '{key}' do formulário não foi preenchida: {exc}",
                        level="warn",
                    )

        # Habilidades.
        for css in self.sel.chain("proposal", "skills"):
            skills = page.locator(css)
            for i in range(await skills.count()):
                try:
                    await humanize.human_click(skills.nth(i), timeout=1500)
                except Exception:
                    pass

        if draft.portfolio_refs:
            await self._deliver_portfolios(page, draft.portfolio_refs)

        # Valor: campo curto, digitado com cadência.
        amount = await _first_match(page, self.sel.chain("proposal", "amount"))
        if amount is not None:
            await humanize.human_type(amount, str(int(draft.bid_amount)))

        # Mensagem: texto longo, COLADO. Ninguém digita 1500 caracteres à mão —
        # mas o `fill()` de antes injetava o valor sem disparar evento nenhum de
        # entrada, o que num formulário Vue é ainda mais estranho.
        message = await _first_match(page, self.sel.chain("proposal", "message"))
        if message is not None:
            await humanize.paste_text(message, draft.message)

        # Anexos POR NOME — não por índice. Elimina o hack ++Attachs/--Attachs.
        if draft.attachment_names:
            await self._attach_by_name(page, draft.attachment_names)

        deadline = await _first_match(page, self.sel.chain("proposal", "deadline"))
        if deadline is not None:
            await humanize.human_type(deadline, self.sel.get("proposal", "deadline_text"))

        # A conferida final antes de enviar.
        await humanize.pause(1.5, 4.0)
        log.info("proposta preenchida: %s", form_url)

    async def _deliver_portfolios(self, page: Page, refs: list[str]) -> None:
        """Seleciona os portfólios no formulário — e CONFIRMA que pegou.

        Você escolhe quais portfólios entregar; este método os marca. O card é
        um componente Vue: clicar no botão troca o ícone de "adicionar"
        (`circle-plus`) para o de "selecionado" (`circle-verified`). Em vez de
        clicar e torcer, verificamos o ícone e reclicamos se necessário — foi o
        que expôs um bug de timing em que o clique acontecia antes da seção
        terminar de hidratar.
        """
        template = self.sel.get("proposal", "portfolio_template", default=None)
        verified = self.sel.get("proposal", "portfolio_selected_marker", default=None)
        if not template:
            log.info("entrega de portfólios não configurada — passo pulado")
            return

        for ref in refs:
            card_label = page.locator(template.format(ref=ref)).first
            try:
                await card_label.wait_for(state="visible", timeout=8000)
            except Exception:
                log.warning("portfólio %s não encontrado no formulário", ref)
                continue

            marker = page.locator(verified.format(ref=ref)) if verified else None

            for _tentativa in range(3):
                # Já está marcado? (pode vir pré-selecionado, ou o clique anterior pegou)
                if marker is not None and await marker.count() > 0:
                    break
                try:
                    await humanize.human_click(card_label, timeout=3000)
                except Exception as exc:
                    log.warning("clique no portfólio %s falhou: %s", ref, exc)
                await page.wait_for_timeout(400)
                if marker is None:  # sem marcador para verificar, confia no 1º clique
                    break
            else:
                log.warning("portfólio %s não confirmou seleção após 3 tentativas", ref)

    async def list_portfolios(self, lead_url: str) -> list[tuple[str, str]]:
        """Lê (índice, título) dos portfólios do perfil, do formulário real.

        O Lucas atualizou o portfólio na Workana desde o v1, então os rótulos no
        banco ficaram velhos. Em vez de renomear à mão, o app lê os títulos
        reais — mesma ideia dos anexos. Retorna [(ref, título), ...].

        CUIDADO ao chamar isto: abre o formulário de proposta de um projeto ao
        qual não vamos nos candidatar. É um padrão que um usuário não produz, e
        por isso é uma operação RARA e explícita (botão nos Ajustes), nunca
        automática.
        """
        async with browser.session("sincronizar portfólios") as page:
            await self._goto(page, self._form_url(lead_url))
            form_ready = self.sel.chain("proposal", "form_ready")[0]
            await page.locator(form_ready).wait_for(state="visible", timeout=20000)
            await humanize.dwell(page)

            out: list[tuple[str, str]] = []
            for i in range(30):
                card = page.locator(f"div[id='portfolio-{i}']")
                if await card.count() == 0:
                    break
                titulo_loc = card.locator(".portfolio-card-title").first
                try:
                    titulo = parsing.clean(await titulo_loc.inner_text(timeout=1500))
                except Exception:
                    titulo = f"Portfólio {i}"
                out.append((str(i), titulo or f"Portfólio {i}"))
            return out

    async def list_attachments(self, lead_url: str) -> list[str]:
        """Lê os nomes dos arquivos de anexo disponíveis na Workana.

        Substitui de vez o sistema de índices do v1 (a gambiarra ++/--Attachs):
        em vez de você manter uma lista de posições que mudava a cada arquivo
        adicionado, o app lê os NOMES reais direto da plataforma.

        Mesma ressalva de `list_portfolios`: abre um formulário de proposta sem
        propor. Operação rara e sob comando, nunca em laço.
        """
        async with browser.session("sincronizar anexos") as page:
            await self._goto(page, self._form_url(lead_url))
            form_ready = self.sel.chain("proposal", "form_ready")[0]
            await page.locator(form_ready).wait_for(state="visible", timeout=20000)

            opener = await _first_match(page, self.sel.chain("proposal", "attach_open"))
            if opener is None:
                return []
            await humanize.human_click(opener)

            item_css = self.sel.chain("proposal", "attach_item")[0]
            try:
                await page.locator(item_css).first.wait_for(state="visible", timeout=8000)
            except Exception:
                return []

            itens = page.locator(item_css)
            nomes: list[str] = []
            for i in range(await itens.count()):
                texto = parsing.clean(await itens.nth(i).inner_text())
                if texto:
                    nomes.append(texto)
            return nomes

    async def _attach_by_name(self, page: Page, names: list[str]) -> None:
        """Anexa arquivos pelo NOME — a gambiarra de índice do v1 morreu aqui.

        Robusto contra timing: o modal às vezes demora a abrir no meio do fluxo
        completo (a página está mais pesada). Tenta abrir algumas vezes e
        confirma que o modal apareceu antes de selecionar.
        """
        item_css = self.sel.chain("proposal", "attach_item")[0]

        # Abre o modal — com retry, porque no fluxo completo o primeiro clique
        # às vezes não pega (a seção ainda está hidratando).
        modal_aberto = False
        for _ in range(3):
            opener = await _first_match(page, self.sel.chain("proposal", "attach_open"))
            if opener is None:
                log.warning("botão de anexos não encontrado")
                return
            try:
                await humanize.human_click(opener, timeout=3000)
            except Exception as exc:
                log.warning("clique no botão de anexos falhou: %s", exc)
            try:
                await page.locator(item_css).first.wait_for(state="visible", timeout=6000)
                modal_aberto = True
                break
            except Exception:
                continue

        if not modal_aberto:
            log.warning("o modal de anexos não abriu após 3 tentativas")
            return

        for name in names:
            # Casa pelo nome VISÍVEL do arquivo, e confirma que marcou.
            item = page.locator(item_css).filter(has_text=name).first
            if await item.count() == 0:
                log.warning("anexo %r não encontrado na Workana", name)
                continue
            checkbox = item.locator("input[type='checkbox']").first
            for _ in range(2):
                if await checkbox.count() > 0 and await checkbox.is_checked():
                    break
                try:
                    await humanize.human_click(item, timeout=3000)
                except Exception as exc:
                    log.warning("anexo %r não selecionado: %s", name, exc)
                await page.wait_for_timeout(300)

        confirm = await _first_match(page, self.sel.chain("proposal", "attach_confirm"))
        if confirm is not None:
            await humanize.human_click(confirm)
            await page.wait_for_timeout(500)

    async def _turnstile_token(self, page: Page) -> str:
        """O token que a Cloudflare depositou no campo escondido.

        É a ÚNICA prova de que o desafio foi resolvido. Checkbox com aparência
        de marcado e token vazio é desafio NÃO resolvido — e é o token, não o
        visual, que a Workana valida no servidor.
        """
        campo = await _first_match(
            page, self.sel.chain("proposal", "turnstile", "token_field")
        )
        if campo is None:
            return ""
        try:
            return await campo.input_value(timeout=2000)
        except Exception:
            return ""

    async def _ensure_turnstile(self, page: Page) -> None:
        """Garante o token do Turnstile ANTES de enviar. Chama o Lucas se falhar.

        Desde 12/08/2026 a Workana põe um Turnstile dentro do formulário de
        proposta, de forma intermitente (a Cloudflare decide por score de risco:
        de duas propostas seguidas, a primeira veio sem widget e a segunda com).
        Antes disto, o `_submit` clicava em "Enviar orçamento" com o campo
        vazio, a Workana respondia "preencha o CAPTCHA e tente novamente", o
        formulário ficava na tela, e os 20s de espera estouravam — o que era
        lido como bloqueio e parava o app INTEIRO. Uma proposta que só precisava
        de um clique derrubava a fila toda.

        A escada, do barato para o caro:

        1. **Sem widget** — o caso comum. Não faz nada.
        2. **Token já preenchido** — o modo invisível resolve sozinho. Segue.
        3. **Marca o checkbox** dentro do iframe da Cloudflare e espera o token.
        4. **Chama o Lucas**: desminimiza a janela, avisa no bus e espera ele
           marcar à mão. Só depois de ele não aparecer é que isto vira bloqueio.

        O passo 4 não pode usar `browser.begin_manual`: aquele pega o `_op_lock`,
        que ESTA operação já está segurando — travaria em si mesmo. Por isso
        `show_window()`, que mexe na janela sem mexer no lock.
        """
        if await self._turnstile_token(page):
            return
        campo = await _first_match(
            page, self.sel.chain("proposal", "turnstile", "token_field")
        )
        if campo is None:
            return  # sem widget nesta proposta

        log.info("turnstile presente no formulário — marcando")

        alvo = self.sel.get("proposal", "turnstile", "frame_url_contains")
        frame = next((f for f in page.frames if alvo in (f.url or "")), None)
        if frame is not None:
            for css in self.sel.chain("proposal", "turnstile", "checkbox"):
                caixa = frame.locator(css).first
                try:
                    await caixa.wait_for(state="visible", timeout=5000)
                    await humanize.human_click(caixa)
                    break
                except Exception as exc:
                    log.debug("checkbox %s não clicável: %s", css, exc)

        if await self._aguardar_token(page, TURNSTILE_AUTO_SECONDS):
            log.info("turnstile resolvido pela automação")
            return

        # Não saiu sozinho. A pessoa resolve — é literalmente um clique — e a
        # proposta segue viva, em vez de virar um bloqueio geral do app.
        browser.show_window()
        try:
            await page.bring_to_front()
        except Exception:
            pass
        await bus.log(
            "A Workana pediu o CAPTCHA nesta proposta e eu não consegui marcar. "
            "A janela do navegador está aberta: marque 'Confirme que é humano' "
            f"e eu sigo sozinho (aguardo {TURNSTILE_MANUAL_SECONDS // 60} min).",
            level="warn",
        )
        try:
            if await self._aguardar_token(page, TURNSTILE_MANUAL_SECONDS):
                log.info("turnstile resolvido à mão pelo Lucas")
                await bus.log("CAPTCHA resolvido. Seguindo com o envio.")
                return
        finally:
            browser.rehide_window()

        # Ninguém resolveu. AGORA sim é bloqueio: insistir contra um desafio que
        # nem uma pessoa destravou é como um captcha vira conta suspensa.
        raise ChallengeDetected(
            "Workana", "turnstile no formulário não resolvido", page.url
        )

    async def _aguardar_token(self, page: Page, segundos: int) -> bool:
        """Espera o token aparecer, olhando de segundo em segundo."""
        for _ in range(segundos):
            await page.wait_for_timeout(1000)
            if await self._turnstile_token(page):
                return True
        return False

    async def _submit(self, page: Page) -> ProposalResult:
        """O clique final."""
        # ANTES do clique: a Workana recusa o envio sem o token, e a recusa é
        # indistinguível de um formulário mal preenchido.
        await self._ensure_turnstile(page)

        submit = await _first_match(page, self.sel.chain("proposal", "submit"))
        if submit is None:
            await self._check_challenge(page, embedded_ok=True)
            return ProposalResult(ok=False, message="botão de envio não encontrado")

        url_antes = page.url
        submit_css = self.sel.chain("proposal", "submit")[0]
        await humanize.human_click(submit)

        if await self._saiu_do_formulario(page, submit_css, url_antes):
            return ProposalResult(ok=True, message="proposta enviada", connects_spent=1)

        # O formulário continua na tela. Antes concluíamos direto "faltou
        # preencher um campo obrigatório" — mas um desafio no envio produz
        # exatamente este sintoma, e essa leitura errada mandava a fila seguir
        # para a próxima proposta como se fosse um erro de formulário. Checa o
        # bloqueio ANTES de culpar o formulário.
        await self._check_challenge(page, embedded_ok=True)

        # O caso específico que mais cai aqui: o token do Turnstile venceu entre
        # marcar e enviar (eles duram ~5 min). A Workana devolve "preencha o
        # CAPTCHA" com o formulário INTACTO — ou seja, dá para marcar de novo e
        # reenviar sem refazer nada. UMA tentativa só: se o segundo envio também
        # não sair, o problema não é o token.
        erro_captcha = parsing.fold(
            self.sel.get("proposal", "turnstile", "server_error_text", default="")
        )
        if erro_captcha and erro_captcha in await self._texto_do_corpo(page):
            log.info("token do turnstile venceu; marcando de novo e reenviando")
            await self._ensure_turnstile(page)
            submit = await _first_match(page, self.sel.chain("proposal", "submit"))
            if submit is not None:
                await humanize.human_click(submit)
                if await self._saiu_do_formulario(page, submit_css, url_antes):
                    return ProposalResult(
                        ok=True, message="proposta enviada", connects_spent=1
                    )

        return ProposalResult(
            ok=False,
            message=(
                "o formulário de proposta continuou na tela após enviar — "
                "pode ter faltado preencher algum campo obrigatório. "
                "Confira no site."
            ),
        )

    async def _texto_do_corpo(self, page: Page) -> str:
        """O texto visível da página, dobrado (minúsculo, sem acento)."""
        try:
            return parsing.fold(await page.locator("body").inner_text(timeout=3000))
        except Exception:
            return ""

    async def _saiu_do_formulario(
        self, page: Page, submit_css: str, url_antes: str
    ) -> bool:
        """COMO SABER QUE DEU CERTO.

        O v1 procurava um marcador de confirmação (`project_type_evalbids_worker`)
        que — confirmado pelo Lucas — nem sempre aparece; o próprio v1 não
        capturava a confirmação de forma confiável. Um marcador frágil dá
        falso-negativo: a proposta VAI, mas o app diz que falhou.

        O sinal robusto é comportamental: ao enviar, a Workana SAI do formulário
        de proposta — redireciona para a conversa com o cliente, ou substitui o
        formulário. Então sucesso = o botão de envio deixou de existir OU a URL
        mudou para fora de `/messages/bid/`.
        """
        try:
            await page.wait_for_function(
                """([submitSel, urlAntes]) => {
                    const saiuDoBid = !location.href.includes('/messages/bid/');
                    const urlMudou = location.href !== urlAntes;
                    const semBotao = !document.querySelector(submitSel);
                    return saiuDoBid || semBotao || urlMudou;
                }""",
                arg=[submit_css, url_antes],
                timeout=20000,
            )
            return True
        except Exception:
            return False

    # ------------------------------------------------------------------
    # Conta
    # ------------------------------------------------------------------

    async def account_info(self) -> AccountInfo:
        async with browser.session("dados da conta") as page:
            await self._goto(page, self.sel.get("account", "dashboard_url"))
            info = AccountInfo()

            container = await _first_match(page, self.sel.chain("account", "connects_container"))
            if container is not None:
                used = await _first_match(container, self.sel.chain("account", "connects_used"))
                if used is not None:
                    info.connects_used = parsing.parse_bids(await used.inner_text())
                total_text = parsing.clean(await container.inner_text())
                numbers = [int(n) for n in __import__("re").findall(r"\d+", total_text)]
                if len(numbers) >= 2:
                    info.connects_used, info.connects_total = numbers[0], numbers[1]

            attr = self.sel.get("account", "count_attribute")
            for key in ("notifications", "messages"):
                locator = await _first_match(page, self.sel.chain("account", key))
                if locator is not None:
                    raw = await locator.get_attribute(attr)
                    setattr(info, key, parsing.parse_bids(raw or ""))

            return info

    async def dismiss(self, lead_url: str) -> None:
        """Dispensar é local — a Workana não tem 'esconder projeto'."""
        return None
