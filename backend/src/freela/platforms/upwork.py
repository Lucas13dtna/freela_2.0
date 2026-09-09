"""Adapter da Upwork — **só busca**.

Não há `send_proposal` aqui, e a ausência é deliberada. O primeiro contato com
uma plataforma que caça automação tem que ser a operação de menor risco
possível: raspar uma listagem logada. Se um seletor estiver errado, se a sessão
não persistir, se a Cloudflare interpuser algo, isso aparece com custo zero —
e, sobretudo, um parser quebrado não se confunde com uma proposta que não saiu.
Misturar as duas coisas na mesma fase é justamente a confusão de diagnóstico que
`NotLoggedIn` e `ChallengeDetected` existem para desfazer.

O que a Upwork tem de diferente da Workana, e que este arquivo precisa tratar:

* **Login parcial.** Ela mostra parte da listagem para visitantes deslogados.
  Isso é pior do que falhar: a busca "funciona" com dados pobres e ninguém
  percebe. Daí o `logged_in_marker` positivo, além do negativo.
* **Concorrência em FAIXA** (`"5 to 10"`), não em número.
* **Suspensão não é captcha.** Um captcha passa em duas horas; uma conta
  suspensa não passa, e um disjuntor que expira sozinho volta a bater na mesma
  porta — dando mais evidência contra a conta a cada tentativa.
* **O saldo de connects vem de graça** na barra lateral de toda listagem, sem
  navegação própria.
"""

from __future__ import annotations

import asyncio
import logging
import re

from patchright.async_api import Locator, Page

from freela.api.events import bus
from freela.browser import browser
from freela.platforms import parsing
from freela.platforms.base import (
    AccountInfo,
    ChallengeDetected,
    LeadDetail,
    LeadRaw,
    ProposalDraft,
    ProposalResult,
    SearchFilters,
)
from freela.platforms.browser_base import BrowserPlatform, first_match, text_of
from freela.platforms.discovery import SourceHealth
from freela.services import humanize

log = logging.getLogger("freela.upwork")

#: Cooldown de uma SUSPENSÃO. Dez anos é "para sempre" na prática, e é o ponto:
#: só o Lucas pode liberar, depois de resolver com a Upwork. Um disjuntor que
#: destrava sozinho diante de uma conta suspensa volta a bater na mesma porta,
#: e cada tentativa é mais evidência contra ele.
SUSPENSAO_COOLDOWN_DIAS = 3650

#: Teto de rodadas de rolagem por listagem.
#:
#: Existe pelo caso da rolagem infinita: sem teto, uma listagem que sempre
#: carrega mais um lote deixaria o laço rodando para sempre, segurando o lock do
#: navegador. Generoso o bastante para os 30 do feed em rodadas de 2 golpes.
#: Quanto esperar um botão da Upwork sair de `disabled`, e quanto esperar um
#: modal fechar depois de confirmado.
#:
#: Constantes de módulo, e não números soltos, por um motivo prático: são os
#: caminhos de FALHA que as consomem por inteiro, e os testes que exercitam
#: falha pagavam 20s cada um — a suíte saiu de 5 para 15 minutos. Uma suíte
#: lenta é uma suíte que se roda menos, o que custa mais do que economiza.
#: Assim o teste encurta a paciência sem que a produção perca a dela.
ESPERA_HABILITAR_MS = 8_000
ESPERA_MODAL_FECHAR_MS = 6_000
ESPERA_MODAL_ABRIR_MS = 10_000
ESPERA_PAINEL_MS = 8_000
ESPERA_CONFIRMACAO_MS = 6_000

MAX_ROLAGENS = 15

#: "Rating is 4.8 out of 5." — a nota não está no texto de `client-feedback`
#: (que vem vazio), e sim no texto acessível do widget de estrelas.
_RATING_RE = re.compile(r"rating\s+is\s+([\d.,]+)\s+out\s+of\s+(\d+)", re.I)


