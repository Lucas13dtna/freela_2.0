"""Adapter do Contra.

O Contra mudou desde o v1, e a mudança que manda no desenho é esta: o feed de
vagas é montado NO NAVEGADOR, por GraphQL. O HTML que o site serve para /jobs é
a página de log-in (mesmo com sessão ativa), e os cards que aparecem depois são
`div[role=button]` sem link e sem id — abrem a vaga em aba nova via JavaScript.
Nenhuma leitura de DOM descobre a URL de uma vaga.

Daí as três fontes, uma por operação:

* **Busca** — a resposta da consulta `JobFeed_jobFeedPaginationQuery`, que o
  PRÓPRIO SITE dispara ao abrir o feed. O app abre a página como uma pessoa
  abriria e escuta o que chegou; não chama API nenhuma por conta própria. Traz
  150 vagas de uma vez, com id, slug, orçamento tipado e se você já se
  candidatou.
* **Briefing** — o JSON do Vike (`script#vike_pageContext`) da página da vaga,
  que traz o registro Relay inteiro: blocos da descrição, prazo, cliente.
* **Envio** — a interface de sempre (Apply → mensagem → projetos → Submit), com
  o sucesso provado pela resposta da `ApplyToJobModalApplyMutation`
  (`visitorHasApplied: true`). Não pela tela: depois de enviar, o Contra mostra
  uma notificação e VOLTA para o feed, e "o formulário sumiu" não distingue
  sucesso de uma navegação qualquer.

O que o Contra NÃO tem, e por isso não aparece aqui: valor da proposta (a
candidatura é só a mensagem), custo por candidatura, perguntas de triagem.
"""

from __future__ import annotations

import json
import logging
import re
from datetime import datetime
from typing import Any

from patchright.async_api import Locator, Page
from patchright.async_api import TimeoutError as PlaywrightTimeout

from freela.api.events import bus
from freela.browser import browser
from freela.platforms import parsing
from freela.platforms.base import (
    AccountInfo,
    LeadDetail,
    LeadRaw,
    ProposalDraft,
    ProposalResult,
    SearchFilters,
)
from freela.platforms.browser_base import BrowserPlatform, first_match, text_of
from freela.platforms.discovery import SourceHealth
from freela.services import humanize

log = logging.getLogger("freela.contra")

#: Quanto esperar a resposta do feed depois de abrir a página. A lista chega
#: em uma consulta de ~240 KB, disparada só depois de a página hidratar.
ESPERA_FEED_MS = 30_000
#: Quanto esperar a sessão se revelar. O HTML servido é sempre o de log-in, e
#: só o JavaScript diz se há sessão — um veredito antes disso é chute.
ESPERA_SESSAO_MS = 20_000
ESPERA_DIALOGO_MS = 15_000
ESPERA_PROJETOS_MS = 10_000
#: O editor da mensagem, DEPOIS de o diálogo aparecer. Generoso: na primeira
#: candidatura da sessão o BlockNote ainda está sendo baixado (ver
#: `_esperar_editor`), e esperar custa segundos; falhar custa a proposta.
ESPERA_EDITOR_MS = 20_000
#: O envio: da resposta da mutação, não da tela.
ESPERA_ENVIO_MS = 30_000

#: "USD:300.00000000" — moeda e valor, como o Contra serializa dinheiro.
_DINHEIRO_RE = re.compile(r"^([A-Z]{3}):([\d.]+)$")
#: "2/3 selected".
_CONTADOR_RE = re.compile(r"(\d+)\s*/\s*(\d+)")

_INTERVALOS = {"DAY": "day", "WEEK": "week", "MONTH": "month", "YEAR": "year"}

#: Sufixo do texto do orçamento por tipo. Preço fixo não leva nenhum.
_PERIODICIDADE = {
    "HourlyRateJobBudget": " / hr",
    "WeeklyRateJobBudget": " / wk",
    "MonthlyRateJobBudget": " / mo",
}


# ----------------------------------------------------------------------
# Funções PURAS sobre o JSON — testáveis sem navegador
# ----------------------------------------------------------------------


def parse_money(valor: str | None) -> tuple[str, float | None]:
    """'USD:300.00000000' -> ('USD', 300.0). Formato fora do padrão -> ('', None)."""
    casou = _DINHEIRO_RE.match((valor or "").strip())
    if not casou:
        return "", None
    return casou.group(1), float(casou.group(2))


