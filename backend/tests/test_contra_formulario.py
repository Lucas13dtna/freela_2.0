"""Seletores e formulário do Contra, contra o HTML REAL capturado em 24/09/2026.

As fixtures são carregadas SEM os scripts executáveis do site: o Contra é uma
SPA (Vike + Relay) cujo JavaScript, rodando fora do domínio, reidrataria a
página para a tela de log-in e apagaria justamente o DOM que se quer testar.
Os `<script type="application/json">` ficam — é neles que mora o estado da
vaga (`vike_pageContext`).

O que NÃO dá para testar aqui: o envio (a prova de sucesso é a resposta da
mutação, que só o site real produz — o parser dela está em
`test_contra_parser.py`) e o contador "N/3 selected", que é o React que
atualiza. Para esses, `prepare_in_browser` contra o site, que não envia nada.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms import contra as contra_mod
from freela.platforms.base import NotLoggedIn, ProposalDraft
from freela.platforms.browser_base import first_match
from freela.platforms.contra import ContraAdapter

FIXTURES = Path(__file__).parent / "fixtures"

_SCRIPT = re.compile(r"<script\b(?![^>]*application/json)[^>]*>.*?</script>", re.S | re.I)


def _sem_scripts(nome: str) -> str:
    return _SCRIPT.sub("", (FIXTURES / nome).read_text(encoding="utf-8"))


@pytest_asyncio.fixture
async def abrir():
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(headless=True)

        async def _abrir(nome: str):
            p = await navegador.new_page()
            await p.set_content(_sem_scripts(nome))
            return p

        yield _abrir
        await navegador.close()


@pytest.fixture
def adapter():
    return ContraAdapter()


@pytest.fixture(autouse=True)
def _paciencia_curta(monkeypatch):
    """Encurta as esperas: os testes de falha as consumiriam por inteiro."""
    for nome, curto in (
        ("ESPERA_SESSAO_MS", 800),
        ("ESPERA_DIALOGO_MS", 800),
        ("ESPERA_PROJETOS_MS", 800),
        ("ESPERA_EDITOR_MS", 4_000),
    ):
        monkeypatch.setattr(contra_mod, nome, curto)


async def _sem_pausas(*_a, **_k):
    return None


@pytest.fixture(autouse=True)
def _sem_disfarce(monkeypatch):
    monkeypatch.setattr(contra_mod.humanize, "pause", _sem_pausas)


def draft(**kw) -> ProposalDraft:
    base = dict(
        lead_url="https://contra.com/opportunity/qY2RsMqq-x",
        message="Hi there,\n\nI can help with this.\nBest, Lucas",
        bid_amount=0.0,
    )
    base.update(kw)
    return ProposalDraft(**base)  # type: ignore[arg-type]


class TestSessao:
    async def test_logado_no_feed_e_na_vaga(self, abrir, adapter):
        for nome in ("contra_feed.html", "contra_job.html"):
            pagina = await abrir(nome)
            assert await adapter._sessao_ativa(pagina, timeout_ms=500) is True, nome
            await adapter._assert_logged_in(pagina)  # não levanta

    async def test_deslogado(self, abrir, adapter):
        pagina = await abrir("contra_logged_out.html")
        assert await adapter._sessao_ativa(pagina, timeout_ms=300) is False
        with pytest.raises(NotLoggedIn):
            await adapter._assert_logged_in(pagina)


class TestListagemNaTela:
    """A tela só serve para a checagem de coerência — os dados vêm da rede.
    Mas se o seletor do card quebrar, a checagem cega sem avisar."""

    async def test_card_casa_as_150_vagas_do_feed(self, abrir, adapter):
        pagina = await abrir("contra_feed.html")
        assert await pagina.locator(adapter.sel.get("listing", "card")).count() == 150

    async def test_zero_da_rede_com_cards_na_tela_e_erro(self, abrir, adapter):
        pagina = await abrir("contra_feed.html")
        with pytest.raises(RuntimeError, match="formato da consulta mudou"):
            await adapter._conferir_coerencia(pagina, [])


class TestPaginaDaVaga:
    async def test_le_o_briefing_do_json_da_pagina(self, abrir, adapter):
        pagina = await abrir("contra_job.html")
        detalhe, fatos = await adapter._ler_pagina_da_vaga(pagina)
        assert detalhe.description.startswith("Overview:")
        assert fatos["can_apply"] is True

    async def test_acha_o_botao_apply(self, abrir, adapter):
        pagina = await abrir("contra_job.html")
        botao = await first_match(pagina, adapter.sel.chain("detail", "apply_button"))
        assert botao is not None
        assert (await botao.inner_text()).strip() == "Apply"

    async def test_botao_applied_dos_ja_candidatados(self, abrir, adapter):
        pagina = await abrir("contra_my_jobs_apllied.html")
        css = adapter.sel.chain("detail", "applied_button")[0]
        assert await pagina.locator(css).count() > 0

    async def test_apply_nao_casa_o_applied(self, abrir, adapter):
        """Na lista de já candidatados, o seletor de "Apply" não acha nada. Se
        casasse o "Applied" desabilitado (um `has-text('Appl')`, por exemplo),
        o envio clicaria num botão morto em vez de reconhecer a candidatura
        feita."""
        pagina = await abrir("contra_my_jobs_apllied.html")
        assert await first_match(pagina, adapter.sel.chain("detail", "apply_button")) is None


class TestFormulario:
    async def test_dialogo_e_botao_de_envio(self, abrir, adapter):
        pagina = await abrir("contra_apply.html")
        assert await pagina.locator(adapter.sel.get("proposal", "dialog")).count() == 1
        enviar = await first_match(pagina, adapter.sel.chain("proposal", "submit"))
        assert enviar is not None
        assert "Submit application" in await enviar.inner_text()

    async def test_mensagem_em_paragrafos_e_conferida(self, abrir, adapter):
        pagina = await abrir("contra_apply.html")
        await adapter._preencher_campos(pagina, draft())
        editor = await first_match(pagina, adapter.sel.chain("proposal", "message"))
        texto = await editor.inner_text()
        assert "Hi there," in texto and "Best, Lucas" in texto
        # Os parágrafos viram LINHAS, não um bloco corrido.
        assert texto.index("Hi there,") < texto.index("I can help") < texto.index("Best")
        assert "\n" in texto

    async def _editor_atrasado(self, pagina, atraso_ms: int | None) -> None:
        """Tira o editor da página e o devolve depois de `atraso_ms` — ou
        nunca, com `None`. É a primeira candidatura da sessão: o diálogo já
        está na tela e o BlockNote ainda está sendo baixado."""
        await pagina.evaluate(
            """(atraso) => {
                const raiz = document.querySelector("[aria-label='Application message']");
                const pai = raiz.parentElement;
                raiz.remove();
                if (atraso !== null) setTimeout(() => pai.appendChild(raiz), atraso);
            }""",
            atraso_ms,
        )

    async def test_espera_o_editor_que_chega_depois_do_dialogo(self, abrir, adapter):
        """O erro relatado em 01/10/2026: "não achei o editor" na primeira
        proposta, e sucesso ao retentar. A busca era instantânea, sem espera."""
        pagina = await abrir("contra_apply.html")
        await self._editor_atrasado(pagina, 1500)
        await adapter._preencher_campos(pagina, draft())
        editor = await first_match(pagina, adapter.sel.chain("proposal", "message"))
        assert "Best, Lucas" in await editor.inner_text()

    async def test_editor_que_nunca_chega_e_erro_explicado(self, abrir, adapter, monkeypatch):
        monkeypatch.setattr(contra_mod, "ESPERA_EDITOR_MS", 500)
        pagina = await abrir("contra_apply.html")
        await self._editor_atrasado(pagina, None)
        with pytest.raises(RuntimeError, match="não apareceu"):
            await adapter._preencher_campos(pagina, draft())

    async def test_mensagem_acima_do_limite_e_recusada_antes_de_navegar(self, adapter):
        """1500 é o limite do editor. Acima disso o Contra corta, e a
        candidatura iria truncada. A recusa sai sem abrir página nenhuma —
        por isso `page=None` basta."""
        resultado = await adapter._preencher(None, draft(message="x" * 1501))
        assert resultado is not None and resultado.ok is False
        assert "1501" in resultado.message and "1500" in resultado.message


class TestProjetos:
    async def test_le_os_projetos_da_selecao(self, abrir, adapter):
        pagina = await abrir("contra_apply_project.html")
        projetos = await adapter.read_projects(pagina)
        assert len(projetos) == 11
        # ref = o aria-label inteiro normalizado (o que a seleção casa);
        # rótulo = só a primeira linha (o título).
        assert projetos[0] == ("NVS Tech Demo Video Demo video", "NVS Tech Demo Video")
        assert ("Animated Explainer | HupData", "Animated Explainer | HupData") in projetos

    async def _clicados(self, pagina) -> list[str]:
        return await pagina.evaluate("window.__clicados || []")

    async def _gravar_cliques(self, pagina) -> None:
        await pagina.evaluate(
            """() => {
                window.__clicados = [];
                document.querySelectorAll("[role='dialog'] [role='checkbox']").forEach(c =>
                    c.addEventListener('click', () =>
                        window.__clicados.push(c.getAttribute('aria-label'))));
            }"""
        )

    def _fixture_estatica(self, adapter, monkeypatch) -> list[bool]:
        """O que é React e não roda na fixture: o contador "N/3" (fica parado)
        e o fechamento da seleção. Devolve a lista de `confirmar` de cada
        fechamento pedido — é ela que diz COMO a seleção seria fechada."""
        monkeypatch.setattr(adapter, "_projetos_marcados", _sem_pausas)
        fechamentos: list[bool] = []

        async def _fechar(_page, confirmar):
            fechamentos.append(confirmar)

        monkeypatch.setattr(adapter, "_fechar_selecao", _fechar)
        return fechamentos

    async def test_marca_pelo_titulo_e_confirma(self, abrir, adapter, monkeypatch):
        pagina = await abrir("contra_apply_project.html")
        await self._gravar_cliques(pagina)
        fechamentos = self._fixture_estatica(adapter, monkeypatch)

        refs = ["SaaS Demo Explainer | Vendi", "Carecierge Reels Two reels for Carecierge,"]
        assert await adapter._selecionar_projetos(pagina, refs) == 2
        clicados = [re.sub(r"\s+", " ", c) for c in await self._clicados(pagina)]
        assert clicados == refs
        assert fechamentos == [True]  # "Link Selected Projects"

    async def test_refs_de_outra_plataforma_nao_ocupam_o_teto(
        self, abrir, adapter, monkeypatch
    ):
        """O PRIMEIRO ENVIO REAL (24/09/2026), refs copiados da proposta #245.

        Os três primeiros eram de fora do Contra (índices da Workana e um
        título da Upwork). Com o teto aplicado ANTES do filtro, as três vagas
        iam para eles, nada era marcado, a seleção ficava aberta e o envio
        morria em "botão 'Submit application' não encontrado"."""
        pagina = await abrir("contra_apply_project.html")
        await self._gravar_cliques(pagina)
        fechamentos = self._fixture_estatica(adapter, monkeypatch)

        refs = [
            "1",
            "3",
            "SaaS Animated Explainer | Vendi",
            "NVS Tech Demo Video",
            "NVS Tech Demo Video Demo video",
            "Dionísio Demo Video Demo video for",
            "Demo video for CoinOTC, a",
        ]
        assert await adapter._selecionar_projetos(pagina, refs) == 3
        clicados = [re.sub(r"\s+", " ", c) for c in await self._clicados(pagina)]
        assert clicados == refs[4:]
        assert fechamentos == [True]

    async def test_teto_de_tres(self, abrir, adapter, monkeypatch):
        pagina = await abrir("contra_apply_project.html")
        await self._gravar_cliques(pagina)
        self._fixture_estatica(adapter, monkeypatch)
        refs = [r for r, _ in (await adapter.read_projects(pagina))[:5]]
        assert await adapter._selecionar_projetos(pagina, refs) == 3
        assert len(await self._clicados(pagina)) == 3

    async def test_nada_casa_fecha_pelo_back(self, abrir, adapter, monkeypatch):
        """Nada para marcar: a seleção fecha pelo "Back" dela — e FECHA, em vez
        de ficar por cima do formulário."""
        pagina = await abrir("contra_apply_project.html")
        await self._gravar_cliques(pagina)
        fechamentos = self._fixture_estatica(adapter, monkeypatch)
        assert await adapter._selecionar_projetos(pagina, ["Projeto apagado"]) == 0
        assert await self._clicados(pagina) == []
        assert fechamentos == [False]

    async def test_o_back_e_o_da_selecao_e_nao_o_do_cabecalho(self, abrir, adapter):
        """Há dois "Back": o do cabeçalho sai do formulário inteiro."""
        pagina = await abrir("contra_apply_project.html")
        back = await first_match(pagina, adapter.sel.chain("proposal", "projects_back"))
        assert back is not None
        assert (await back.inner_text()).strip() == "Back"
        assert await back.evaluate("b => b.closest('header') === null")
        irmao = await back.evaluate(
            "b => [...b.parentElement.children].map(x => x.innerText.trim())"
        )
        assert "Link Selected Projects" in irmao

    async def test_selecao_que_nao_fecha_e_erro(self, abrir, adapter):
        """Na fixture nada fecha (é o React que fecha). É o cenário do erro de
        hoje, e tem que parar AQUI, dizendo o que houve — não mais adiante como
        "botão de envio não encontrado"."""
        pagina = await abrir("contra_apply_project.html")
        with pytest.raises(RuntimeError, match="não fechou"):
            await adapter._fechar_selecao(pagina, confirmar=False)

    async def test_contador_divergente_e_erro(self, abrir, adapter):
        """Na fixture o contador fica em "0/3 selected" mesmo depois do clique
        (quem o atualiza é o React). É exatamente o cenário de um clique que não
        pegou — e ele precisa virar erro, não candidatura sem os projetos."""
        pagina = await abrir("contra_apply_project.html")
        assert await adapter._projetos_marcados(pagina) == 0
        with pytest.raises(RuntimeError, match="Contra contou 0"):
            await adapter._selecionar_projetos(pagina, ["SaaS Demo Explainer | Vendi"])