class UpworkAdapter(BrowserPlatform):
    """A Upwork, hoje só como fonte de leads."""

    name = "upwork"
    display_name = "Upwork"

    # --- Metadados de LeadSource ---
    source_name = "upwork:scraping"
    platform = "upwork"
    uses_browser = True
    #: 10 min, mais conservador que os 5 da Workana. A Upwork bane por cadência
    #: e volume, e — segundo o reconhecimento de 06/09/2026 — a posição na lista
    #: do cliente é decidida por um LEILÃO de Connects, não por chegar antes.
    #: Correr por segundos não compra nada e entrega o padrão que faz banir.
    min_poll_seconds = 600
    #: UMA página. Medido em 08/09/2026: com o `search_pages` global (3), a
    #: busca abria três abas em paralelo, a página 3 não renderizava em 20s e a
    #: busca inteira morria com "a listagem não renderizou". Três navegações
    #: simultâneas contra a Cloudflare também é, por si só, sinal de robô — e a
    #: página 1 ordenada por recência já traz os 30 mais novos.
    max_search_pages = 1

    # ------------------------------------------------------------------
    # Desafio: suspensão é um caso à parte
    # ------------------------------------------------------------------

    async def _check_challenge(self, page, response=None, embedded_ok=False) -> None:
        """Como a base, mais a distinção entre bloqueio passageiro e definitivo.

        Roda a checagem herdada primeiro (status, seletores, texto) e, se ela
        deixar passar, procura os textos de suspensão. A ordem importa: um
        captcha é muito mais comum, e a checagem barata deve vir antes.
        """
        await super()._check_challenge(page, response, embedded_ok=embedded_ok)

        frases = self.sel.get("meta", "suspension_texts", default=[])
        if not frases:
            return
        corpo = await self._texto_do_corpo(page)
        if not corpo:
            return
        for frase in frases:
            if parsing.fold(frase) in corpo:
                raise ChallengeDetected(
                    self.display_name,
                    f"CONTA SUSPENSA ({frase!r}) — isto não passa sozinho",
                    page.url,
                    key=self.name,
                )

    def is_suspension(self, exc: ChallengeDetected) -> bool:
        """A evidência aponta suspensão, e não desafio passageiro?"""
        return "suspensa" in exc.evidence.lower()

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
        numeros = list(range(filters.page, filters.page + max(1, filters.pages)))
        abrir = browser.try_session_pages if filters.impatient else browser.session_pages

        async with abrir(len(numeros), "busca na Upwork", platform=self.name) as pages:
            escalonamento = self._escalonamento()
            resultados = await asyncio.gather(
                *(
                    self._search_page(page, filters, n, atraso=i * escalonamento)
                    for i, (page, n) in enumerate(zip(pages, numeros, strict=True))
                ),
                return_exceptions=True,
            )
        return self._juntar(resultados)

    def _juntar(self, resultados) -> list[LeadRaw]:
        """Deduplica e escolhe QUAL erro propagar.

        Bloqueio vence sessão caída, que vence o resto: o mais grave é o que
        precisa chegar ao usuário. Uma página que falhou não pode fazer as
        outras serem descartadas em silêncio.
        """
        erro_grave: Exception | None = None
        vistos: set[str] = set()
        leads: list[LeadRaw] = []

        for r in resultados:
            if isinstance(r, ChallengeDetected):
                erro_grave = r
                continue
            if isinstance(r, Exception):
                if erro_grave is None or not isinstance(erro_grave, ChallengeDetected):
                    erro_grave = r
                continue
            for lead in r:
                if lead.external_id in vistos:
                    continue
                vistos.add(lead.external_id)
                leads.append(lead)

        if not leads and erro_grave is not None:
            raise erro_grave
        return leads

    async def _search_page(
        self, page: Page, filters: SearchFilters, page_number: int, atraso: float = 0
    ) -> list[LeadRaw]:
        if atraso:
            await asyncio.sleep(atraso)
        # O ALVO da navegação: card de projeto OU marca de sessão. É o que a
        # espera do interstitial usa para saber que a página real chegou, em vez
        # de se contentar com o widget da Cloudflare ter sumido.
        await self._goto(page, self.search_url(filters, page_number), alvo=self._alvo())
        await self._wait_for_content(page)
        await self._carregar_todos(page)
        return await self.parse_listing(page)

    def _alvo(self) -> str:
        """O que prova que a listagem REAL chegou: um card de projeto.

        Só o card, e NÃO "card ou marca de sessão". A barra lateral renderiza
        antes dos resultados, então uma espera por "card OU sessão" termina na
        CASCA da página — e o parser, rodando em seguida, acha zero projetos e
        devolve "sucesso, 0 leads". Medido em 08/09/2026: a busca respondia
        HTTP 200 com lista vazia em 6,5s, sem erro nenhum.

        A diferença em relação à Workana: lá o marcador é o de DESLOGADO, que
        está ausente quando a sessão vale — então esperar por "card ou marcador"
        de fato espera pelo card. Aqui o marcador é o de LOGADO, que está sempre
        presente, e a mesma forma vira um curto-circuito.
        """
        return ", ".join(self.sel.chain("listing", "card"))

    async def _wait_for_content(self, page: Page) -> None:
        """Espera os PROJETOS, e distingue os três motivos de não vir nenhum.

        Zero projetos pode ser três coisas muito diferentes, e tratá-las igual
        é o modo de falha que este app inteiro existe para evitar:

        * **deslogado** — a Upwork mostra parte da listagem para visitantes, com
          dados pobres. Vira `NotLoggedIn`, que a UI sabe tratar.
        * **desafio** — vira `ChallengeDetected`, que abre o disjuntor.
        * **logado e sem resultados** — legítimo. Devolve vazio, mas AVISA:
          um filtro que não casa nada e um seletor quebrado produzem a mesma
          lista vazia, e só o aviso separa os dois.
        """
        logado = self.sel.get("meta", "logged_in_marker")

        try:
            await page.wait_for_selector(self._alvo(), timeout=20000, state="attached")
            return
        except Exception:
            pass

        # Sem cards. Antes de chamar de bloqueio, descobrir por quê.
        await self._check_challenge(page)

        if await page.locator(logado).count() == 0:
            raise self._not_logged_in()

        # Logado, sem desafio, sem projetos. É legítimo — mas dizer isso em voz
        # alta é o que impede um seletor quebrado de passar por "não há trabalho".
        await bus.log(
            f"A {self.display_name} respondeu logada, mas sem nenhum projeto na "
            "listagem. Pode ser busca sem resultados — ou o layout mudou. "
            "Confira a busca no site.",
            level="warn",
        )

    async def _carregar_todos(self, page: Page) -> int:
        """Rola até a listagem parar de crescer, e devolve quantos cards há.

        **Aqui a rolagem NÃO é disfarce — é o que traz os projetos.** É o oposto
        do que vale na Workana, e o docstring de `humanize.human_scroll` diz
        isso em letras claras: lá os cards existem no DOM assim que o Vue
        renderiza, e o texto avisa para não aumentar os passos esperando achar
        mais. Aquela medição é sobre a Workana.

        A Upwork renderiza o feed conforme se rola. Medido em 08/09/2026: a
        busca voltava com DOIS projetos, e a mesma página capturada à mão trazia
        trinta — porque quem capturou tinha rolado.

        Para quando a contagem se repete duas rodadas seguidas, e não num número
        fixo de golpes: o feed tem 30 e a busca tem 10, e um número fixo ou
        pararia cedo numa ou rolaria à toa na outra. O teto existe para o caso
        de rolagem infinita, que geraria um laço sem fim.
        """
        css = ", ".join(self.sel.chain("listing", "card"))
        anterior = await page.locator(css).count()
        estaveis = 0

        for _ in range(MAX_ROLAGENS):
            if not await self._rolar_um_pouco(page, css):
                break
            # A roda entra depois, como disfarce: a rolagem programática é um
            # salto, e um salto seco repetido não se parece com ninguém lendo.
            await humanize.human_scroll(page, passos=1)
            atual = await page.locator(css).count()

            if atual > anterior:
                estaveis = 0
            else:
                # Duas rodadas sem crescer: ou acabou, ou o resto está atrás de
                # paginação — que é assunto do `pages`, não da rolagem.
                estaveis += 1
                if estaveis >= 2:
                    break
            anterior = atual

        log.info("%s: %d projetos na listagem após rolar", self.name, anterior)
        return anterior

    async def _rolar_um_pouco(self, page: Page, css_card: str) -> bool:
        """Desce uma tela no contêiner que de fato rola. Devolve se conseguiu.

        Duas armadilhas, as duas medidas em 08/09/2026:

        1. **`mouse.wheel` rola o que está sob o cursor**, e o cursor começa em
           (0,0). Com o feed num contêiner interno, a roda ia para a janela e a
           lista não saía do lugar.
        2. **`scroll_into_view_if_needed` não rola quando já está visível.** Com
           os dois primeiros projetos cabendo na tela, o último card já estava à
           vista, a chamada virava no-op e a listagem nunca crescia — era esta a
           causa de a busca voltar com dois projetos.

        Daí rolar ATIVAMENTE, e subindo do card até achar quem realmente rola:
        pode ser um contêiner interno ou a própria página, e o parser não tem
        como saber qual de antemão.
        """
        return bool(
            await page.evaluate(
                """(css) => {
                    const cards = document.querySelectorAll(css);
                    if (!cards.length) return false;

                    // Sobe do ultimo card ate achar um ancestral que role.
                    let alvo = cards[cards.length - 1];
                    while (alvo && alvo !== document.body) {
                        const e = getComputedStyle(alvo).overflowY;
                        const rola = (e === 'auto' || e === 'scroll')
                            && alvo.scrollHeight > alvo.clientHeight + 4;
                        if (rola) break;
                        alvo = alvo.parentElement;
                    }
                    if (!alvo || alvo === document.body) {
                        alvo = document.scrollingElement || document.documentElement;
                    }

                    const antes = alvo.scrollTop;
                    alvo.scrollTop = antes + Math.max(300, alvo.clientHeight - 80);
                    // False quando ja estava no fim: e o sinal de parada, e
                    // evita gastar as rodadas restantes rolando o nada.
                    return alvo.scrollTop > antes;
                }""",
                css_card,
            )
        )

    # ------------------------------------------------------------------
    # Parsing — função PURA sobre um Page, testável com HTML fixo
    # ------------------------------------------------------------------

    async def parse_listing(self, page: Page) -> list[LeadRaw]:
        base_url = self.sel.get("meta", "base_url")
        cards = page.locator(", ".join(self.sel.chain("listing", "card")))

        leads: list[LeadRaw] = []
        for i in range(await cards.count()):
            try:
                lead = await self._parse_card(cards.nth(i), base_url)
            except Exception as exc:
                # Um card estranho não pode derrubar a página inteira: perder
                # um projeto é barato, perder trinta não é.
                log.warning("card %d da Upwork não parseou: %s", i, exc)
                continue
            if lead is not None:
                leads.append(lead)
        return leads

    async def _parse_card(self, card: Locator, base_url: str) -> LeadRaw | None:
        titulo = await text_of(card, self.sel.chain("listing", "title"))
        if not titulo:
            titulo = await self._titulo_do_aria(card)
        if not titulo:
            return None

        link = await first_match(card, self.sel.chain("listing", "link"))
        href = await link.get_attribute("href") if link else None
        if not href:
            return None
        url = href if href.startswith("http") else f"{base_url}{href}"

        external_id = await self._external_id(card, href)
        if not external_id:
            return None

        job_type = await text_of(card, self.sel.chain("listing", "job_type"))
        por_hora = "hourly" in job_type.lower()

        budget_raw = await text_of(card, self.sel.chain("listing", "budget"))
        if por_hora and not budget_raw:
            # Em projeto por hora o card traz a DURAÇÃO, não a taxa — a taxa só
            # aparece na página do projeto. Guardar a duração como `budget_raw`
            # deixa a UI com algo verdadeiro para mostrar em vez de um vazio.
            budget_raw = await text_of(card, self.sel.chain("listing", "duration"))
            budget_min = budget_max = None
        else:
            budget_min, budget_max = parsing.parse_money(budget_raw, "USD")

        return LeadRaw(
            external_id=external_id,
            title=titulo,
            url=url,
            description=await text_of(card, self.sel.chain("listing", "description")),
            budget_raw=budget_raw,
            budget_min=budget_min,
            budget_max=budget_max,
            budget_hourly=por_hora,
            currency="USD",
            # FAIXA, não número. Ver `parse_bids_range`: devolver o piso faria
            # todo lead da Upwork ganhar pontos de concorrência de graça.
            bids_count=parsing.parse_bids_range(
                await text_of(card, self.sel.chain("listing", "bids"))
            ),
            posted_at=parsing.parse_relative_date(
                await text_of(card, self.sel.chain("listing", "date"))
            ),
            skills=await self._skills(card),
            **await self._cliente(card),
        )

    async def _external_id(self, card: Locator, href: str) -> str:
        """O uid do ATRIBUTO do card, com a URL como reserva.

        O `data-ev-opening_uid` é o mesmo número do ciphertext da URL
        (`~02` + uid) e o mesmo que a API oficial devolve. É essa coincidência
        que permite trocar scraping por API sem duplicar a lista inteira e sem
        ressuscitar leads já dispensados.
        """
        atributo = self.sel.get("listing", "card_uid_attribute")
        # Os dois lugares, nesta ordem: no FEED o uid está no próprio card; na
        # BUSCA, num descendente (o cabeçalho e o link do título o carregam).
        # Procurar só num dos dois deixava metade das páginas sem id.
        uid = await card.get_attribute(atributo)
        if not uid:
            portador = await first_match(
                card, self.sel.chain("listing", "card_uid_selector")
            )
            uid = await portador.get_attribute(atributo) if portador else None
        if uid:
            return f"~02{uid}"
        # Reserva: o último segmento do slug, "...-Animator_~022096567564314076166".
        bruto = parsing.external_id_from_url(href)
        _, _, depois = bruto.partition("_")
        return depois or bruto

    async def _titulo_do_aria(self, card: Locator) -> str:
        """Reserva: o `aria-label` do botão de salvar traz o título completo."""
        botao = await first_match(
            card, self.sel.chain("listing", "title_fallback_attr_selector")
        )
        if botao is None:
            return ""
        rotulo = await botao.get_attribute(
            self.sel.get("listing", "title_fallback_attribute")
        )
        prefixo = self.sel.get("listing", "title_fallback_prefix")
        return parsing.strip_prefix(parsing.clean(rotulo), prefixo)

    async def _skills(self, card: Locator) -> list[str]:
        itens = card.locator(", ".join(self.sel.chain("listing", "skills")))
        return [
            parsing.clean(await itens.nth(i).inner_text())
            for i in range(await itens.count())
        ]

    async def _cliente(self, card: Locator) -> dict:
        """O dossiê do cliente.

        A Upwork não expõe "% de projetos pagos" como a Workana. O equivalente
        mais próximo é o par (pagamento verificado, quanto já gastou), e é ele
        que alimenta o mesmo campo de score — um cliente verificado com US$ 50 mil
        gastos é o análogo de quem paga 90% na Workana.
        """
        rating = None
        estrelas = await first_match(card, self.sel.chain("listing", "client_rating"))
        if estrelas is not None:
            casou = _RATING_RE.search(parsing.clean(await estrelas.inner_text()))
            if casou:
                rating = parsing._to_float(casou.group(1), "USD")

        # ⚠️ O elemento `payment-verified` existe MESMO QUANDO NÃO É verificado
        # — só o texto muda. Tratar a presença dele como confirmação daria todo
        # cliente por verificado, e o portão de reputação do autopilot passaria
        # a aprovar qualquer um.
        pagamento = parsing.fold(
            await text_of(card, self.sel.chain("listing", "client_payment"))
        )
        nao = self.sel.get("listing", "client_payment_unverified_text", default="unverified")
        sim = self.sel.get("listing", "client_payment_verified_text")
        verificado = bool(pagamento) and nao not in pagamento and sim in pagamento
        gasto = parsing.parse_compact_amount(
            await text_of(card, self.sel.chain("listing", "client_spent"))
        )

        return {
            "client_rating": rating,
            # O texto vem com o rotulo colado ("Location" + o pais),
            # e o rotulo precisa sair.
            "client_country": parsing.strip_prefix(
                await text_of(card, self.sel.chain("listing", "client_country")),
                self.sel.get("listing", "client_country_prefix", default=""),
            )
            or None,
            # Verificado é o piso de confiança; o quanto gastou refina. Sem
            # verificação, não há sinal — e `None` diz isso melhor que 0.0,
            # que o autopilot leria como "cliente que não paga".
            "client_paid_percent": (100.0 if verificado else None),
            "client_projects_paid": int(gasto) if gasto else None,
        }

    # ------------------------------------------------------------------
    # Detalhe e conta
    # ------------------------------------------------------------------

    async def fetch_detail(self, lead_url: str) -> LeadDetail:
        alvo = ", ".join(self.sel.chain("detail", "description"))
        async with browser.session(f"briefing de {lead_url}", platform=self.name) as page:
            # Com ALVO: a página do projeto também fica atrás da Cloudflare, e
            # sem dizer o que se espera a rotina de interstitial só consegue
            # afirmar que o obstáculo sumiu — o que chega cedo demais.
            await self._goto(page, lead_url, alvo=alvo)
            await humanize.human_scroll(page, passos=2)
            descricao = await text_of(page, self.sel.chain("detail", "description"))
            return LeadDetail(
                description=descricao,
                extra={"connects_required": str(await self._connects_do_projeto(page))},
            )

    async def _connects_do_projeto(self, page: Page) -> int:
        """"Send a proposal for: 9 Connects" — o custo ANTES de abrir o formulário.

        Ler aqui, e não no envio, é o que permite o orçamento de connects
        decidir se vale a pena sem gastar uma sessão de navegador abrindo um
        formulário que talvez não se use.
        """
        marcador = parsing.fold(self.sel.get("detail", "connects_required_text"))
        corpo = await self._texto_do_corpo(page)
        # Regex, e não `splitlines`: `_texto_do_corpo` passa por `clean`, que
        # colapsa TODA sequência de espaço — inclusive as quebras de linha. O
        # corpo chega como uma linha só, então procurar linha a linha lia o
        # primeiro número da página inteira e o chamava de "connects".
        casou = re.search(rf"{re.escape(marcador)}\D{{0,20}}(\d+)", corpo)
        return int(casou.group(1)) if casou else 0

    async def account_info(self) -> AccountInfo:
        """O saldo de connects.

        Vem da barra lateral da própria LISTAGEM, sem navegação dedicada — ao
        contrário da Workana, que exige abrir o dashboard. Uma ida ao site a
        menos por consulta.
        """
        async with browser.session("saldo de connects", platform=self.name) as page:
            await self._goto(page, self.sel.get("account", "dashboard_url"))
            texto = await text_of(page, self.sel.chain("account", "connects_container"))
            return AccountInfo(connects_used=None, connects_total=parsing.parse_bids(texto))

    async def healthcheck(self) -> SourceHealth:
        try:
            async with browser.session("healthcheck da Upwork", platform=self.name) as page:
                await self._goto(page, self.search_url(SearchFilters()))
                logado = (
                    await page.locator(self.sel.get("meta", "logged_in_marker")).count()
                    > 0
                )
        except Exception as exc:
            return SourceHealth(False, f"{type(exc).__name__}: {exc}", mode="scraping")
        return SourceHealth(
            logado,
            "sessão ativa" if logado else "sessão expirada — faça login",
            mode="scraping",
        )

    # ------------------------------------------------------------------
    # Envio
    # ------------------------------------------------------------------
    #
    # A economia manda no desenho: 9 connects por proposta, saldo de 32. São
    # TRÊS tentativas antes de o saldo acabar, e um campo obrigatório que o
    # preenchimento erre custa uma delas — sem dizer qual campo foi.
    #
    # Daí `prepare_in_browser`: preenche tudo e PARA, entregando a janela. Ele
    # valida cada seletor contra o site real por zero connects, e continua útil
    # depois disso como o caminho de "quero olhar antes desta aqui".

    async def send_proposal(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche e envia, numa sessão só."""
        async with browser.session(
            f"proposta para {draft.lead_url}", platform=self.name
        ) as page:
            recusa = await self._preencher(page, draft)
            if recusa is not None:
                return recusa

            # APRENDE também no envio, não só na conferência.
            #
            # Antes só o "Conferir no site" lia os dropdowns, e o efeito era um
            # campo que nunca se preenchia para quem escoa a fila direto: sem
            # opções, não há o que escolher, e sem escolher nunca se aprende.
            # Um recurso que depende de um passo manual opcional não está
            # entregue.
            #
            # Custa duas aberturas de dropdown num formulário já preenchido, e
            # só na primeira vez importa — depois disso as listas já estão
            # gravadas e o resultado é o mesmo.
            aprendidas = await self.ler_opcoes_dos_dropdowns(page)
            resultado = await self._submit(page, draft)
            resultado.discovered_options = aprendidas
            return resultado

    async def prepare_in_browser(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche o formulário e ENTREGA a janela, sem enviar.

        Devolve `ok=False` de propósito: nada foi enviado, e dizer o contrário
        faria a fila marcar como enviada uma proposta que ainda espera um clique
        seu. A mensagem é que carrega o significado, e a rota que chama isto não
        muda o estado da proposta.
        """
        async with browser.session(
            f"conferência da proposta para {draft.lead_url}", platform=self.name
        ) as page:
            recusa = await self._preencher(page, draft)
            if recusa is not None:
                return recusa
            # APRENDE antes de entregar a janela: é a única passagem em que
            # abrir o dropdown não custa nada, e a lista lida aqui vira o
            # dropdown da tela de enfileirar.
            opcoes = await self.ler_opcoes_dos_dropdowns(page)
            custo = await self._custo_no_botao(page)
            # Só abre o seletor quando NÃO havia portfólios para o app marcar.
            #
            # Com portfólios no rascunho, `_preencher_campos` já os marcou e
            # fechou o modal; reabri-lo aqui poria uma janela por cima de um
            # formulário pronto, sugerindo que faltava fazer algo que já foi
            # feito.
            portfolios = (
                False if draft.portfolio_refs else await self.abrir_portfolios(page)
            )
            await browser.hold_current(f"proposta para {draft.lead_url}")

        instrucao = (
            "Formulário preenchido no navegador. Confira e clique em "
            + (f"'Send for {custo} Connects'" if custo else "enviar")
            + " você mesmo; depois marque 'Já enviei' na fila."
        )
        if portfolios:
            instrucao += " A seleção de portfólios está aberta — escolha ali."
        return ProposalResult(
            ok=False,
            discovered_options=opcoes,
            message=instrucao,
        )

    async def _preencher(self, page: Page, draft: ProposalDraft) -> ProposalResult | None:
        """Abre o formulário e preenche tudo. Devolve uma RECUSA, ou `None` se
        deu tudo certo.

        Recusa em vez de exceção porque o resultado precisa chegar à fila como
        um motivo legível: um traceback vira "falhou" e deixa você sem saber se
        a proposta foi ou não.
        """
        await self._abrir_formulario(page, draft.lead_url)

        # ANTES de preencher qualquer coisa: descobrir as perguntas depois seria
        # trabalho jogado fora.
        recusa = await self._recusar_se_tem_perguntas(page)
        if recusa is not None:
            return recusa

        await self._preencher_campos(page, draft)
        # A conferida final antes de qualquer clique. Fica AQUI e não no
        # preenchimento: o teste de campos roda contra uma fixture e não tem por
        # que esperar segundos por um disfarce que só faz sentido no site real.
        await humanize.pause(1.5, 4.0)
        return None

    async def _recusar_se_tem_perguntas(self, page: Page) -> ProposalResult | None:
        """A vaga tem perguntas de triagem? Então o app não envia.

        Elas são por vaga e em texto livre. A IA responder é recurso legítimo,
        mas para depois — e só com as respostas VISÍVEIS antes do envio: uma
        tela que mostrasse valor e carta enquanto o app respondia outra coisa em
        seu nome seria pior que não automatizar.
        """
        if not await self._tem_perguntas(page):
            return None
        await bus.log(
            "Esta vaga da Upwork tem perguntas de triagem. Responda e envie "
            "à mão; depois marque 'Já enviei' na fila.",
            level="warn",
        )
        return ProposalResult(
            ok=False,
            message=(
                "Esta vaga tem perguntas de triagem, que são específicas da "
                "vaga e escritas em texto livre. O app não as responde por "
                "você: envie pelo site e marque 'Já enviei'."
            ),
        )

    async def _preencher_campos(self, page: Page, draft: ProposalDraft) -> None:
        """Só o preenchimento, sem navegar e sem enviar.

        Separado de `_preencher` para ser testável contra a fixture do
        formulário real — que é a única forma barata de provar os seletores. Um
        método que navegasse junto só poderia ser testado contra o site, a 9
        connects por tentativa.
        """
        await self._modo_de_pagamento(page, draft.payment_mode)
        await self._duracao(page, draft.duration)

        amount = await first_match(page, self.sel.chain("proposal", "amount"))
        if amount is not None:
            await humanize.human_type(amount, str(int(draft.bid_amount)))

        # Texto longo é COLADO, não digitado: ninguém digita 1500 caracteres, e
        # o `fill()` cru não dispara evento nenhum de entrada num formulário Vue.
        message = await first_match(page, self.sel.chain("proposal", "message"))
        if message is not None:
            await humanize.paste_text(message, draft.message)

        await self._boost(page, draft.boost_connects)
        await self._rate_increase(page)

        # Os portfólios por ÚLTIMO: eles abrem um modal por cima do formulário,
        # e preencher campos com ele aberto acertaria o modal, não o formulário.
        if draft.portfolio_refs:
            await self._selecionar_portfolios(page, draft.portfolio_refs)

    async def _abrir_formulario(self, page: Page, lead_url: str) -> None:
        """Vai à página do projeto e clica em "Apply now".

        Pela PÁGINA, e não montando a URL do formulário: o botão é um
        `<button id="submit-proposal-button">`, não um link, então não há URL
        para copiar — e mesmo que houvesse, derivá-la seria supor um formato que
        a Upwork nunca prometeu. Clicar é também o que uma pessoa faz.
        """
        await self._goto(page, lead_url, alvo=self.sel.chain("detail", "description")[0])

        # Uma pessoa lê o projeto antes de responder.
        await humanize.human_scroll(page, passos=2)

        apply_btn = await first_match(page, self.sel.chain("detail", "apply_button"))
        if apply_btn is None:
            await self._check_challenge(page)
            raise RuntimeError(
                "não achei o botão 'Apply now' na página do projeto — "
                "pode ser que você já tenha se candidatado"
            )
        await humanize.human_click(apply_btn)

        pronto = self.sel.chain("proposal", "form_ready")[0]
        try:
            await page.locator(pronto).wait_for(state="visible", timeout=25_000)
        except Exception:
            # SALDO antes de tudo: a Upwork recusa abrir o formulário quando os
            # connects não cobrem a vaga e mostra um modal de compra no lugar.
            # Sem checar isto, a espera estoura e o app reporta "não renderizou"
            # — que manda procurar um seletor quebrado quando o problema é
            # dinheiro.
            if await self._sem_connects(page):
                raise RuntimeError(
                    "a Upwork pediu para comprar connects: o seu saldo não "
                    "cobre esta vaga. Escolha um projeto mais barato ou "
                    "recarregue."
                )
            # O formulário não renderizar também pode ser desafio, não lentidão.
            await self._check_challenge(page)
            log.warning("o formulário de proposta não renderizou: %s", page.url)
            raise

    async def _primeiro_visivel(self, scope, chain: list[str]) -> Locator | None:
        """O primeiro elemento VISÍVEL da cadeia, e não o primeiro do DOM.

        A Upwork duplica os botões de rodapé em duas variantes por media query:
        uma de desktop e uma de mobile, ambas no DOM, uma escondida por vez.
        Medido em 09/09/2026: acima de ~1000px aparece "Add to highlights";
        abaixo, "Add N/4" — e a outra fica `display:none`.

        Pegar o primeiro do DOM acerta só numa das duas larguras. E o erro é
        SILENCIOSO: `human_click` clica por coordenada, e num elemento
        escondido o navegador ignora sem levantar nada — foi exatamente assim
        que o "Add to highlights" deixou de ser clicado com a janela estreita.

        O mesmo tratamento que `_botao_do_item` já dava aos botões dos itens; o
        rodapé tinha ficado de fora.
        """
        for css in chain:
            alvo = scope.locator(css)
            try:
                visivel = alvo.locator("visible=true")
                if await visivel.count() > 0:
                    return visivel.first
            except Exception:
                continue
        # Nenhum visível: devolve o primeiro que existir, para quem chama poder
        # relatar "está desabilitado" em vez de "não achei".
        return await first_match(scope, chain)

    async def _modal_fechou(self, page: Page, timeout_ms: int | None = None) -> bool:
        """O modal de highlights sumiu? É o sinal de que a confirmação pegou."""
        timeout_ms = ESPERA_MODAL_FECHAR_MS if timeout_ms is None else timeout_ms
        for css in self.sel.chain("proposal", "highlights_modal"):
            alvo = page.locator(css)
            try:
                await alvo.first.wait_for(state="hidden", timeout=timeout_ms)
                return True
            except Exception:
                return False
        return True

    async def _clicar_quando_habilitar(
        self, alvo: Locator, *, rotulo: str, timeout_ms: int | None = None
    ) -> bool:
        """Espera o botão HABILITAR e então clica. Devolve se o clique saiu.

        Existe porque `humanize.human_click` clica por COORDENADA
        (`page.mouse.click`), para não acertar sempre o centro geométrico — o
        que é o ponto dele. O efeito colateral é que ele não espera por
        "clicável" como o `locator.click()` do Playwright faria: num botão
        desabilitado o clique acerta o pixel, o navegador ignora, e **nenhuma
        exceção é levantada**. O código acha que clicou.

        Foi assim que os portfólios ficavam marcados na tela e nunca aplicados
        (09/09/2026): o "Add to highlights" nasce `disabled` e só habilita
        depois que o Vue registra as seleções.

        Vale para todo botão que a Upwork habilita por estado — o "Continue to
        submit" da confirmação de preço fechado é o outro.
        """
        timeout_ms = ESPERA_HABILITAR_MS if timeout_ms is None else timeout_ms
        try:
            await alvo.wait_for(state="visible", timeout=5_000)
            for _ in range(max(1, timeout_ms // 200)):
                if not await alvo.is_disabled():
                    break
                await alvo.page.wait_for_timeout(200)
        except Exception:
            log.debug("não consegui observar o botão de %s", rotulo, exc_info=True)

        try:
            if await alvo.is_disabled():
                log.warning("o botão de %s continuou desabilitado", rotulo)
                return False
        except Exception:
            return False

        try:
            await humanize.human_click(alvo)
        except Exception:
            log.warning("não consegui clicar em %s", rotulo, exc_info=True)
            return False
        return True

    async def _clicar_de_verdade(self, alvo: Locator, *, rotulo: str) -> bool:
        """O clique COMUM do Playwright, como segunda tentativa.

        `human_click` clica por coordenada para não acertar sempre o centro do
        botão. O preço é que ele erra em silêncio: se o ponto estiver fora da
        viewport, coberto por um popper ou por cima de um elemento que não
        aceita o clique, o navegador simplesmente ignora e nada é levantado.

        `locator.click()` é o oposto: espera o elemento ficar acionável e, se
        algo interceptar o ponteiro, LEVANTA dizendo o quê. Menos humano, e é
        por isso que é a segunda tentativa e não a primeira — mas entre uma
        proposta sem os portfólios que você escolheu e um clique menos
        disfarçado, o disfarce é o que vale menos.
        """
        try:
            await alvo.click(timeout=5_000)
            return True
        except Exception as exc:
            log.warning("o clique direto em %s também falhou: %s", rotulo, exc)
            return False

    async def _sem_connects(self, page: Page) -> bool:
        """A Upwork está pedindo para comprar connects?

        Por TEXTO, e não por seletor: não há captura deste modal, e inventar um
        seletor de memória é o erro que este projeto já pagou caro (a primeira
        versão do `upwork.yaml` acertou 2 de 11).

        Erra para o lado de RECUSAR, e aqui isso é seguro: o pior caso é mandar
        fazer à mão uma operação que daria certo. O caso oposto — não detectar —
        é o app dizendo "o formulário não renderizou" enquanto a Upwork pede
        dinheiro na tela.
        """
        marcadores = self.sel.get(
            "proposal", "insufficient_connects_texts", default=[]
        )
        if not marcadores:
            return False
        corpo = await self._texto_do_corpo(page)
        return any(parsing.fold(t) in corpo for t in marcadores)

    async def _tem_perguntas(self, page: Page) -> bool:
        """A vaga tem perguntas de triagem?

        Estrutural, e não por seletores de pergunta: nenhuma das vagas
        capturadas tinha perguntas, então eu nunca vi o HTML delas. O que dá
        para afirmar é o contrário — o contêiner existe sempre e veio VAZIO nas
        duas capturas. "Existe algum campo de entrada aqui dentro" é uma
        pergunta que sei responder sem ter visto o caso positivo.

        Erra para o lado barato: um falso POSITIVO manda enviar à mão uma
        proposta que daria para automatizar (custo: seu tempo); um falso
        negativo enviaria uma proposta com pergunta em branco (custo: 9 connects
        e a impressão).
        """
        dentro = self.sel.get("proposal", "questions_input", default="input, textarea, select")
        for css in self.sel.chain("proposal", "questions_container"):
            area = page.locator(css)
            if await area.count() == 0:
                continue
            if await area.first.locator(dentro).count() > 0:
                log.info("vaga com perguntas de triagem: %s", page.url)
                return True
        return False

    async def _modo_de_pagamento(self, page: Page, modo: str) -> None:
        """Escolhe "By project" ou "By milestone" — EXPLICITAMENTE.

        O formulário abre em "By milestone" com um Milestone 1 já montado.
        Deixar no default entregaria ao cliente uma proposta com estrutura de
        marcos que ninguém revisou, e o cliente não tem como saber que ninguém
        revisou.

        Clica no <label>: os <input type="radio"> têm classe `sr-only`, são
        invisíveis, e clicar neles direto falha com "element is not visible".
        """
        chave = "payment_milestone" if modo == "milestone" else "payment_project"
        alvo = await first_match(page, self.sel.chain("proposal", chave))
        if alvo is None:
            log.warning("não achei o seletor de modo de pagamento (%s)", modo)
            await bus.log(
                "Não achei a opção de modo de pagamento no formulário da Upwork. "
                "Confira antes de enviar.",
                level="warn",
            )
            return

        await humanize.human_click(alvo)

        # CONFERE que pegou, em vez de clicar e torcer: é um radio dentro de um
        # componente Vue, e o clique no label pode não propagar se a seção ainda
        # estava hidratando.
        if modo != "milestone":
            marcado = self.sel.get("proposal", "payment_project_input", default="")
            if marcado:
                try:
                    if not await page.locator(marcado).first.is_checked():
                        await humanize.human_click(alvo)
                except Exception:
                    log.warning("não consegui confirmar o modo de pagamento")

    async def _duracao(self, page: Page, desejada: str) -> None:
        """Escolhe a duração do projeto, se você informou uma.

        As opções são LIDAS DA TELA, não de uma lista neste código. O dropdown é
        um componente Vue: as opções só existem no DOM depois de abri-lo, e uma
        lista fixa que não casasse deixaria o campo em branco em silêncio — que
        no envio vira "o formulário continuou na tela" sem dizer por quê.

        Sem `desejada`, nem abre o dropdown: um campo que você não pediu para
        preencher fica como a Upwork o deixou.
        """
        if not desejada.strip():
            return

        await self._escolher_no_dropdown(
            page, "duration_toggle", desejada, rotulo="duração"
        )

    async def _escolher_no_dropdown(
        self, page: Page, chave: str, desejado: str, *, rotulo: str
    ) -> bool:
        """Abre um dropdown Vue e escolhe a opção pelo TEXTO. Devolve se pegou.

        Um só para todos: duração e os dois do "Schedule a rate increase" são o
        mesmo componente, e três cópias divergiriam na primeira vez que alguém
        mexesse numa delas.

        Sem `desejado`, nem abre: um campo que você não pediu para preencher
        fica como a Upwork o deixou.
        """
        if not desejado.strip():
            return False

        toggle = await first_match(page, self.sel.chain("proposal", chave))
        if toggle is None:
            log.info("dropdown de %s não encontrado — passo pulado", rotulo)
            return False

        await humanize.human_click(toggle)
        alvo = parsing.fold(desejado)
        for opcao in await self._opcoes_abertas(page):
            texto = parsing.fold(await opcao.inner_text())
            # Igualdade primeiro, "contém" depois: a Upwork às vezes acrescenta
            # um sufixo ao rótulo, e exigir igualdade exata deixaria o campo em
            # branco por causa de uma palavra a mais.
            if texto == alvo or alvo in texto:
                await humanize.human_click(opcao)
                return True

        # Não achou: fecha o dropdown e AVISA. Deixá-lo aberto atrapalharia o
        # resto do preenchimento, e o silêncio esconderia o campo em branco.
        await page.keyboard.press("Escape")
        log.warning("%s %r não está entre as opções da Upwork", rotulo, desejado)
        await bus.log(
            f"A opção '{desejado}' ({rotulo}) não existe no formulário desta "
            "vaga. O campo ficou em branco — confira antes de enviar.",
            level="warn",
        )
        return False

    async def _rate_increase(self, page: Page) -> None:
        """O "Schedule a rate increase" das vagas por HORA: sempre "Never".

        Decidido pelo Lucas em 09/09/2026, depois de envios reais falharem. Não
        encostar no campo NÃO era o mesmo que recusar o aumento: a Upwork valida
        a frequência ("Enter a rate-increase frequency") e o formulário ficava
        preso, o que chega aqui como "o formulário continuou na tela" — sem
        dizer que o problema era um dropdown intocado.

        Recusar é a escolha certa por si só, não só a que destrava: a própria
        Upwork avisa que o termo "can't be changed once you accept an offer from
        your client". É um compromisso irreversível, da mesma classe do valor —
        e valor, neste app, você digita.

        Sem argumentos de propósito. Enquanto a frequência e o percentual eram
        parâmetros, existia um caminho em que o app se comprometia com um
        aumento por conta própria; "sempre Never" é uma garantia que se lê no
        tipo, não uma que depende de todo chamador passar vazio.
        """
        if await first_match(page, self.sel.chain("proposal", "sri_container")) is None:
            log.info("esta vaga não tem 'Schedule a rate increase' — passo pulado")
            return

        toggle = await self._primeiro_visivel(
            page, self.sel.chain("proposal", "sri_frequency_toggle")
        )
        if toggle is None:
            log.warning("a seção do aumento existe, mas o dropdown não")
            return

        await humanize.human_click(toggle)
        opcoes = await self._opcoes_abertas(page)
        candidatos = [
            parsing.fold(t) for t in self.sel.get("proposal", "sri_never_texts") or []
        ]

        rotulos: list[str] = []
        for opcao in opcoes:
            texto = (await opcao.inner_text()).strip()
            rotulos.append(texto)
            if any(c in parsing.fold(texto) for c in candidatos):
                await humanize.human_click(opcao)
                log.info("aumento programado recusado com %r", texto)
                return

        # Não achou. Fecha o dropdown e AVISA COM OS RÓTULOS REAIS.
        #
        # É o aviso que conserta o problema numa rodada só: `sri_never_texts` é
        # uma lista de candidatos justamente porque o rótulo exato nunca foi
        # visto (as opções são Vue e não existem em captura nenhuma), e a lista
        # que sai aqui é a que falta. Um "não deu certo" sem os rótulos mandaria
        # capturar a página de novo.
        await page.keyboard.press("Escape")
        log.warning("nenhuma opção de 'sem aumento' entre %s", rotulos)
        await bus.log(
            "Não achei a opção de recusar o aumento programado. As opções desta "
            f"vaga são: {', '.join(rotulos) or '(nenhuma lida)'}. O campo ficou "
            "em branco e a Upwork pode recusar o envio.",
            level="warn",
        )

    async def _opcoes_abertas(self, page: Page) -> list[Locator]:
        """As opções do dropdown JÁ ABERTO, na primeira cadeia que casar."""
        for css in self.sel.chain("proposal", "duration_option"):
            opcoes = page.locator(css)
            n = await opcoes.count()
            if n:
                return [opcoes.nth(i) for i in range(n)]
        return []

    #: Os dropdowns cujas opções o app APRENDE do site, e onde as guarda.
    #:
    #: Todo campo aqui é um `<select>` do ponto de vista de quem preenche, mas
    #: um componente Vue do ponto de vista do DOM: as opções não existem antes
    #: de alguém abrir. Nenhuma fixture as captura, e escrevê-las de memória é o
    #: erro que este projeto já pagou caro — então o app lê do próprio site na
    #: conferência, que é a passagem em que abrir um dropdown não custa nada.
    DROPDOWNS_APRENDIDOS: dict[str, str] = {
        "duration_toggle": "upwork_duration_options",
        # A frequência continua sendo lida, e o percentual não.
        #
        # Desde que o aumento programado passou a ser sempre "Never", nenhum dos
        # dois é escolhido por você — mas a lista da frequência é o diagnóstico
        # de `sri_never_texts`: se o rótulo de recusa mudar, ela é o que diz o
        # rótulo novo, gravado sem precisar de uma captura nova.
        "sri_frequency_toggle": "upwork_rate_increase_every_options",
    }

    async def ler_opcoes_dos_dropdowns(self, page: Page) -> dict[str, list[str]]:
        """As opções de TODOS os dropdowns aprendidos, por chave de ajuste.

        Uma volta só para os três. A primeira versão lia só a duração, e os
        outros dois nasceram como campo de texto na tela — o mesmo erro que a
        duração já tinha tido, repetido por não generalizar na hora.
        """
        achadas: dict[str, list[str]] = {}
        for chave, ajuste in self.DROPDOWNS_APRENDIDOS.items():
            opcoes = await self._ler_opcoes(page, chave)
            if opcoes:
                achadas[ajuste] = opcoes
        return achadas

    async def _ler_opcoes(self, page: Page, chave: str) -> list[str]:
        """Abre UM dropdown, lê os rótulos e fecha.

        As opções são um componente Vue: NÃO existem no DOM antes de alguém
        abrir. Por isso não há como capturá-las numa fixture estática, e por
        isso o app aprende com o site em vez de carregar uma lista escrita de
        memória — a mesma lista que, no `upwork.yaml`, acertou 2 de 11 na
        primeira tentativa.

        Roda só na CONFERÊNCIA, não no envio: é uma interação a mais com o
        formulário, e no envio ela não pagaria nada.
        """
        toggle = await self._primeiro_visivel(page, self.sel.chain("proposal", chave))
        if toggle is None:
            return []
        try:
            await humanize.human_click(toggle)
            achadas = [
                (await o.inner_text()).strip() for o in await self._opcoes_abertas(page)
            ]
            await page.keyboard.press("Escape")
        except Exception:
            log.warning("não consegui ler as opções de duração", exc_info=True)
            return []
        # Sem vazios e sem repetidos, preservando a ordem do site: ela é a do
        # menor para o maior prazo, e reordenar aqui só confundiria.
        vistas: list[str] = []
        for t in achadas:
            if t and t not in vistas:
                vistas.append(t)
        return vistas

    async def _boost(self, page: Page, connects: int) -> None:
        """O lance do leilão de posição. Só toca no campo se você pediu.

        Zero não é "digite zero": é não encostar. A Upwork só cobra o lance se
        você ficar entre os 4 primeiros, mas um zero digitado num campo que
        estava vazio é uma diferença sem motivo.
        """
        if connects <= 0:
            return
        campo = await first_match(page, self.sel.chain("proposal", "boost_input"))
        if campo is None:
            log.warning("campo de boost não encontrado — lance não aplicado")
            await bus.log(
                "Não achei o campo de boost no formulário. A proposta vai sem "
                "impulsionamento.",
                level="warn",
            )
            return
        await humanize.human_type(campo, str(connects))

    async def abrir_portfolios(self, page: Page) -> bool:
        """Abre a seleção de portfólios ("Profile highlights") e para ali.

        O app vai até onde sabe ir e entrega o resto. O seletor de projetos abre
        num modal que NÃO existe no DOM antes do clique — `role="dialog"` não
        aparece uma vez sequer na captura do formulário —, então escolher os
        projetos por código exigiria seletores escritos de memória. Foi assim
        que o parser da listagem nasceu contra a página errada e devolveu HTTP
        200 com zero projetos por dois dias.

        O que dá para afirmar da captura é a SEÇÃO e o cartão. Clicar nele é
        seguro e é útil: na conferência você já revisa o formulário de qualquer
        jeito, e a única parte que o app não preenche fica aberta na sua frente
        em vez de escondida atrás de um clique que você pode esquecer.

        Só clica se o cartão estiver `active` — `inactive` significa que a conta
        não tem nada daquele tipo, e abrir um seletor vazio seria ruído.
        """
        cartao = await first_match(
            page, self.sel.chain("proposal", "highlights_portfolio_card")
        )
        if cartao is None:
            log.info("seção de portfólios não encontrada no formulário")
            return False

        marca = self.sel.get("proposal", "highlights_active_class", default="active")
        try:
            classes = (await cartao.get_attribute("class")) or ""
            if marca not in classes.split():
                log.info("cartão de portfólios inativo — nada a escolher")
                return False
            await humanize.human_click(cartao)
        except Exception:
            log.warning("não consegui abrir a seleção de portfólios", exc_info=True)
            return False
        return True

    # ------------------------------------------------------------------
    # Portfólios ("Profile highlights")
    # ------------------------------------------------------------------
    #
    # A Upwork chama de "highlights" e limita a QUATRO por proposta. Ao
    # contrário da Workana, não há índice posicional: o identificador é o
    # TÍTULO do projeto, que é o que você vê na tela e o que não muda quando a
    # ordem do perfil muda.

    async def _abrir_modal_de_portfolios(self, page: Page) -> Locator | None:
        """Clica no cartão e ESPERA o modal. Devolve o painel do Portfolio.

        A espera não é zelo: o modal é um componente Vue que não existe no DOM
        antes do clique e leva um instante para montar. A primeira versão disto
        chamava `first_match` na linha seguinte ao clique, e ele devolvia `None`
        toda vez — a seleção de portfólios simplesmente não acontecia.

        O teste contra a fixture não pegava porque ela é o modal JÁ ABERTO:
        carregá-la direto pula justamente o passo que falhava. É o limite de
        testar contra HTML estático, e a razão de o "Conferir no site" existir.
        """
        if not await self.abrir_portfolios(page):
            return None

        modal = None
        for css in self.sel.chain("proposal", "highlights_modal"):
            alvo = page.locator(css)
            try:
                await alvo.first.wait_for(state="visible", timeout=ESPERA_MODAL_ABRIR_MS)
                modal = alvo.first
                break
            except Exception:
                continue
        if modal is None:
            log.info("o modal de highlights não abriu")
            return None

        # A aba Portfolio já vem ativa na captura, mas clicar é barato e
        # protege do dia em que a Upwork mudar a aba padrão — o sintoma seria
        # ler zero projetos sem erro nenhum.
        aba = await first_match(
            modal, self.sel.chain("proposal", "highlights_tab_portfolio")
        )
        if aba is not None:
            try:
                await humanize.human_click(aba)
            except Exception:
                log.debug("não consegui clicar na aba Portfolio", exc_info=True)

        # E espera o painel: trocar de aba também é render assíncrono.
        painel = None
        for css in self.sel.chain("proposal", "highlights_panel"):
            alvo = modal.locator(css)
            try:
                await alvo.first.wait_for(state="visible", timeout=ESPERA_PAINEL_MS)
                painel = alvo.first
                break
            except Exception:
                continue
        if painel is None:
            log.info("painel de portfólios não encontrado no modal")
        return painel

    def _itens_do_painel(self, painel: Locator) -> Locator:
        return painel.locator(self.sel.get("proposal", "highlights_item_title", default="h5"))

    async def _botao_do_item(self, painel: Locator, i: int) -> Locator | None:
        """O botão "Select highlight" DESTE item.

        Sobe do título até o ancestral que contém um botão, em vez de parear
        índices: são DOIS botões por item (um mobile, um desktop), e o
        pareamento posicional escolheria o do item seguinte. Medido na captura:
        6 títulos, 12 botões, 1 botão por ancestral.
        """
        subida = self.sel.get(
            "proposal",
            "highlights_item_ancestor",
            default="xpath=ancestor::div[.//button[contains(@class,'item-add')]][1]",
        )
        css = self.sel.get("proposal", "highlights_item_button", default=".item-add")
        try:
            item = self._itens_do_painel(painel).nth(i).locator(subida)
            if await item.count() == 0:
                return None
            botoes = item.first.locator(css)
            # O visível, quando houver: a variante mobile fica escondida por
            # media query, e clicar nela trava esperando uma visibilidade que
            # nunca vem.
            visivel = botoes.locator("visible=true")
            if await visivel.count() > 0:
                return visivel.first
            return botoes.first
        except Exception:
            log.debug("não achei o botão do item %s", i, exc_info=True)
            return None

    async def list_portfolios(self, profile_url: str = "") -> list[tuple[str, str]]:
        """Os projetos de portfólio, lidos do SEU PERFIL.

        Não do formulário de proposta, como na Workana. Lá os portfólios só
        existem dentro do formulário; aqui eles moram no perfil — e a diferença
        deixou de ser estética em 09/09/2026, quando a sincronização parou de
        funcionar: a Upwork RECUSA abrir o formulário se o saldo não cobre a
        vaga, e mostra um modal "Buy Connects" no lugar. Ler portfólios passava
        a depender de ter connects para uma operação que não gasta nenhum.

        O parâmetro é uma URL a abrir, como na Workana — só que lá é a de um
        projeto (o formulário) e aqui é a do perfil. Quem sabe qual é cada uma é
        a rota, que lê o ajuste; o adapter não tem sessão de banco.

        PAGINADO: a prateleira mostra três por vez. Ler só a primeira página
        devolveria metade da lista, e a metade que falta sumiria sem erro.

        Devolve [(ref, título), ...] com ref == título: a Upwork não expõe id
        estável por projeto, e o título é melhor que um índice de qualquer forma
        — é o que você vê, e não muda quando o perfil é reordenado.
        """
        if not profile_url:
            raise RuntimeError(
                "não sei qual é o seu perfil na Upwork. Preencha "
                "`upwork_profile_url` nos Ajustes."
            )

        async with browser.session("sincronizar portfólios", platform=self.name) as page:
            item_css = self.sel.chain("profile", "portfolio_item")[0]
            await self._goto(page, profile_url, alvo=item_css)
            await humanize.dwell(page)

            titulo_css = self.sel.get("profile", "portfolio_title", default="a")
            teto = int(self.sel.get("profile", "max_pages", default=10) or 10)

            vistos: list[str] = []
            for _ in range(teto):
                antes = len(vistos)
                itens = page.locator(item_css)
                for i in range(await itens.count()):
                    try:
                        alvo = itens.nth(i).locator(titulo_css).last
                        nome = parsing.clean(await alvo.inner_text(timeout=1500))
                    except Exception:
                        continue
                    if nome and nome not in vistos:
                        vistos.append(nome)

                # Para quando a página não trouxe NADA novo, e não só quando o
                # botão some: um "next" que continua clicável na última página
                # (ou que volta para a primeira) viraria laço infinito.
                if len(vistos) == antes:
                    break

                proximo = await first_match(page, self.sel.chain("profile", "next_page"))
                if proximo is None:
                    break
                try:
                    if await proximo.is_disabled():
                        break
                    await humanize.human_click(proximo)
                    await page.wait_for_timeout(1200)
                except Exception:
                    log.debug("não consegui paginar o portfólio", exc_info=True)
                    break

            log.info("%d portfólios lidos do perfil da Upwork", len(vistos))
            return [(nome, nome) for nome in vistos]

    async def _selecionar_portfolios(self, page: Page, refs: list[str]) -> int:
        """Marca os portfólios pedidos e confirma. Devolve quantos entraram.

        O teto de QUATRO é da Upwork ("Please select up to four highlights"), e
        respeitá-lo aqui é o que evita o quinto clique cair num botão
        desabilitado e o modal ficar aberto por cima do formulário — que
        apareceria depois como "o formulário continuou na tela", sem dizer por
        quê.
        """
        if not refs:
            return 0

        painel = await self._abrir_modal_de_portfolios(page)
        if painel is None:
            await bus.log(
                "Não consegui abrir a seleção de portfólios da Upwork. A "
                "proposta vai sem eles — confira antes de enviar.",
                level="warn",
            )
            return 0

        teto = int(self.sel.get("proposal", "highlights_max", default=4) or 4)
        queridos = [parsing.fold(r) for r in refs[:teto]]
        if len(refs) > teto:
            await bus.log(
                f"A Upwork aceita no máximo {teto} portfólios por proposta; "
                f"os {len(refs) - teto} últimos ficaram de fora.",
                level="warn",
            )

        titulos = self._itens_do_painel(painel)
        marcados = 0
        for i in range(await titulos.count()):
            try:
                nome = parsing.fold(await titulos.nth(i).inner_text(timeout=1500))
            except Exception:
                continue
            if nome not in queridos:
                continue
            botao = await self._botao_do_item(painel, i)
            if botao is None:
                continue
            try:
                await humanize.human_click(botao)
                marcados += 1
            except Exception:
                log.warning("não consegui marcar o portfólio %r", nome, exc_info=True)

        confirmar = await self._primeiro_visivel(
            page, self.sel.chain("proposal", "highlights_confirm")
        )
        if confirmar is None:
            log.warning("botão de confirmar os highlights não encontrado")
            await bus.log(
                "Não achei o botão de confirmar os portfólios. Eles ficaram "
                "marcados mas não aplicados — confira antes de enviar.",
                level="warn",
            )
            return marcados

        await self._clicar_quando_habilitar(confirmar, rotulo="confirmar os portfólios")

        # VERIFICA em vez de supor: o modal fechar É o sinal de que o
        # "Add to highlights" pegou.
        #
        # Duas hipóteses minhas sobre por que ele não pegava já falharam
        # (09/09/2026), e a lição é que o clique por coordenada não tem como
        # dizer se acertou. Em vez de uma terceira hipótese, o código passou a
        # olhar o resultado — e a tentar de novo com o clique comum do
        # Playwright, que reclama quando algo intercepta o ponteiro.
        if not await self._modal_fechou(page):
            log.info("o modal continuou aberto; tentando o clique direto")
            de_novo = await self._primeiro_visivel(
                page, self.sel.chain("proposal", "highlights_confirm")
            )
            if de_novo is not None:
                await self._clicar_de_verdade(de_novo, rotulo="Add to highlights")

        if not await self._modal_fechou(page):
            await bus.log(
                "Não consegui aplicar os portfólios: o 'Add to highlights' não "
                "respondeu. Eles ficaram marcados mas NÃO aplicados — confira "
                "antes de enviar.",
                level="warn",
            )

        if marcados < len(queridos):
            faltaram = len(queridos) - marcados
            await bus.log(
                f"{faltaram} portfólio(s) não foram achados no perfil da Upwork. "
                "Sincronize os portfólios nos Ajustes.",
                level="warn",
            )
        return marcados

    async def _custo_no_botao(self, page: Page) -> int:
        """Os connects REAIS desta proposta, lidos do botão de enviar.

        Varia por vaga — 9 na que medimos, contra 1 fixo na Workana. Fixar um
        número aqui tornaria qualquer orçamento de connects uma ficção.
        """
        padrao = self.sel.get("proposal", "submit_connects_pattern", default="")
        botao = await first_match(page, self.sel.chain("proposal", "submit"))
        if botao is None or not padrao:
            return 0
        try:
            achado = re.search(padrao, parsing.fold(await botao.inner_text()))
        except Exception:
            return 0
        return int(achado.group(1)) if achado else 0

    async def _submit(self, page: Page, draft: ProposalDraft) -> ProposalResult:
        """O clique final — e o último portão antes de gastar connects."""
        botao = await first_match(page, self.sel.chain("proposal", "submit"))
        if botao is None:
            await self._check_challenge(page)
            return ProposalResult(ok=False, message="botão de envio não encontrado")

        # Lido ANTES do clique: depois do envio o botão some, e com ele o
        # número. É também o único momento em que o custo REAL desta vaga é
        # conhecido — ele varia de 2 a 16 conforme o orçamento do projeto.
        custo = await self._custo_no_botao(page)

        if draft.max_connects > 0 and custo > draft.max_connects:
            await bus.log(
                f"Esta vaga custa {custo} connects e só sobraram "
                f"{draft.max_connects} no orçamento de hoje. A proposta espera.",
                level="warn",
            )
            return ProposalResult(
                ok=False,
                message=(
                    f"custa {custo} connects e o orçamento do dia só tem "
                    f"{draft.max_connects} — a proposta continua na fila para amanhã"
                ),
            )

        url_antes = page.url

        await humanize.human_click(botao)

        # A Upwork interpõe um modal em projetos por preço fechado. Sem passar
        # por ele o envio ficava PRESO: o modal cobre o formulário, o botão de
        # enviar continua no DOM e a URL não muda, então a confirmação
        # comportamental dava negativa e o app dizia "o formulário continuou na
        # tela". Falhava seguro, mas nunca enviava.
        await self._passar_pela_confirmacao(page)

        if await self._saiu_do_formulario(page, url_antes):
            return ProposalResult(
                ok=True, message="proposta enviada", connects_spent=custo
            )

        # O formulário continua na tela. Antes de culpar o preenchimento, checa
        # o bloqueio: um desafio no envio produz exatamente este sintoma, e a
        # leitura errada mandaria a fila seguir para a próxima e bater na mesma
        # parede.
        await self._check_challenge(page)
        return ProposalResult(
            ok=False,
            message=(
                "o formulário continuou na tela após enviar — pode ter faltado "
                "um campo obrigatório (duração?) ou os connects não bastaram. "
                "Confira no site."
            ),
        )

    async def _passar_pela_confirmacao(self, page: Page) -> bool:
        """O modal "3 things you need to know", dos projetos por preço fechado.

        Marca "Yes, I understand." e clica em "Continue to submit". O botão
        nasce `disabled` e só habilita depois do checkbox — clicar nele primeiro
        não faz nada e deixa o modal aberto.

        OPCIONAL de propósito: vagas por hora não têm este modal, e esperar por
        ele ali travaria o envio por um tempo que não paga nada. Se não
        aparecer em poucos segundos, segue em frente e deixa a confirmação
        comportamental julgar.

        Concordar aqui não é uma decisão que o app toma por você: o texto
        descreve como a Upwork trata projetos de preço fechado, e é a mesma
        caixa que você marcaria à mão. O que o app NUNCA decide é o valor.
        """
        dialogo = None
        for css in self.sel.chain("proposal", "confirm_dialog"):
            alvo = page.locator(css)
            try:
                await alvo.first.wait_for(state="visible", timeout=ESPERA_CONFIRMACAO_MS)
                dialogo = alvo.first
                break
            except Exception:
                continue
        if dialogo is None:
            return False

        log.info("modal de confirmação de preço fechado apareceu")
        caixa = await first_match(dialogo, self.sel.chain("proposal", "confirm_checkbox"))
        if caixa is not None:
            try:
                await humanize.human_click(caixa)
            except Exception:
                log.warning("não consegui marcar o 'Yes, I understand'", exc_info=True)

        # CONFERE que marcou antes de tentar continuar: o botão só habilita
        # depois, e um clique num botão desabilitado é indistinguível de um
        # clique que não pegou.
        marcado = self.sel.get("proposal", "confirm_checkbox_input", default="")
        if marcado and caixa is not None:
            try:
                if not await dialogo.locator(marcado).first.is_checked():
                    await humanize.human_click(caixa)
            except Exception:
                log.debug("não consegui confirmar o checkbox", exc_info=True)

        # VISÍVEL, não o primeiro do DOM: este rodapé tem as mesmas duas
        # variantes por media query do modal de portfólios.
        continuar = await self._primeiro_visivel(
            page, self.sel.chain("proposal", "confirm_continue")
        )
        if continuar is None:
            await bus.log(
                "A Upwork pediu uma confirmação que o app não reconheceu. "
                "Termine o envio à mão e marque 'Já enviei'.",
                level="warn",
            )
            return False

        # Mesmo caso dos portfólios: "Continue to submit" nasce `disabled` e só
        # habilita depois do checkbox. Sem esperar, o clique por coordenada
        # acerta o pixel de um botão desabilitado e não faz nada — em silêncio.
        if not await self._clicar_quando_habilitar(
            continuar, rotulo="Continue to submit"
        ):
            await bus.log(
                "A Upwork não habilitou o 'Continue to submit'. Termine o envio "
                "à mão e marque 'Já enviei'.",
                level="warn",
            )
            return False
        return True

    async def _saiu_do_formulario(self, page: Page, url_antes: str) -> bool:
        """COMO SABER QUE DEU CERTO.

        Comportamental, no mesmo espírito da Workana: ao enviar, a Upwork sai do
        formulário. Um marcador de confirmação seria mais bonito e daria
        falso-negativo — a proposta VAI, o app diz que falhou, e você reenvia
        gastando outros 9 connects no mesmo cliente.
        """
        try:
            await page.wait_for_function(
                """(urlAntes) => {
                    const saiuDoApply = !location.href.includes('/apply');
                    const urlMudou = location.href !== urlAntes;
                    const semBotao = ![...document.querySelectorAll('button')]
                        .some(b => /send for/i.test(b.textContent || ''));
                    return saiuDoApply || urlMudou || semBotao;
                }""",
                arg=url_antes,
                timeout=25_000,
            )
            return True
        except Exception:
            return False

    async def dismiss(self, lead_url: str) -> None:
        """Dispensa é local: a Upwork tem "not interested", mas usá-lo ensina o
        algoritmo dela sobre nós sem nos dar nada em troca."""
        return None
