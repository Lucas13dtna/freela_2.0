"""O preenchimento do formulário da Upwork, contra o HTML REAL.

`upwork_apply.html` é o "Submit a Proposal" capturado da conta logada em
06/09/2026. Os testes o carregam com `page.set_content()` e rodam os MESMOS
métodos que rodam em produção, com o mesmo motor de seletores. Quando a Upwork
mudar o formulário, eles quebram — em vez de uma proposta sair pela metade
gastando 9 connects.

Por que este arquivo importa mais que um teste de parser: **errar aqui custa
dinheiro.** São 9 connects por proposta de um saldo de 32 — três tentativas
antes de acabar. Um campo obrigatório que o preenchimento erre não devolve "o
campo X faltou": devolve "o formulário continuou na tela", e o saldo já foi.

O que NÃO dá para testar aqui, e por quê:

  * o **envio** em si (`_submit` clica e espera a navegação — a fixture é
    estática);
  * o **dropdown de duração**, cujas opções só existem no DOM depois de abrir o
    componente Vue, e a fixture guarda o estado fechado.

Para esses dois, o caminho é `prepare_in_browser` contra o site real, que custa
zero connects justamente por não clicar em enviar.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import pytest_asyncio
from patchright.async_api import async_playwright

from contextlib import asynccontextmanager

from freela.platforms.base import ProposalDraft, ProposalResult
from freela.platforms.browser_base import first_match
from freela.platforms import upwork as upwork_mod
from freela.platforms.upwork import UpworkAdapter

FIXTURES = Path(__file__).parent / "fixtures"

CARTA = "Hi Sarah, I read your brief and this is exactly what I do."


@pytest_asyncio.fixture
async def pagina():
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(headless=True)
        p = await navegador.new_page()
        await p.set_content((FIXTURES / "upwork_apply.html").read_text(encoding="utf-8"))
        yield p
        await navegador.close()


@pytest.fixture
def adapter():
    return UpworkAdapter()


@pytest.fixture(autouse=True)
def _paciencia_curta(monkeypatch):
    """Encurta as esperas do adapter durante os testes.

    A produção espera 8s um botão habilitar e 6s um modal fechar, e está certa:
    são componentes Vue e a rede é do usuário. Mas os testes que exercitam
    FALHA consomem essas esperas por inteiro — três deles somavam quase um
    minuto, e a suíte saiu de 5 para 15 minutos.

    Encurta o RELÓGIO, não o comportamento: o que cada teste prova continua
    sendo o mesmo.
    """
    for nome, curto in (
        ("ESPERA_HABILITAR_MS", 1_200),
        ("ESPERA_MODAL_FECHAR_MS", 800),
        ("ESPERA_MODAL_ABRIR_MS", 1_200),
        ("ESPERA_PAINEL_MS", 800),
        ("ESPERA_CONFIRMACAO_MS", 800),
    ):
        monkeypatch.setattr(upwork_mod, nome, curto)


def draft(**kw) -> ProposalDraft:
    base = dict(
        lead_url="https://www.upwork.com/jobs/~022096698737014787548",
        message=CARTA,
        bid_amount=2500.0,
        client_name="Sarah",
    )
    base.update(kw)
    return ProposalDraft(**base)  # type: ignore[arg-type]


class TestOsCamposQueOFormularioPede:
    """Cada um destes, em branco, é uma proposta recusada ou errada."""

    async def test_a_carta_e_colada_inteira(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft())
        campo = pagina.locator("textarea[aria-labelledby='cover_letter_label']")
        assert await campo.input_value() == CARTA

    async def test_o_valor_vai_no_campo_de_moeda(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft(bid_amount=2500.0))
        assert "2500" in await pagina.locator("[data-test='currency-input']").input_value()

    async def test_o_valor_nao_leva_centavos(self, pagina, adapter):
        """`str(int(...))`: um "2500.0" digitado num campo de moeda vira 25000
        em formulários que formatam sozinhos."""
        await adapter._preencher_campos(pagina, draft(bid_amount=2500.0))
        valor = await pagina.locator("[data-test='currency-input']").input_value()
        assert ".0" not in valor


class TestModoDePagamento:
    """O formulário abre em "By milestone", com um Milestone 1 já montado.

    Deixar no default entregaria ao cliente uma proposta com estrutura de marcos
    que ninguém revisou — e o cliente não tem como saber que ninguém revisou.
    """

    async def test_escolhe_por_projeto_explicitamente(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft())
        marcado = pagina.locator("input[name='milestoneMode'][value='default']")
        assert await marcado.is_checked(), "ficou no default de marcos"

    async def test_por_marcos_quando_voce_pede(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft(payment_mode="milestone"))
        marcado = pagina.locator("input[name='milestoneMode'][value='milestone']")
        assert await marcado.is_checked()

    async def test_o_default_do_draft_e_por_projeto(self):
        """O default seguro mora no `ProposalDraft`, não no adapter: um caminho
        que esqueça de passar o modo não pode cair em marcos."""
        assert ProposalDraft(lead_url="x", message="", bid_amount=0).payment_mode == (
            "project"
        )


class TestBoost:
    """O lance do leilão de posição. Desligado por padrão, e "desligado"
    significa NÃO ENCOSTAR no campo."""

    async def test_zero_nao_toca_no_campo(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft(boost_connects=0))
        campo = pagina.locator("input[type='number'][placeholder='Connects']")
        assert await campo.input_value() == ""

    async def test_lance_e_preenchido_quando_pedido(self, pagina, adapter):
        await adapter._preencher_campos(pagina, draft(boost_connects=5))
        campo = pagina.locator("input[type='number'][placeholder='Connects']")
        assert await campo.input_value() == "5"


class TestPerguntasDeTriagem:
    """O detector estrutural.

    Nenhuma das vagas capturadas tinha perguntas, então o HTML delas eu nunca
    vi. O que dá para afirmar é o contrário: o contêiner existe sempre e veio
    VAZIO. "Existe algum campo de entrada aqui dentro" é uma pergunta que dá
    para responder sem ter visto o caso positivo.
    """

    async def test_vaga_sem_perguntas_passa(self, pagina, adapter):
        assert await adapter._tem_perguntas(pagina) is False

    async def test_vaga_com_perguntas_e_detectada(self, pagina, adapter):
        """Injeta um campo no contêiner real da fixture — que é exatamente o que
        a Upwork faz quando a vaga tem perguntas."""
        await pagina.evaluate(
            """() => {
                const area = document.querySelector('.fe-proposal-job-questions');
                const t = document.createElement('textarea');
                area.appendChild(t);
            }"""
        )
        assert await adapter._tem_perguntas(pagina) is True

    async def test_o_envio_recusa_antes_de_preencher(self, pagina, adapter):
        """Recusa ANTES de preencher: descobrir depois seria trabalho jogado
        fora, e o texto da recusa precisa dizer o que fazer."""
        await pagina.evaluate(
            """() => {
                const area = document.querySelector('.fe-proposal-job-questions');
                area.appendChild(document.createElement('input'));
            }"""
        )
        recusa = await adapter._recusar_se_tem_perguntas(pagina)
        assert recusa is not None
        assert recusa.ok is False
        assert "perguntas" in recusa.message.lower()
        assert "já enviei" in recusa.message.lower()

        # E não encostou na carta.
        campo = pagina.locator("textarea[aria-labelledby='cover_letter_label']")
        assert await campo.input_value() == ""


class TestCustoEmConnects:
    """9 na vaga medida, não 1 como na Workana. Fixar o número tornaria
    qualquer orçamento de connects uma ficção."""

    async def test_le_do_botao_de_enviar(self, pagina, adapter):
        assert await adapter._custo_no_botao(pagina) == 9

    async def test_sem_botao_devolve_zero_em_vez_de_explodir(self, pagina, adapter):
        await pagina.evaluate(
            """() => document.querySelectorAll('button').forEach(b => b.remove())"""
        )
        assert await adapter._custo_no_botao(pagina) == 0


class TestDuracao:
    """O dropdown Vue: as opções não existem no DOM antes de abrir.

    Por isso a fixture só permite testar o caso fechado e o "não achei". As
    opções de verdade o app aprende no "Conferir no site", que é a única
    passagem em que abrir o dropdown não custa nada.
    """

    async def test_em_branco_nao_abre_o_dropdown(self, pagina, adapter):
        """Um campo que você não pediu para preencher fica como a Upwork o
        deixou — e um dropdown aberto atrapalharia o resto."""
        await adapter._duracao(pagina, "")
        aberto = pagina.locator("[aria-labelledby='duration-label'][aria-expanded='true']")
        assert await aberto.count() == 0

    async def test_ler_opcoes_nao_explode_com_dropdown_estatico(self, pagina, adapter):
        """Na fixture o Vue não roda, então abrir não revela nada. O método tem
        que devolver vazio em vez de derrubar a conferência inteira."""
        assert await adapter.ler_opcoes_dos_dropdowns(pagina) == {}

    async def test_quais_dropdowns_o_app_aprende(self, adapter):
        """Duração e a frequência do aumento, e mais nenhum.

        Os dois do aumento nasceram como campo de TEXTO na tela — o mesmo erro
        que a duração já tinha tido, repetido por eu não ter generalizado na
        hora. Este teste existe para o próximo não repetir: quem acrescentar um
        dropdown ao YAML precisa acrescentá-lo aqui.

        O percentual SAIU em 09/09/2026: com o aumento sempre recusado, ele
        deixou de ser escolhido por alguém, e abrir um dropdown para gravar uma
        lista que ninguém lê é interação a mais no formulário por nada. A
        frequência fica porque é o diagnóstico de `sri_never_texts`.
        """
        assert set(adapter.DROPDOWNS_APRENDIDOS) == {
            "duration_toggle",
            "sri_frequency_toggle",
        }
        # E cada um grava num ajuste próprio, senão um sobrescreveria o outro.
        ajustes = list(adapter.DROPDOWNS_APRENDIDOS.values())
        assert len(set(ajustes)) == len(ajustes)

    async def test_todo_dropdown_aprendido_tem_ajuste_em_DEFAULT_SETTINGS(self, adapter):
        """Um ajuste que não existe em `DEFAULT_SETTINGS` é recusado pelo
        `PATCH /settings` — a tela salvaria e tomaria 400."""
        from freela import config

        for ajuste in adapter.DROPDOWNS_APRENDIDOS.values():
            assert ajuste in config.DEFAULT_SETTINGS, ajuste

    async def test_o_default_da_semente_existe(self):
        """A lista da tela nasce com as durações padrão da Upwork e é
        sobrescrita pelo que o site disser. Vazia, o dropdown não teria o que
        mostrar até a primeira conferência."""
        from freela import config

        assert config.DEFAULT_SETTINGS["upwork_duration_options"]


class TestPortfolios:
    """A seção "Profile highlights".

    O que a captura prova: a seção existe, o cartão de portfólio está `active` e
    o de certificados `inactive` ("You don't have any certificates."). O que ela
    NÃO prova: o modal de seleção, que não existe no DOM antes do clique.

    Daí o limite do que se testa aqui — abrir, e só.
    """

    async def test_abre_o_cartao_ativo(self, pagina, adapter):
        assert await adapter.abrir_portfolios(pagina) is True

    async def test_nao_clica_em_cartao_inativo(self, pagina, adapter):
        """`inactive` significa que a conta não tem nada daquele tipo. Abrir um
        seletor vazio seria ruído no meio da conferência."""
        await pagina.evaluate(
            """() => {
                const c = document.querySelector(
                    "[data-test='highlights-selector'] [data-test='portfolio']"
                );
                c.classList.remove('active');
                c.classList.add('inactive');
            }"""
        )
        assert await adapter.abrir_portfolios(pagina) is False

    async def test_sem_a_secao_nao_explode(self, pagina, adapter):
        """Uma conta sem portfólios nenhum não pode derrubar a conferência."""
        await pagina.evaluate(
            """() => document
                .querySelector("[data-test='highlights-selector']")
                .remove()"""
        )
        assert await adapter.abrir_portfolios(pagina) is False


class TestModalDePortfolios:
    """O "Add profile highlights", contra `upwork_portfolios.html`.

    Capturado em 08/09/2026 com o modal ABERTO — ele não existe no DOM antes do
    clique, então a captura do formulário sozinha nunca o revelaria.

    Duas armadilhas que estes testes travam:

      * **12 botões para 6 itens** (um mobile, um desktop por item). Parear
        título com botão por índice escolheria o botão do item seguinte — e a
        proposta entregaria a peça errada ao cliente.
      * **o botão de confirmar tem o MESMO `data-ev-label`** dos botões dos
        itens (`profile_highlights_editor_btn_add`). Casar por ele solto
        fecharia o modal sem ter escolhido nada.
    """

    @pytest_asyncio.fixture
    async def modal(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_portfolios.html").read_text(encoding="utf-8")
            )
            yield p
            await navegador.close()

    async def test_le_os_titulos_dos_projetos(self, modal, adapter):
        painel = modal.locator("#portfolio[role='tabpanel']")
        titulos = adapter._itens_do_painel(painel)
        nomes = [
            (await titulos.nth(i).inner_text()).strip()
            for i in range(await titulos.count())
        ]
        assert len(nomes) == 6
        assert "NVS Tech Demo Video" in nomes
        assert "SaaS Animated Explainer | Vendi" in nomes

    async def test_cada_item_tem_o_proprio_botao(self, modal, adapter):
        """A armadilha dos 12 botões para 6 itens."""
        painel = modal.locator("#portfolio[role='tabpanel']")
        assert await painel.locator(".item-add").count() == 12
        assert await adapter._itens_do_painel(painel).count() == 6

        for i in range(6):
            botao = await adapter._botao_do_item(painel, i)
            assert botao is not None, f"item {i} ficou sem botão"

    async def test_o_botao_pertence_ao_item_certo(self, modal, adapter):
        """Marca o ancestral de cada botão e confere que ele contém o título
        correspondente — é o que o pareamento por índice erraria."""
        painel = modal.locator("#portfolio[role='tabpanel']")
        titulos = adapter._itens_do_painel(painel)

        for i in range(await titulos.count()):
            esperado = (await titulos.nth(i).inner_text()).strip()
            item = titulos.nth(i).locator(
                "xpath=ancestor::div[.//button[contains(@class,'item-add')]][1]"
            )
            dentro = await item.first.locator("h5").all_inner_texts()
            assert [t.strip() for t in dentro] == [esperado]

    async def test_o_confirmar_nao_e_um_botao_de_item(self, modal, adapter):
        """Os dois compartilham `data-ev-label`; só o escopo os separa."""
        confirmar = modal.locator(".air3-modal-footer button.air3-btn-primary").first
        assert "item-add" not in ((await confirmar.get_attribute("class")) or "")
        assert "add to highlights" in (await confirmar.inner_text()).strip().lower()

    async def test_o_teto_de_quatro_vem_do_yaml(self, adapter):
        """"Please select up to four highlights" — limite da própria Upwork.
        Passar dele faria o quinto clique cair num botão desabilitado e o modal
        ficar aberto por cima do formulário."""
        assert int(adapter.sel.get("proposal", "highlights_max", default=0)) == 4


class TestConfirmacaoDePrecoFechado:
    """O modal "3 things you need to know", contra o HTML real.

    Capturado em 09/09/2026, DEPOIS de clicar em "Send for N Connects" numa vaga
    por preço fechado. É o passo que faltava: sem ele o envio ficava preso — o
    modal cobre o formulário, o botão de enviar CONTINUA no DOM (conferido: uma
    ocorrência na captura) e a URL não muda, então a confirmação comportamental
    dava negativa e o app dizia "o formulário continuou na tela".

    Falhava seguro — nunca enviava por engano —, mas também nunca enviava.
    """

    @pytest_asyncio.fixture
    async def confirmacao(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_send_proposal_confirmation.html").read_text(
                    encoding="utf-8"
                )
            )
            yield p
            await navegador.close()

    async def test_o_botao_de_continuar_nasce_desabilitado(self, confirmacao):
        """A razão de marcar o checkbox ANTES: clicar num botão desabilitado é
        indistinguível de um clique que não pegou."""
        botao = confirmacao.locator(
            "button[data-ev-label='fixed_price_confirmation_continue']"
        )
        assert await botao.is_disabled()

    async def test_marca_o_checkbox_e_continua(self, confirmacao, adapter):
        """Simula o que o Vue faz: habilitar o "Continue" quando a caixa é
        marcada.

        Sem a simulação, a fixture nunca habilita o botão — o Vue não roda nela —
        e o teste passaria a exigir do app um clique que o site também não
        aceitaria. Antes ele passava por um motivo errado: o clique por
        coordenada num botão desabilitado não levanta nada, então "clicou" era
        indistinguível de "não fez nada".
        """
        await confirmacao.evaluate(
            """() => {
                const caixa = document.querySelector(
                    "input[type='checkbox'][value='agree']"
                );
                const btn = document.querySelector(
                    "button[data-ev-label='fixed_price_confirmation_continue']"
                );
                caixa.addEventListener('change', () => {
                    if (caixa.checked) btn.removeAttribute('disabled');
                });
            }"""
        )

        assert await adapter._passar_pela_confirmacao(confirmacao) is True
        marcado = confirmacao.locator("input[type='checkbox'][value='agree']")
        assert await marcado.is_checked(), "o 'Yes, I understand' não foi marcado"

    async def test_sem_habilitar_o_continue_recusa(self, confirmacao, adapter):
        """O caso REAL do bug: o botão fica desabilitado e o clique por
        coordenada não faz nada, sem levantar. O app tem que perceber e avisar,
        em vez de seguir achando que confirmou."""
        assert await adapter._passar_pela_confirmacao(confirmacao) is False

    async def test_o_checkbox_e_marcado_pelo_label(self, confirmacao):
        """O <input> é `sr-only` — invisível. Clicar nele direto falha com
        "element is not visible"; quem recebe o clique é o <label>, como uma
        pessoa também faria."""
        entrada = confirmacao.locator("input[type='checkbox'][value='agree']")
        assert "sr-only" in ((await entrada.get_attribute("class")) or "")

    async def test_sem_modal_segue_em_frente(self, pagina, adapter):
        """Vagas por HORA não têm este modal. Esperar por ele ali travaria o
        envio por um tempo que não paga nada."""
        assert await adapter._passar_pela_confirmacao(pagina) is False

    async def test_o_botao_de_enviar_sobrevive_ao_modal(self, confirmacao):
        """A prova de que a confirmação comportamental sozinha não bastava: com
        o modal aberto, "Send for N Connects" continua no DOM."""
        assert await confirmacao.locator("button:has-text('Send for')").count() > 0


class TestVagaPorHora:
    """O formulário POR HORA, contra `upwork_schedule_a_rate_increase.html`.

    Capturado em 09/09/2026. É um formulário DIFERENTE do de preço fechado, e a
    diferença mais cara está no campo de valor: aqui existem TRÊS
    `[data-test="currency-input"]` — a taxa que você propõe (`#step-rate`), a
    comissão da Upwork (`#fee-rate`) e o líquido (`#receive-step-rate`).

    O seletor antigo pegava "o primeiro que casar" e acertava por ACIDENTE de
    ordem. No dia em que a Upwork reordenasse, a proposta sairia com o valor
    digitado no campo da comissão — sem erro nenhum, e com a taxa em branco.
    """

    @pytest_asyncio.fixture
    async def por_hora(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_schedule_a_rate_increase.html").read_text(
                    encoding="utf-8"
                )
            )
            yield p
            await navegador.close()

    async def test_o_valor_vai_na_taxa_e_nao_na_comissao(self, por_hora, adapter):
        await adapter._preencher_campos(por_hora, draft(bid_amount=45.0))

        assert await por_hora.locator("#step-rate").input_value() == "45"
        assert await por_hora.locator("#fee-rate").input_value() == ""
        assert await por_hora.locator("#receive-step-rate").input_value() == ""

    async def test_os_ids_sao_disjuntos_entre_os_formularios(self, por_hora, pagina):
        """O mesmo padrão das duas listagens: cada página resolve para o seu."""
        assert await por_hora.locator("#step-rate").count() == 1
        assert await por_hora.locator("#milestone-amount-1").count() == 0
        assert await pagina.locator("#step-rate").count() == 0
        assert await pagina.locator("#milestone-amount-1").count() == 1

    async def test_a_carta_continua_sendo_preenchida(self, por_hora, adapter):
        """O formulário é outro, mas a carta é a mesma."""
        await adapter._preencher_campos(por_hora, draft())
        campo = por_hora.locator("textarea[aria-labelledby='cover_letter_label']")
        assert await campo.input_value() == CARTA

    async def test_sem_modo_de_pagamento_nao_quebra(self, por_hora, adapter):
        """Vaga por hora não tem "By project / By milestone" — o passo tem que
        ser pulado, não estourar."""
        await adapter._preencher_campos(por_hora, draft())
        assert await por_hora.locator("input[name='milestoneMode']").count() == 0


class TestAumentoProgramado:
    """"Schedule a rate increase" — SEMPRE recusado.

    Não encostar no campo não era o mesmo que recusar: a Upwork valida a
    frequência ("Enter a rate-increase frequency"), e o formulário ficava preso
    num estado que chegava ao Lucas como "o formulário continuou na tela". Foram
    envios reais perdidos assim, em 09/09/2026.

    Recusar também é a escolha certa por si só: a Upwork avisa que o termo
    "can't be changed once you accept an offer from your client".

    As opções deste dropdown são um componente Vue e NÃO existem no HTML
    capturado — por isso os testes que exercitam a escolha INJETAM as opções no
    clique, imitando o que o Vue faz. É o mais perto do site que dá para chegar
    sem gastar connects.
    """

    @pytest_asyncio.fixture
    async def por_hora(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_schedule_a_rate_increase.html").read_text(
                    encoding="utf-8"
                )
            )
            yield p
            await navegador.close()

    @staticmethod
    async def _com_opcoes(page, rotulos: list[str]) -> None:
        """Faz o dropdown de frequência abrir de verdade, como o Vue faria.

        Registra também qual opção foi clicada, em `window.__escolhida`: sem
        isso o teste só saberia que o menu abriu, e "abriu" não é "escolheu".
        """
        await page.evaluate(
            """(rotulos) => {
                window.__escolhida = null;
                const toggle = document.querySelector(
                    "[aria-label='How often do you want a rate increase?'] "
                    + "[data-test='dropdown-toggle']");
                toggle.addEventListener('click', () => {
                    if (document.querySelector('#menu-falso')) return;
                    const menu = document.createElement('div');
                    menu.id = 'menu-falso';
                    for (const r of rotulos) {
                        const item = document.createElement('div');
                        item.setAttribute('role', 'option');
                        item.textContent = r;
                        item.addEventListener(
                            'click', () => { window.__escolhida = r; });
                        menu.appendChild(item);
                    }
                    toggle.parentElement.appendChild(menu);
                });
            }""",
            rotulos,
        )

    async def test_escolhe_NEVER(self, por_hora, adapter):
        await self._com_opcoes(
            por_hora, ["Never", "Every 6 months", "Every 12 months"]
        )
        await adapter._rate_increase(por_hora)
        assert await por_hora.evaluate("window.__escolhida") == "Never"

    async def test_nao_escolhe_a_primeira_da_lista(self, por_hora, adapter):
        """O teste que separa "escolheu Never" de "clicou na primeira opção" —
        e clicar na primeira agendaria um aumento irreversível."""
        await self._com_opcoes(
            por_hora, ["Every 6 months", "Never", "Every 12 months"]
        )
        await adapter._rate_increase(por_hora)
        assert await por_hora.evaluate("window.__escolhida") == "Never"

    async def test_o_rotulo_pode_vir_com_sobra(self, adapter, por_hora):
        """"Never" pode chegar como "Never (no increase)". Exigir igualdade
        exata deixaria o campo em branco por causa de três palavras."""
        await self._com_opcoes(por_hora, ["Every 6 months", "Never (no increase)"])
        await adapter._rate_increase(por_hora)
        assert await por_hora.evaluate("window.__escolhida") == "Never (no increase)"

    async def test_sem_opcao_de_recusa_AVISA_com_os_rotulos_reais(
        self, por_hora, adapter, monkeypatch
    ):
        """O aviso é o que conserta `sri_never_texts` numa rodada só: os rótulos
        das opções não existem em captura nenhuma, então a lista que sai aqui é
        a única fonte deles."""
        avisos: list[str] = []

        async def anotar(msg, level="info"):
            avisos.append(msg)

        monkeypatch.setattr(upwork_mod.bus, "log", anotar)
        await self._com_opcoes(por_hora, ["A cada 6 meses", "A cada 12 meses"])

        await adapter._rate_increase(por_hora)

        assert await por_hora.evaluate("window.__escolhida") is None
        assert avisos, "falhar em silêncio é o modo de falha que custou os envios"
        assert "A cada 6 meses" in avisos[0] and "A cada 12 meses" in avisos[0]

    async def test_o_dropdown_nao_fica_aberto_por_cima_do_resto(
        self, por_hora, adapter
    ):
        """Um menu aberto atrapalharia o preenchimento seguinte — e o próximo
        passo é o dos portfólios, que abre um modal."""
        await self._com_opcoes(por_hora, ["A cada 6 meses"])
        await adapter._rate_increase(por_hora)
        assert await por_hora.locator("[aria-expanded='true']").count() == 0

    async def test_a_secao_nao_existe_no_preco_fechado(self, pagina, adapter):
        """E o adapter tem que pular, não avisar — a maioria das vagas é assim."""
        await adapter._rate_increase(pagina)
        assert await pagina.locator("[data-test='sri-input']").count() == 0

    async def test_o_percentual_nao_e_tocado(self, por_hora, adapter):
        """Com "Never" na frequência, o percentual não tem sentido. Abri-lo
        seria uma interação a mais no formulário sem nada em troca."""
        await self._com_opcoes(por_hora, ["Never"])
        await adapter._rate_increase(por_hora)
        pct = por_hora.locator(
            "[aria-label='How much of an increase do you want?'] "
            "[data-test='dropdown-toggle']"
        )
        assert await pct.get_attribute("aria-expanded") == "false"

    async def test_o_preenchimento_completo_recusa_o_aumento(self, por_hora, adapter):
        """A costura: `_preencher_campos` tem que chamar isto. Sem a chamada, o
        campo volta a ficar intocado e o envio volta a travar."""
        await self._com_opcoes(por_hora, ["Never", "Every 6 months"])
        await adapter._preencher_campos(por_hora, draft(bid_amount=45.0))
        assert await por_hora.evaluate("window.__escolhida") == "Never"


class TestPortfoliosDoPerfil:
    """A leitura dos portfólios no PERFIL, contra `upwork_perfil_portfolio.html`.

    Mudou de lugar em 09/09/2026, e não por estética. A versão anterior abria o
    formulário de proposta de um projeto qualquer — o jeito da Workana, onde os
    portfólios SÓ existem lá dentro. Na Upwork isso quebrou: ela RECUSA abrir o
    formulário quando o saldo não cobre a vaga e mostra um modal "Buy Connects"
    no lugar. Ler portfólios passou a depender de ter connects para uma operação
    que não gasta nenhum.

    ⚠️ A prateleira é PAGINADA — três por vez, "Current page 1 of 2". Ler só a
    primeira página devolveria metade da lista, e a metade que falta sumiria sem
    erro nenhum.
    """

    @pytest_asyncio.fixture
    async def perfil(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_perfil_portfolio.html").read_text(encoding="utf-8")
            )
            yield p
            await navegador.close()

    async def test_le_os_titulos_da_pagina(self, perfil, adapter):
        css = adapter.sel.chain("profile", "portfolio_item")[0]
        itens = perfil.locator(css)
        assert await itens.count() == 3, "a prateleira mostra três por vez"

        titulo_css = adapter.sel.get("profile", "portfolio_title", default="a")
        nomes = [
            (await itens.nth(i).locator(titulo_css).last.inner_text()).strip()
            for i in range(await itens.count())
        ]
        assert "NVS Tech Demo Video" in nomes
        assert "CoinOTC Presentation" in nomes

    async def test_um_link_por_cartao_e_ele_e_o_titulo(self, perfil, adapter):
        """Medido: a miniatura é um `<img>`, não um link — então há UM `<a>` por
        cartão e ele é o título.

        O adapter usa `.last` mesmo assim. Com um só link os dois são iguais, e
        `.last` é o que continua certo no dia em que a Upwork envolver a
        miniatura num link — que é a mudança mais provável aqui, e a que faria
        `.first` devolver uma lista de títulos em branco.
        """
        css = adapter.sel.chain("profile", "portfolio_item")[0]
        cartao = perfil.locator(css).first
        assert await cartao.locator("a").count() == 1
        assert (await cartao.locator("a").last.inner_text()).strip() != ""

    async def test_a_paginacao_e_detectada(self, perfil, adapter):
        """Sem paginar, a sincronização traria 3 de 6 — e os 3 que faltam
        sumiriam sem erro."""
        proximo = await first_match(perfil, adapter.sel.chain("profile", "next_page"))
        assert proximo is not None

    async def test_ha_teto_de_paginas(self, adapter):
        """Um "next" que nunca desabilite não pode virar laço infinito."""
        assert int(adapter.sel.get("profile", "max_pages", default=0)) > 0

    async def test_sem_url_recusa_com_motivo(self, adapter):
        """A URL do perfil não é descoberta sozinha: nenhuma listagem tem link
        para ele (conferido nas três capturas), ele fica atrás do menu da
        conta."""
        import pytest as _pytest

        with _pytest.raises(RuntimeError, match="perfil"):
            await adapter.list_portfolios("")


class TestOModalPrecisaSerEsperado:
    """O modal de portfólios é Vue: não existe no DOM antes do clique.

    A primeira versão chamava `first_match` na linha seguinte ao clique, e ele
    devolvia `None` toda vez — a seleção de portfólios simplesmente não
    acontecia, em silêncio.

    O teste contra `upwork_portfolios.html` não pegava porque aquela fixture é o
    modal JÁ ABERTO: carregá-la direto pula justamente o passo que falhava. Aqui
    o modal é injetado com ATRASO, que é o que o site faz.
    """

    async def test_acha_o_modal_que_aparece_depois(self, pagina, adapter):
        """Injeta o modal 600 ms após o clique. Sem espera, isto falha."""
        await pagina.evaluate(
            """() => {
                const card = document.querySelector(
                    "[data-test='highlights-selector'] [data-test='portfolio']"
                );
                card.addEventListener('click', () => {
                    setTimeout(() => {
                        const d = document.createElement('div');
                        d.setAttribute('role', 'dialog');
                        d.className = 'air3-modal air3-modal-highlights-editor';
                        d.innerHTML =
                            "<div id='portfolio' role='tabpanel'><h5>Peça A</h5></div>";
                        document.body.appendChild(d);
                    }, 600);
                });
            }"""
        )

        painel = await adapter._abrir_modal_de_portfolios(pagina)
        assert painel is not None, "não esperou o modal montar"
        assert await painel.locator("h5").count() == 1

    async def test_desiste_quando_o_modal_nunca_vem(self, pagina, adapter):
        """E desiste — não trava. Sem o modal, quem chama avisa e segue."""
        painel = await adapter._abrir_modal_de_portfolios(pagina)
        assert painel is None


class TestOConfirmarPrecisaHabilitar:
    """"Add to highlights" nasce `disabled` e só habilita depois que o Vue
    registra as seleções.

    O sintoma, relatado em 09/09/2026: "está selecionando os portfólios mas não
    está apertando no botão add". Clicar na sequência do último item pegava o
    botão ainda desabilitado — o Playwright espera por "clicável", estoura o
    timeout e levanta. A proposta seguia com os portfólios marcados NA TELA mas
    não aplicados, porque o modal nunca era confirmado.

    A fixture não pegava: nela nada é clicável de verdade (o Vue não roda), e o
    botão está desabilitado do começo ao fim. É o mesmo limite que escondeu a
    falta de espera pelo modal.
    """

    @pytest_asyncio.fixture
    async def modal(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_portfolios.html").read_text(encoding="utf-8")
            )
            yield p
            await navegador.close()

    async def test_o_botao_nasce_desabilitado(self, modal, adapter):
        """A premissa. Se um dia nascer habilitado, a espera vira inofensiva —
        mas o teste abaixo deixa de provar o que promete."""
        botao = await first_match(
            modal, adapter.sel.chain("proposal", "highlights_confirm")
        )
        assert await botao.is_disabled()

    async def test_o_clique_no_confirmar_ACONTECE(self, modal, adapter):
        """O que importa: o clique PEGOU — não que o botão tenha habilitado.

        A primeira versão deste teste checava `is_disabled()` depois, e passava
        com o código quebrado: o botão habilitava sozinho pelo `setTimeout`,
        independente de o app ter clicado. Um teste que não discrimina é pior
        que nenhum, porque dá confiança.

        Aqui um ouvinte de verdade registra o clique. `human_click` clica por
        COORDENADA (`page.mouse.click`), e num botão desabilitado o navegador
        ignora o clique sem levantar nada — era exatamente esse o silêncio.
        """
        await modal.evaluate(
            """() => {
                const b = document.querySelector(
                    '.air3-modal-footer button.air3-btn-primary'
                );
                window.__cliques = 0;
                b.addEventListener('click', () => { window.__cliques += 1; });
                // 3s: MAIS que o tempo natural de marcar um item. Com 700ms o
                // teste passava até com o código quebrado, porque a marcação
                // sozinha já consumia esse tempo.
                setTimeout(() => b.removeAttribute('disabled'), 3000);
            }"""
        )
        marcados = await adapter._selecionar_portfolios(modal, ["NVS Tech Demo Video"])
        assert marcados == 1

        # `>= 1`, e não `== 1`: o modal deste teste nunca fecha, então a
        # verificação de sucesso dispara a segunda tentativa e o clique sai
        # duas vezes. Exigir exatamente um transformaria a repetição — que é o
        # comportamento desejado — em falha.
        assert await modal.evaluate("() => window.__cliques") >= 1, (
            "o confirmar não foi clicado"
        )

    async def test_desiste_e_AVISA_se_nunca_habilitar(self, modal, adapter, monkeypatch):
        """Antes isto ia só para o log. Um portfólio que não foi aplicado é uma
        proposta diferente da que você aprovou — precisa aparecer na tela."""
        avisos = []

        async def espiao(msg, level="info"):
            avisos.append((msg, level))

        monkeypatch.setattr("freela.platforms.upwork.bus.log", espiao)

        await adapter._selecionar_portfolios(modal, ["NVS Tech Demo Video"])
        # O que o aviso PRECISA dizer: que os portfólios não foram aplicados.
        # Uma proposta sem as peças que você escolheu é uma proposta diferente
        # da que você aprovou.
        assert any("não aplicados" in m.lower() for m, _ in avisos), avisos
        assert any(nivel == "warn" for _, nivel in avisos)


class TestConfirmarVerificaEInsiste:
    """O clique por coordenada não tem como dizer se acertou.

    `human_click` usa `page.mouse.click(x, y)` — de propósito, para não acertar
    sempre o centro exato do botão. O preço é que ele erra em SILÊNCIO: ponto
    fora da viewport, coberto por um popper, ou num elemento que não aceita o
    clique, e o navegador simplesmente ignora sem levantar nada.

    Duas hipóteses sobre por que o "Add to highlights" não pegava já falharam
    (09/09/2026). Em vez de uma terceira, o código passou a VERIFICAR o
    resultado — o modal fechar — e a insistir com o clique comum do Playwright,
    que reclama quando algo intercepta o ponteiro.
    """

    @pytest_asyncio.fixture
    async def modal(self):
        async with async_playwright() as pw:
            navegador = await pw.chromium.launch(headless=True)
            p = await navegador.new_page()
            await p.set_content(
                (FIXTURES / "upwork_portfolios.html").read_text(encoding="utf-8")
            )
            # O Vue não roda aqui: o botão nasce `disabled` e ficaria assim.
            # Habilitá-lo ao marcar é o que o site faz.
            await p.evaluate(
                """() => {
                    const b = document.querySelector(
                        '.air3-modal-footer button.air3-btn-primary'
                    );
                    b.removeAttribute('disabled');
                }"""
            )
            yield p
            await navegador.close()

    async def test_o_modal_fechando_e_o_sinal_de_sucesso(self, modal, adapter):
        await modal.evaluate(
            """() => {
                const b = document.querySelector(
                    '.air3-modal-footer button.air3-btn-primary'
                );
                const dlg = document.querySelector('[role=dialog]');
                b.addEventListener('click', () => { dlg.remove(); });
            }"""
        )
        await adapter._selecionar_portfolios(modal, ["NVS Tech Demo Video"])
        assert await adapter._modal_fechou(modal) is True

    async def test_insiste_quando_o_primeiro_clique_nao_pega(self, modal, adapter):
        """O caso que motivou: o primeiro clique não registra e nada avisa.

        Aqui o botão ignora o primeiro e só fecha no segundo — se o app não
        verificasse e insistisse, o modal ficaria aberto e os portfólios
        marcados mas não aplicados.
        """
        await modal.evaluate(
            """() => {
                const b = document.querySelector(
                    '.air3-modal-footer button.air3-btn-primary'
                );
                const dlg = document.querySelector('[role=dialog]');
                window.__n = 0;
                b.addEventListener('click', () => {
                    window.__n += 1;
                    if (window.__n >= 2) dlg.remove();
                });
            }"""
        )
        await adapter._selecionar_portfolios(modal, ["NVS Tech Demo Video"])

        assert await modal.evaluate("() => window.__n") >= 2, "não insistiu"
        assert await adapter._modal_fechou(modal) is True

    async def test_avisa_quando_nem_insistindo_pega(self, modal, adapter, monkeypatch):
        """Um portfólio que não foi aplicado é uma proposta diferente da que
        você aprovou. Isso precisa aparecer na tela, não só no log."""
        avisos = []

        async def espiao(msg, level="info"):
            avisos.append((msg, level))

        monkeypatch.setattr("freela.platforms.upwork.bus.log", espiao)

        # O botão nunca fecha o modal, por mais que se clique.
        await adapter._selecionar_portfolios(modal, ["NVS Tech Demo Video"])
        assert any("não aplicados" in m.lower() for m, _ in avisos), avisos


class TestOBotaoMudaComALarguraDaJanela:
    """A Upwork duplica os botões de rodapé em duas variantes por media query.

    Achado pelo Lucas usando (09/09/2026): "quando a janela está dimensionada
    maior o texto do botão é 'Add to highlights', quando está menor é apenas
    'Add'". Medido: acima de ~1000px aparece "Add to highlights"; abaixo,
    "Add N/4" — e a outra fica `display:none`. As DUAS estão no DOM sempre.

    Pegar a primeira do DOM acerta só numa das larguras, e o erro é SILENCIOSO:
    `human_click` clica por coordenada, e num elemento escondido o navegador
    ignora sem levantar nada. Foi assim que o "Add to highlights" deixou de ser
    clicado — o app achava que tinha clicado.

    Este é o mesmo tratamento que `_botao_do_item` já dava aos botões dos itens.
    O rodapé tinha ficado de fora, e por isso a seleção funcionava e a
    confirmação não.
    """

    async def _modal(self, pw, largura: int):
        navegador = await pw.chromium.launch(headless=True)
        p = await navegador.new_page(viewport={"width": largura, "height": 900})
        await p.set_content(
            (FIXTURES / "upwork_portfolios.html").read_text(encoding="utf-8")
        )
        return navegador, p

    @pytest.mark.parametrize("largura", [1400, 900])
    async def test_pega_sempre_o_botao_visivel(self, adapter, largura):
        async with async_playwright() as pw:
            navegador, p = await self._modal(pw, largura)
            try:
                alvo = await adapter._primeiro_visivel(
                    p, adapter.sel.chain("proposal", "highlights_confirm")
                )
                assert alvo is not None
                assert await alvo.is_visible(), (
                    f"a {largura}px pegou o botão escondido"
                )
            finally:
                await navegador.close()

    async def test_janela_estreita_pega_o_Add_e_nao_o_Add_to_highlights(self, adapter):
        """A largura em que o bug aparecia."""
        async with async_playwright() as pw:
            navegador, p = await self._modal(pw, 900)
            try:
                alvo = await adapter._primeiro_visivel(
                    p, adapter.sel.chain("proposal", "highlights_confirm")
                )
                texto = (await alvo.inner_text()).strip().lower()
                assert texto.startswith("add")
                assert "to highlights" not in texto, (
                    "pegou a variante de desktop, que está escondida aqui"
                )
            finally:
                await navegador.close()

    async def test_o_clique_pega_com_a_janela_estreita(self, adapter):
        """O teste ponta a ponta do bug: com a janela estreita, o confirmar tem
        que ser efetivamente clicado."""
        async with async_playwright() as pw:
            navegador, p = await self._modal(pw, 900)
            try:
                await p.evaluate(
                    """() => {
                        document
                            .querySelectorAll('.air3-modal-footer button.air3-btn-primary')
                            .forEach(b => b.removeAttribute('disabled'));
                        window.__cliques = 0;
                        const dlg = document.querySelector('[role=dialog]');
                        document
                            .querySelectorAll('.air3-modal-footer button.air3-btn-primary')
                            .forEach(b => b.addEventListener('click', () => {
                                window.__cliques += 1;
                                dlg.remove();
                            }));
                    }"""
                )
                await adapter._selecionar_portfolios(p, ["NVS Tech Demo Video"])
                assert await p.evaluate("() => window.__cliques") >= 1, (
                    "o confirmar não foi clicado com a janela estreita"
                )
            finally:
                await navegador.close()


class TestOEnvioTAMBEMAprende:
    """O envio lê os dropdowns, não só o "Conferir no site".

    Enquanto o aprendizado morava só em `prepare_in_browser`, quem escoasse a
    fila direto nunca populava `upwork_duration_options` e as duas do aumento
    programado — os campos ficavam vazios na tela de enfileirar PARA SEMPRE,
    com um texto de ajuda mandando usar um botão que ele não precisa usar.

    O que este teste prende é a costura, não o preenchimento: quem preenche já
    tem os testes acima. Aqui a pergunta é só se `send_proposal` chama a
    leitura e devolve o que ela leu — as três linhas que faltavam.
    """

    @pytest.fixture
    def envio(self, pagina, adapter, monkeypatch):
        leituras: list[str] = []

        @asynccontextmanager
        async def sessao(*_a, **_kw):
            yield pagina

        async def sem_preencher(_page, _draft):
            return None

        async def ler(_page):
            leituras.append("leu")
            return {"upwork_rate_increase_every_options": ["Every 6 months"]}

        async def submeter(_page, _draft):
            return ProposalResult(ok=True, message="enviada", connects_spent=9)

        monkeypatch.setattr(upwork_mod.browser, "session", sessao)
        monkeypatch.setattr(adapter, "_preencher", sem_preencher)
        monkeypatch.setattr(adapter, "ler_opcoes_dos_dropdowns", ler)
        monkeypatch.setattr(adapter, "_submit", submeter)
        return leituras

    async def test_o_resultado_do_envio_carrega_o_que_aprendeu(self, adapter, envio):
        resultado = await adapter.send_proposal(draft())

        assert resultado.ok, "a costura não pode mudar o desfecho do envio"
        assert resultado.connects_spent == 9, "nem o custo lido do botão"
        assert resultado.discovered_options == {
            "upwork_rate_increase_every_options": ["Every 6 months"]
        }
        assert envio == ["leu"], "leu uma vez, e só"

    async def test_recusa_antes_de_preencher_nao_le_nada(
        self, adapter, envio, monkeypatch
    ):
        """Sem formulário aberto não há dropdown — e a recusa tem que chegar
        intacta, com o motivo dela e não com um dicionário vazio por cima."""

        async def recusa(_page, _draft):
            return ProposalResult(ok=False, message="a vaga tem perguntas")

        monkeypatch.setattr(adapter, "_preencher", recusa)

        resultado = await adapter.send_proposal(draft())

        assert resultado.ok is False
        assert resultado.message == "a vaga tem perguntas"
        assert envio == []