def _iso_para_local(valor: str | None) -> datetime | None:
    """ISO em UTC -> hora local SEM fuso, que é como o banco guarda datas."""
    if not valor:
        return None
    try:
        dt = datetime.fromisoformat(valor.replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt.astimezone().replace(tzinfo=None) if dt.tzinfo else dt


def _nomes(conexao: dict | None) -> list[str]:
    """`{"edges": [{"node": {"name": ...}}]}` -> nomes, na ordem."""
    arestas = (conexao or {}).get("edges") or []
    return [
        a["node"]["name"]
        for a in arestas
        if isinstance(a, dict) and (a.get("node") or {}).get("name")
    ]


def _simbolo(moeda: str) -> str:
    return {"USD": "$", "EUR": "€", "BRL": "R$"}.get(moeda, f"{moeda} ")


def _formatar(valor: float) -> str:
    return f"{valor:,.0f}" if valor == int(valor) else f"{valor:,.2f}"


def parse_budget(budget: dict | None) -> dict[str, Any]:
    """O orçamento tipado do Contra -> os campos de `LeadRaw`.

    Quatro tipos no feed capturado em 24/09/2026 (150 vagas): 77
    `FixedPriceJobBudget`, 42 `HourlyRateJobBudget`, 29 `MonthlyRateJobBudget`,
    2 `WeeklyRateJobBudget`.

    Só o POR HORA liga `budget_hourly`. Mensal e semanal NÃO: o caminho de
    hora compara o anúncio com as suas taxas horárias, e "$2,500 - $3,000 por
    mês" viraria US$ 2.500 por hora. Eles guardam os valores (que para pontuar
    são um sinal honesto de tamanho — é trabalho recorrente) e dizem a
    periodicidade no texto. A candidatura do Contra não leva valor, então
    nenhum desses números vira preço proposto.

    Um tipo novo não derruba a vaga: vira texto cru e valores vazios, que o
    scoring já trata como "sem orçamento".
    """
    campos: dict[str, Any] = {
        "budget_raw": "",
        "budget_min": None,
        "budget_max": None,
        "budget_hourly": False,
        "currency": "",
    }
    if not budget:
        return campos

    tipo = budget.get("__typename", "")
    moeda_min, minimo = parse_money(budget.get("feeMin"))
    moeda_max, maximo = parse_money(budget.get("feeMax"))
    moeda = moeda_min or moeda_max
    por_hora = tipo == "HourlyRateJobBudget"

    if minimo is None and maximo is None:
        campos["budget_raw"] = tipo
        return campos

    s = _simbolo(moeda)
    if minimo is not None and maximo is not None and minimo != maximo:
        texto = f"{s}{_formatar(minimo)} - {s}{_formatar(maximo)}"
    else:
        texto = f"{s}{_formatar(maximo if maximo is not None else minimo)}"
    texto += _PERIODICIDADE.get(tipo, "")
    horas = budget.get("estimatedHours")
    if por_hora and horas:
        texto += f" · ~{horas}h"

    campos.update(
        budget_raw=texto,
        budget_min=minimo,
        budget_max=maximo,
        budget_hourly=por_hora,
        currency=moeda,
    )
    return campos


def job_url(base_url: str, slug: str, job_path: str = "/opportunity/") -> str:
    return f"{base_url.rstrip('/')}{job_path}{slug}"


def parse_feed(payload: dict, base_url: str, job_path: str = "/opportunity/") -> list[LeadRaw]:
    """A resposta de `JobFeed_jobFeedPaginationQuery` -> leads.

    Pula anúncio (entrada sem `job`) e vaga que você dispensou. Uma entrada
    estranha é perdida sozinha, com log — nunca a resposta inteira.
    """
    feed = ((payload or {}).get("data") or {}).get("jobFeed")
    if feed is None:
        erros = (payload or {}).get("errors")
        raise RuntimeError(f"o feed do Contra veio sem dados: {erros or payload!r}"[:300])

    leads: list[LeadRaw] = []
    for i, aresta in enumerate(feed.get("edges") or []):
        entrada = (aresta or {}).get("node") or {}
        job = entrada.get("job")
        if not job or entrada.get("visitorDidDismiss"):
            continue
        try:
            leads.append(_lead_do_job(entrada, job, base_url, job_path))
        except Exception as exc:
            log.warning("entrada %d do feed do Contra não parseou: %s", i, exc)
    return leads


def _lead_do_job(entrada: dict, job: dict, base_url: str, job_path: str) -> LeadRaw:
    slug = job["slug"]
    organizacao = job.get("organization") or {}
    # Quem contrata como pessoa física vem em `owner.userProfile`, com o nome
    # partido (e às vezes com espaço sobrando: "Nidex " + "Design").
    perfil = (job.get("owner") or {}).get("userProfile") or {}
    pessoa = parsing.clean(f"{perfil.get('firstName') or ''} {perfil.get('lastName') or ''}")
    postagem = job.get("jobPosting") or {}
    return LeadRaw(
        # O id Relay da VAGA (`["Job", 97727]` em base64). Estável, e é o mesmo
        # que a página da vaga e a mutação de dispensar usam.
        external_id=job["id"],
        title=parsing.clean(job.get("title") or ""),
        url=job_url(base_url, slug, job_path),
        author=parsing.clean(organizacao.get("name") or "") or pessoa,
        # A lista não traz o briefing. Ele vem sob demanda da página da vaga,
        # como nas outras plataformas (`ensure_full_description`).
        description="",
        # A data que o card mostra ("19m") é a da APROVAÇÃO da vaga, não a da
        # criação: medido na captura, `approvedAt` bate com o card e
        # `createdAt` fica 8 minutos antes.
        posted_at=_iso_para_local(postagem.get("approvedAt") or job.get("createdAt")),
        skills=_nomes(job.get("roles")) + _nomes(job.get("tools")),
        already_applied=bool(entrada.get("visitorDidApply")),
        **parse_budget(job.get("budget")),
    )


def blocknote_to_text(blocos: list | None) -> str:
    """Os blocos do editor BlockNote -> texto legível, preservando a estrutura.

    Lista vira "• item", lista numerada vira "1. item", filhos vêm indentados.
    É o que a IA e o card precisam: o briefing, não o markup.
    """
    linhas: list[str] = []

    def inline(conteudo) -> str:
        if isinstance(conteudo, str):
            return conteudo
        if not isinstance(conteudo, list):
            return ""
        partes = []
        for item in conteudo:
            if not isinstance(item, dict):
                continue
            if "text" in item:
                partes.append(item["text"])
            elif "content" in item:  # link: {"type": "link", "content": [...]}
                partes.append(inline(item["content"]))
        return "".join(partes)

    def visitar(lista, nivel: int) -> None:
        numero = 0
        for bloco in lista or []:
            if not isinstance(bloco, dict):
                continue
            tipo = bloco.get("type", "")
            texto = inline(bloco.get("content")).strip()
            numero = numero + 1 if tipo == "numberedListItem" else 0
            prefixo = {"bulletListItem": "• ", "checkListItem": "☐ "}.get(tipo, "")
            if tipo == "numberedListItem":
                prefixo = f"{numero}. "
            if texto:
                linhas.append("  " * nivel + prefixo + texto)
            visitar(bloco.get("children"), nivel + 1)

    visitar(blocos, 0)
    return "\n".join(linhas).strip()


def _registros(contexto: dict) -> dict:
    return ((contexto or {}).get("publicAppConfiguration") or {}).get("relayRecordMap") or {}


def _resolver(registros: dict, valor):
    """Segue um `{"__ref": id}` do Relay até o registro."""
    if isinstance(valor, dict) and "__ref" in valor:
        return registros.get(valor["__ref"]) or {}
    return valor or {}


def parse_job_page(contexto: dict) -> tuple[LeadDetail, dict]:
    """O JSON do Vike da página da vaga -> (detalhe, fatos para o envio).

    Os fatos para o envio são o que decide se vale abrir o formulário: se a
    vaga ainda aceita candidatura e se você já está entre os candidatos.
    """
    registros = _registros(contexto)
    job = next(
        (r for r in registros.values() if r.get("__typename") == "Job" and r.get("title")),
        None,
    )
    if job is None:
        raise ValueError("a página da vaga não trouxe o registro do Job")

    organizacao = _resolver(registros, job.get("organization"))
    postagem = _resolver(registros, job.get("jobPosting"))
    duracao = _resolver(registros, job.get("duration"))

    extra: dict[str, str] = {}
    if duracao.get("amount") and duracao.get("interval"):
        unidade = _INTERVALOS.get(duracao["interval"], duracao["interval"].lower())
        n = duracao["amount"]
        extra["duration"] = f"{n} {unidade}{'s' if n != 1 else ''}"
    if organizacao.get("name"):
        extra["client"] = organizacao["name"]

    detalhe = LeadDetail(
        description=blocknote_to_text(job.get("blocknoteDescription")),
        client_verified=bool(organizacao.get("isVerified")),
        extra=extra,
    )
    fatos = {
        "can_apply": bool(job.get("visitorCanApply")),
        "already_applied": bool(
            job.get("visitorJobCandidate") or postagem.get("visitorApplication")
        ),
        "status": job.get("status") or "",
    }
    return detalhe, fatos


def parse_apply_response(payload: dict) -> ProposalResult:
    """A resposta da mutação de candidatura -> resultado. É A prova de envio."""
    dados = ((payload or {}).get("data") or {}).get("applyForJobPosting") or {}
    if ((dados.get("jobPosting") or {}).get("visitorHasApplied")) is True:
        return ProposalResult(ok=True, message="candidatura enviada")
    erros = (payload or {}).get("errors") or []
    motivo = "; ".join(
        str(e.get("message") or e) for e in erros if isinstance(e, dict)
    ) or "o Contra não confirmou a candidatura"
    return ProposalResult(ok=False, message=f"o Contra recusou: {motivo}"[:400])


def _normalizar(texto: str) -> str:
    return re.sub(r"\s+", " ", texto or "").strip()


# ----------------------------------------------------------------------
# O adapter
# ----------------------------------------------------------------------


class ContraAdapter(BrowserPlatform):
    """O Contra: busca pela rede do próprio feed, envio pela interface."""

    name = "contra"
    display_name = "Contra"

    # --- Metadados de LeadSource ---
    source_name = "contra:scraping"
    platform = "contra"
    uses_browser = True
    #: 10 min, como a Upwork. O feed traz 150 vagas numa resposta: varrer mais
    #: vezes não traz mais nada, só mais visitas registradas.
    min_poll_seconds = 600
    #: Uma página: a consulta já vem com `first: 150`, mais novas primeiro.
    max_search_pages = 1

    # ------------------------------------------------------------------
    # Busca
    # ------------------------------------------------------------------

    def search_url(self, filters: SearchFilters) -> str:
        urls = self.sel.get("search_urls")
        return urls.get(filters.category, urls["default"])

    async def search(self, filters: SearchFilters) -> list[LeadRaw]:
        abrir = browser.try_session_pages if filters.impatient else browser.session_pages
        async with abrir(1, "busca no Contra", platform=self.name) as pages:
            return await self._search_page(pages[0], filters)

    def _e_do_feed(self, response) -> bool:
        op = self.sel.get("api", "feed_operation")
        return f"operationName={op}" in response.url and response.request.method == "POST"

    async def _search_page(self, page: Page, filters: SearchFilters) -> list[LeadRaw]:
        """Abre o feed e LÊ A RESPOSTA que o próprio site recebeu.

        O ouvinte é armado ANTES da navegação: a consulta sai durante a
        hidratação, e um ouvinte armado depois do `goto` perderia a corrida.
        """
        try:
            async with page.expect_response(self._e_do_feed, timeout=ESPERA_FEED_MS) as info:
                await self._goto(page, self.search_url(filters))
            resposta = await info.value
        except PlaywrightTimeout:
            # A consulta não saiu. Descobrir POR QUÊ antes de reportar: sessão
            # caída, desafio e página que mudou pedem tratamentos opostos.
            await self._sem_feed(page)
            raise RuntimeError(
                "a lista de vagas do Contra não chegou pela rede em "
                f"{ESPERA_FEED_MS // 1000}s"
            ) from None

        await self._check_challenge(page, resposta)
        payload = await resposta.json()
        leads = parse_feed(
            payload, self.sel.get("meta", "base_url"), self.sel.get("api", "job_path")
        )

        # Uma pessoa olha a lista antes de sair dela. Disfarce, não coleta:
        # os dados já vieram inteiros.
        await humanize.human_scroll(page)
        await self._conferir_coerencia(page, leads)
        log.info("%s: %d vagas no feed", self.name, len(leads))
        return leads

    async def _sem_feed(self, page: Page) -> None:
        """A consulta do feed não chegou. Levanta a exceção que explica o porquê,
        quando há uma mais específica que "não chegou"."""
        await self._check_challenge(page)
        if not await self._sessao_ativa(page, timeout_ms=3000):
            raise self._not_logged_in()
        await bus.log(
            "O Contra abriu logado, mas a lista de vagas não chegou pela rede. "
            "O site pode ter mudado o nome da consulta "
            f"({self.sel.get('api', 'feed_operation')}).",
            level="warn",
        )

    async def _conferir_coerencia(self, page: Page, leads: list[LeadRaw]) -> None:
        """Zero vagas da rede com cards NA TELA é parser quebrado, não feed vazio."""
        if leads:
            return
        try:
            cards = await page.locator(self.sel.get("listing", "card")).count()
        except Exception:
            return
        if cards:
            raise RuntimeError(
                f"o Contra mostrou {cards} vagas na tela, mas a resposta da rede "
                "não rendeu nenhuma — o formato da consulta mudou"
            )

    async def _sessao_ativa(self, page: Page, timeout_ms: int = ESPERA_SESSAO_MS) -> bool:
        """Espera a página HIDRATAR e diz se há sessão.

        O marcador de LOGADO primeiro, com espera: o HTML servido é sempre a
        página de log-in, então o marcador de deslogado está presente nos
        primeiros instantes mesmo com sessão válida.
        """
        try:
            await page.wait_for_selector(
                self.sel.get("meta", "logged_in_marker"), timeout=timeout_ms, state="attached"
            )
            return True
        except Exception:
            pass
        return await page.locator(self.sel.get("meta", "logged_out_marker")).count() == 0

    async def _assert_logged_in(self, page: Page) -> None:
        """Como a base, mas o marcador positivo vence: ver `_sessao_ativa`."""
        if await page.locator(self.sel.get("meta", "logged_in_marker")).count() > 0:
            return
        await super()._assert_logged_in(page)

    # ------------------------------------------------------------------
    # Detalhe e conta
    # ------------------------------------------------------------------

    async def fetch_detail(self, lead_url: str) -> LeadDetail:
        async with browser.session(f"briefing de {lead_url}", platform=self.name) as page:
            await self._goto(page, lead_url)
            detalhe, _ = await self._ler_pagina_da_vaga(page)
            await humanize.human_scroll(page, passos=2)
            return detalhe

    async def _ler_pagina_da_vaga(self, page: Page) -> tuple[LeadDetail, dict]:
        """O JSON do Vike; o texto renderizado se o JSON faltar."""
        try:
            bruto = await page.locator(self.sel.get("detail", "page_context")).first.text_content(
                timeout=5000
            )
            return parse_job_page(json.loads(bruto or "{}"))
        except Exception as exc:
            log.warning("JSON da vaga do Contra ilegível (%s); lendo o texto", exc)
        await self._assert_logged_in(page)
        descricao = await text_of(page, self.sel.chain("detail", "description"))
        return LeadDetail(description=descricao), {}

    async def account_info(self) -> AccountInfo:
        """Nada a informar: candidatar-se no Contra não consome saldo."""
        return AccountInfo()

    async def is_logged_in(self) -> bool:
        """Para a rota de checagem de login. Ver `_sessao_ativa`."""
        async with browser.session("checagem de login do Contra", platform=self.name) as page:
            await self._goto(page, self.search_url(SearchFilters()))
            return await self._sessao_ativa(page)

    async def healthcheck(self) -> SourceHealth:
        try:
            logado = await self.is_logged_in()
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

    async def send_proposal(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche e envia, numa sessão só."""
        async with browser.session(
            f"candidatura para {draft.lead_url}", platform=self.name
        ) as page:
            recusa = await self._preencher(page, draft)
            if recusa is not None:
                return recusa
            return await self._submit(page)

    async def prepare_in_browser(self, draft: ProposalDraft) -> ProposalResult:
        """Preenche e ENTREGA a janela, sem enviar. `ok=False` de propósito:
        nada foi enviado. Ver `UpworkAdapter.prepare_in_browser`."""
        async with browser.session(
            f"conferência da candidatura para {draft.lead_url}", platform=self.name
        ) as page:
            recusa = await self._preencher(page, draft)
            if recusa is not None:
                return recusa
            await browser.hold_current(f"candidatura para {draft.lead_url}")
        return ProposalResult(
            ok=False,
            message=(
                "Candidatura preenchida no navegador. Confira e clique em "
                "'Submit application' você mesmo; depois marque 'Já enviei' na fila."
            ),
        )

    async def _preencher(self, page: Page, draft: ProposalDraft) -> ProposalResult | None:
        """Abre o formulário e preenche. Devolve uma RECUSA legível, ou `None`."""
        limite = int(self.sel.get("proposal", "message_max_chars", default=1500))
        if len(draft.message) > limite:
            # ANTES de abrir qualquer coisa: o editor corta no limite, e a
            # candidatura iria truncada sem aviso.
            return ProposalResult(
                ok=False,
                message=(
                    f"a mensagem tem {len(draft.message)} caracteres e o Contra "
                    f"aceita {limite}. Encurte e reenfileire."
                ),
            )

        await self._goto(page, draft.lead_url)
        _, fatos = await self._ler_pagina_da_vaga(page)
        if fatos.get("already_applied"):
            return self._ja_candidatado()
        if fatos and not fatos.get("can_apply", True):
            return ProposalResult(
                ok=False, message="o Contra não aceita mais candidaturas nesta vaga"
            )

        # Uma pessoa lê a vaga antes de responder.
        await humanize.human_scroll(page, passos=2)
        recusa = await self._abrir_formulario(page)
        if recusa is not None:
            return recusa

        await self._preencher_campos(page, draft)
        await humanize.pause(1.5, 4.0)
        return None

    def _ja_candidatado(self) -> ProposalResult:
        return ProposalResult(
            ok=False,
            message=(
                "você já se candidatou a esta vaga no Contra. Se foi você, à mão, "
                "marque 'Já enviei' na fila."
            ),
        )

    async def _abrir_formulario(self, page: Page) -> ProposalResult | None:
        botao = await first_match(page, self.sel.chain("detail", "apply_button"))
        if botao is None:
            if await first_match(page, self.sel.chain("detail", "applied_button")):
                return self._ja_candidatado()
            await self._check_challenge(page)
            await self._assert_logged_in(page)
            raise RuntimeError("não achei o botão 'Apply' na página da vaga do Contra")

        await humanize.human_click(botao)
        try:
            await page.locator(self.sel.get("proposal", "dialog")).wait_for(
                state="visible", timeout=ESPERA_DIALOGO_MS
            )
        except Exception:
            await self._check_challenge(page)
            raise RuntimeError("o formulário de candidatura do Contra não abriu") from None
        return None

    async def _preencher_campos(self, page: Page, draft: ProposalDraft) -> None:
        """Só o preenchimento, sem navegar e sem enviar — testável na fixture."""
        editor = await self._esperar_editor(page)
        if editor is None:
            raise RuntimeError(
                "o editor da mensagem não apareceu no formulário do Contra em "
                f"{ESPERA_EDITOR_MS // 1000}s"
            )
        await self._escrever_mensagem(editor, draft.message)

        # O link de calendário vem preenchido do seu perfil: não se mexe.

        # Projetos por ÚLTIMO: a seleção abre por cima do formulário.
        if draft.portfolio_refs:
            await self._selecionar_projetos(page, draft.portfolio_refs)

    async def _esperar_editor(self, page: Page) -> Locator | None:
        """Espera o editor da mensagem ficar VISÍVEL, e não só o diálogo.

        O diálogo "Apply to project" aparece antes do editor: o BlockNote é
        carregado sob demanda, e na PRIMEIRA candidatura da sessão o código
        dele ainda está chegando quando o diálogo já está na tela. Procurar o
        editor uma vez só, sem esperar, falhava quase sempre na primeira
        proposta e nunca na segunda (com o código já em cache) — relatado pelo
        Lucas em 01/10/2026.
        """
        cadeia = self.sel.chain("proposal", "message")
        try:
            await page.locator(", ".join(cadeia)).first.wait_for(
                state="visible", timeout=ESPERA_EDITOR_MS
            )
        except Exception:
            await self._check_challenge(page)
            return None
        return await first_match(page, cadeia)

    async def _escrever_mensagem(self, editor: Locator, mensagem: str) -> None:
        """Escreve no BlockNote parágrafo por parágrafo, e CONFERE.

        Parágrafo por parágrafo porque o editor é ProseMirror: uma quebra de
        linha colada no meio do texto não vira bloco novo, e a candidatura
        chegaria como um parágrafo só. Cada parágrafo é colado inteiro
        (`insert_text`, os eventos reais de entrada) e o Enter é tecla de
        verdade — o que uma pessoa faz colando um texto pronto aos pedaços.

        A conferência é pelo `inner_text`: `input_value()` não existe num
        contenteditable, e o `_confirmar` do `humanize` sairia sem conferir nada.
        """
        await humanize.human_click(editor)
        teclado = editor.page.keyboard
        await teclado.press("Control+A")
        await teclado.press("Delete")

        linhas = mensagem.replace("\r\n", "\n").split("\n")
        for i, linha in enumerate(linhas):
            if linha:
                await teclado.insert_text(linha)
            if i < len(linhas) - 1:
                await teclado.press("Enter")

        escrito = _normalizar(await editor.inner_text())
        if escrito != _normalizar(mensagem):
            raise RuntimeError(
                "a mensagem não ficou inteira no editor do Contra "
                f"({len(escrito)} de {len(_normalizar(mensagem))} caracteres)"
            )
        await humanize.pause(0.6, 1.8)

    async def _abrir_projetos(self, page: Page) -> bool:
        caixas = page.locator(self.sel.get("proposal", "project_checkbox"))
        # Já aberta: a seleção desliza POR CIMA do formulário e o botão que a
        # abre fica escondido atrás dela — clicá-lo esperaria 5s por um
        # elemento invisível (medido em `contra_apply_project.html`).
        if await caixas.locator("visible=true").count() > 0:
            return True

        botao = await first_match(page, self.sel.chain("proposal", "projects_button"))
        if botao is None:
            return False
        await humanize.human_click(botao)
        try:
            await page.locator(self.sel.get("proposal", "project_checkbox")).first.wait_for(
                state="visible", timeout=ESPERA_PROJETOS_MS
            )
            return True
        except Exception:
            return False

    async def _projetos_marcados(self, page: Page) -> int | None:
        """O "N/3 selected" — os checkboxes não expõem `aria-checked`."""
        marca = self.sel.get("proposal", "projects_counter_text")
        try:
            texto = await page.get_by_text(re.compile(rf"\d+\s*/\s*\d+\s*{marca}")).first.inner_text(
                timeout=2000
            )
        except Exception:
            return None
        casou = _CONTADOR_RE.search(texto)
        return int(casou.group(1)) if casou else None

    async def _selecionar_projetos(self, page: Page, refs: list[str]) -> int:
        """Marca os projetos pelo TÍTULO, confirma, e devolve quantos marcou.

        O título é o `aria-label` do checkbox (a mesma string que a
        sincronização guarda). A ordem das coisas foi aprendida no primeiro
        envio real (24/09/2026), que travou:

        1. **Filtrar ANTES do teto.** Os refs que não existem no Contra saem
           primeiro, e só então vale o teto de 3. Na ordem inversa, três refs
           de fora (índices da Workana que a IA sugeria) ocupavam as três vagas
           e nenhum projeto real era marcado.
        2. **Sempre fechar a seleção.** Com algo marcado, por "Link Selected
           Projects"; sem nada, pelo "Back" dela. Aberta, ela cobre o
           formulário e o botão de envio some — o sintoma foi "botão 'Submit
           application' não encontrado".
        """
        if not await self._abrir_projetos(page):
            await bus.log(
                "Não consegui abrir a seleção de projetos do Contra — a "
                "candidatura segue sem eles.",
                level="warn",
            )
            return 0

        caixas = page.locator(self.sel.get("proposal", "project_checkbox"))
        rotulos = [
            _normalizar(await caixas.nth(i).get_attribute("aria-label") or "")
            for i in range(await caixas.count())
        ]

        existentes = [r for r in refs if _normalizar(r) in rotulos]
        faltando = [r for r in refs if _normalizar(r) not in rotulos]
        if faltando:
            await bus.log(
                "Projetos que não existem no seu perfil do Contra (ignorados): "
                + ", ".join(faltando)
                + ". Se algum deveria existir, sincronize os portfólios.",
                level="warn",
            )

        teto = int(self.sel.get("proposal", "max_projects", default=3))
        if len(existentes) > teto:
            await bus.log(
                f"O Contra aceita {teto} projetos por candidatura; "
                f"vão os {teto} primeiros de {len(existentes)}.",
                level="warn",
            )
            existentes = existentes[:teto]

        for ref in existentes:
            await humanize.human_click(caixas.nth(rotulos.index(_normalizar(ref))))
            await humanize.pause(0.3, 0.9)
        marcados = len(existentes)

        contados = await self._projetos_marcados(page)
        if contados is not None and contados != marcados:
            raise RuntimeError(
                f"marquei {marcados} projetos e o Contra contou {contados}"
            )

        await self._fechar_selecao(page, confirmar=marcados > 0)
        return marcados

    async def _fechar_selecao(self, page: Page, confirmar: bool) -> None:
        """Fecha a seleção de projetos e espera o formulário voltar.

        Confirmando, espera o "Link Selected Projects" HABILITAR antes do
        clique: ele nasce desabilitado e só liga quando o React registra a
        primeira marcação — um clique cedo demais cai num botão morto.
        """
        chave = "projects_confirm" if confirmar else "projects_back"
        botao = await first_match(page, self.sel.chain("proposal", chave))
        if botao is None:
            raise RuntimeError(f"não achei o botão para fechar a seleção de projetos ({chave})")

        if confirmar:
            for _ in range(ESPERA_PROJETOS_MS // 250):
                if await botao.is_enabled():
                    break
                await page.wait_for_timeout(250)
        await humanize.human_click(botao)

        try:
            await page.locator(self.sel.get("proposal", "project_checkbox")).first.wait_for(
                state="hidden", timeout=ESPERA_PROJETOS_MS
            )
        except Exception:
            raise RuntimeError(
                "a seleção de projetos não fechou — o formulário continua coberto"
            ) from None

    async def _submit(self, page: Page) -> ProposalResult:
        """Clica em enviar e lê a RESPOSTA do servidor — a prova de envio."""
        botao = await first_match(page, self.sel.chain("proposal", "submit"))
        if botao is None:
            await self._check_challenge(page)
            return ProposalResult(ok=False, message="botão 'Submit application' não encontrado")
        try:
            await botao.wait_for(state="visible", timeout=ESPERA_DIALOGO_MS)
        except Exception:
            await self._check_challenge(page)
            return ProposalResult(
                ok=False,
                message=(
                    "o botão 'Submit application' está no formulário mas não "
                    "visível — algo ficou aberto por cima dele"
                ),
            )

        op = self.sel.get("api", "apply_operation")
        try:
            async with page.expect_response(
                lambda r: f"operationName={op}" in r.url, timeout=ESPERA_ENVIO_MS
            ) as info:
                await humanize.human_click(botao)
            resposta = await info.value
        except PlaywrightTimeout:
            await self._check_challenge(page)
            return ProposalResult(
                ok=False,
                message=(
                    "cliquei em enviar e o Contra não respondeu. Confira no site "
                    "(aba Applied) antes de reenviar."
                ),
            )

        await self._check_challenge(page, resposta)
        try:
            payload = await resposta.json()
        except Exception:
            return ProposalResult(
                ok=False,
                message=f"resposta ilegível do Contra (HTTP {resposta.status}); confira no site",
            )
        return parse_apply_response(payload)

    # ------------------------------------------------------------------
    # Portfólios
    # ------------------------------------------------------------------

    async def list_portfolios(self, lead_url: str = "") -> list[tuple[str, str]]:
        """Os "example projects", lidos da seleção do formulário de uma vaga.

        Abrir o formulário não envia nada e não custa nada no Contra. Devolve
        [(ref, rótulo)]: ref é o `aria-label` do checkbox (o que a seleção
        casa), rótulo é a primeira linha dele (o título sem a descrição).
        """
        if not lead_url:
            raise RuntimeError("preciso de uma vaga do Contra para abrir o formulário")
        async with browser.session("sincronizar projetos do Contra", platform=self.name) as page:
            await self._goto(page, lead_url)
            recusa = await self._abrir_formulario(page)
            if recusa is not None:
                raise RuntimeError(
                    "esta vaga não abre o formulário (já candidatado?). "
                    "Busque de novo e tente outra vez."
                )
            if not await self._abrir_projetos(page):
                raise RuntimeError("não achei a seleção de projetos no formulário do Contra")
            projetos = await self.read_projects(page)
            await page.keyboard.press("Escape")
            return projetos

    async def read_projects(self, page: Page) -> list[tuple[str, str]]:
        caixas = page.locator(self.sel.get("proposal", "project_checkbox"))
        vistos: list[tuple[str, str]] = []
        for i in range(await caixas.count()):
            bruto = await caixas.nth(i).get_attribute("aria-label") or ""
            ref = _normalizar(bruto)
            if ref and ref not in (r for r, _ in vistos):
                rotulo = parsing.clean(bruto.split("\n", 1)[0]) or ref
                vistos.append((ref, rotulo))
        log.info("%d projetos lidos do Contra", len(vistos))
        return vistos

    async def dismiss(self, lead_url: str) -> None:
        """Dispensa é local, como na Upwork: dispensar no site ensina o
        algoritmo deles sobre nós sem nos dar nada em troca."""
        return None
