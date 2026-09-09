"""Parser da Upwork contra o HTML REAL do site (golden file).

`upwork_feed.html` e `upwork_search.html` são as DUAS listagens, capturadas da
conta logada em 08/09/2026. Cada teste roda contra as duas. Os testes a carregam com `page.set_content()` e rodam o MESMO
`parse_listing` que roda em produção, com o mesmo motor de seletores. Quando a
Upwork mudar o layout, estes testes quebram — em vez de o app silenciosamente
parar de achar projetos.

⚠️ A fixture é a BUSCA, e não o feed inicial. Elas têm DOM diferente, e confundir
as duas custou caro: a primeira versão deste parser foi escrita contra uma
captura do feed (`/nx/find-work/`), e na busca (`/nx/search/jobs/`) nenhum
seletor casava — a varredura respondia HTTP 200 com zero projetos, sem erro
nenhum. Se for recapturar, capture a MESMA página que `search_urls.default`
aponta.

As asserções são ESTRUTURAIS (todo lead tem título, id, moeda, orçamento
coerente) em vez de amarradas a anúncios específicos, que somem em dias. As
exceções são os três formatos de dados que a Upwork tem e a Workana não, e onde
ler errado é caro:

* **concorrência em FAIXA** (`"5 to 10"`) — ler o piso faria todo lead ganhar
  pontos de graça em `score_competition`;
* **milhar americano** (`"$3,000"`) — ler 3.0 num projeto de três mil dólares;
* **gasto compacto** (`"$50K+"`) — ler 50 num cliente que gastou cinquenta mil.
"""

from __future__ import annotations

from pathlib import Path

import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.upwork import UpworkAdapter

FIXTURES = Path(__file__).parent / "fixtures"

#: As DUAS listagens, com o número de projetos que cada uma traz.
#:
#: O mesmo parser precisa dar conta das duas: os `data-test` são disjuntos e
#: convivem na mesma cadeia de seletores. Testar só uma foi o erro que deixou a
#: busca devolvendo zero por dois dias.
PAGINAS = {"upwork_feed.html": 30, "upwork_search.html": 10}


@pytest_asyncio.fixture(scope="module", params=sorted(PAGINAS))
async def pagina_e_leads(request):
    arquivo = request.param
    async with async_playwright() as pw:
        navegador = await pw.chromium.launch(headless=True)
        pagina = await navegador.new_page()
        await pagina.set_content((FIXTURES / arquivo).read_text(encoding="utf-8"))
        yield arquivo, await UpworkAdapter().parse_listing(pagina)
        await navegador.close()


@pytest_asyncio.fixture(scope="module")
async def leads(pagina_e_leads):
    return pagina_e_leads[1]


class TestEncontraLeads:
    def test_nenhum_card_foi_perdido_em_silencio(self, pagina_e_leads):
        """`parse_listing` engole card estranho para não derrubar a página — o
        que é certo, e é justamente por isso que a contagem precisa de teste.

        Feed traz 30, busca traz 10. Um número menor aqui é seletor caído; e
        como o parser não levanta, sem esta contagem a queda passaria por
        "não há trabalho".
        """
        arquivo, leads = pagina_e_leads
        assert len(leads) == PAGINAS[arquivo], f"{arquivo}: {len(leads)} projetos"

    def test_todo_lead_tem_titulo(self, leads):
        assert all(lead.title.strip() for lead in leads)

    def test_todo_lead_tem_url_absoluta(self, leads):
        assert all(lead.url.startswith("https://www.upwork.com/jobs/") for lead in leads)


class TestIdentidade:
    def test_todo_lead_tem_id(self, leads):
        assert all(lead.external_id for lead in leads)

    def test_ids_sao_unicos(self, leads):
        """O `UniqueConstraint(platform_id, external_id)` depende disto."""
        ids = [lead.external_id for lead in leads]
        assert len(set(ids)) == len(ids)

    def test_o_id_tem_o_formato_do_ciphertext(self, leads):
        """`~02` + o uid do card.

        É a invariante que permite trocar scraping por API oficial sem duplicar
        a lista: a API devolve esse mesmo número. Um formato diferente aqui e a
        troca de fonte ressuscitaria todo lead já dispensado.
        """
        for lead in leads:
            assert lead.external_id.startswith("~02"), lead.external_id
            assert lead.external_id[3:].isdigit(), lead.external_id

    def test_o_id_bate_com_a_url(self, leads):
        """O uid do atributo e o da URL são o mesmo número — se divergirem, um
        dos dois está lendo o card errado."""
        for lead in leads:
            assert lead.external_id in lead.url, f"{lead.external_id} não está em {lead.url}"


class TestMoedaEOrcamento:
    def test_tudo_em_dolar(self, leads):
        assert all(lead.currency == "USD" for lead in leads)

    def test_projeto_de_valor_fechado_tem_valor(self, leads):
        fixos = [x for x in leads if not x.budget_hourly]
        assert fixos, "nenhum fixed-price — o seletor de job_type caiu"
        assert all(x.budget_min is not None for x in fixos)

    def test_o_milhar_americano_nao_vira_centavos(self, leads):
        """O bug que motivou a Fase 1: "$3,000" lido como 3.0.

        Metade dos cards traz valor nesse formato. Um projeto de US$ 5.000 seria
        reprovado por `min_acceptable_price` como se valesse cinco dólares.
        """
        # Condicional: nem toda captura tem um valor grande. O caso puro está
        # travado em `test_money.py`; aqui é a checagem de ponta a ponta, e ela
        # só vale quando a fixture do dia oferece o formato.
        grandes = [x for x in leads if not x.budget_hourly and "," in x.budget_raw]
        for lead in grandes:
            assert lead.budget_min >= 1000, f"{lead.budget_raw} -> {lead.budget_min}"

    def test_minimo_nunca_passa_do_maximo(self, leads):
        for lead in leads:
            if lead.budget_min is not None and lead.budget_max is not None:
                assert lead.budget_min <= lead.budget_max

    def test_por_hora_e_detectado(self, leads):
        """Metade da listagem é por hora; se nenhum for, o seletor caiu."""
        assert any(x.budget_hourly for x in leads)

    def test_por_hora_nao_inventa_valor_fechado(self, leads):
        """O card de projeto por hora traz a DURAÇÃO, não a taxa. Ler a duração
        como preço daria "3 to 6 months" virando um orçamento de 3 a 6."""
        for lead in leads:
            if lead.budget_hourly:
                assert lead.budget_min is None and lead.budget_max is None


class TestConcorrencia:
    def test_quase_toda_vaga_tem_numero_de_propostas(self, leads):
        """Alguns cards não trazem a faixa de propostas — é lícito, e o campo
        aceita None. O que não pode é a MAIORIA vir vazia: aí o seletor caiu."""
        com = sum(1 for lead in leads if lead.bids_count is not None)
        assert com >= len(leads) * 0.8, f"só {com} de {len(leads)} com propostas"

    def test_le_o_TETO_da_faixa(self, leads):
        """`"5 to 10"` tem que virar 10, não 5.

        `score_competition` PREMIA pouca concorrência. Lendo o piso, todo lead
        da Upwork ganharia pontos de graça e um projeto com cinquenta propostas
        subiria na lista — e ali cada tentativa custa 9 connects.
        """
        # Os TETOS das faixas que a Upwork usa. A lista saiu da fixture real e
        # é maior do que a primeira versão deste teste supunha — havia um
        # "10 to 15" que eu não conhecia. O parser leu 15 certo; a expectativa
        # é que estava incompleta.
        TETOS = {5, 10, 15, 20, 50, None}
        adapter_leu = {x.bids_count for x in leads}
        assert adapter_leu <= TETOS, f"valores fora das faixas conhecidas: {adapter_leu - TETOS}"

    def test_ninguem_ficou_com_o_piso_de_uma_faixa(self, leads):
        """Nenhum valor pode cair no INTERIOR de uma faixa.

        "5 to 10" lido pela metade daria 5, que é um teto válido e passaria
        despercebido. Mas "10 to 15" lido pela metade daria 10 — também válido.
        O que denuncia leitura de piso é um valor que não é teto de faixa
        nenhuma, e é isso que o teste acima cobre. Aqui fica o caso mais
        grosseiro: um número que não existe em faixa alguma.
        """
        assert not [x for x in leads if x.bids_count and 21 <= x.bids_count <= 49]


class TestDataDePublicacao:
    def test_toda_vaga_tem_data(self, leads):
        """A Upwork escreve "yesterday" sem número, e o parser antigo devolvia
        None — o lead perderia todo o modificador de frescor."""
        assert all(lead.posted_at is not None for lead in leads)

    def test_nenhuma_data_no_futuro(self, leads):
        from datetime import datetime, timedelta

        limite = datetime.now() + timedelta(minutes=1)
        assert all(lead.posted_at <= limite for lead in leads)


class TestDossieDoCliente:
    def test_a_nota_sai_do_widget_de_estrelas(self, leads):
        """`client-feedback` vem VAZIO; a nota está em "Rating is 4.8 out of 5."."""
        com_nota = [x for x in leads if x.client_rating is not None]
        assert com_nota, "nenhuma nota lida — o seletor de estrelas caiu"
        assert all(0 <= x.client_rating <= 5 for x in com_nota)

    def test_o_gasto_entende_o_sufixo(self, leads):
        """"$100K+ spent" tem que virar 100000, não 100."""
        gastos = [x.client_projects_paid for x in leads if x.client_projects_paid]
        assert gastos, "nenhum gasto lido"
        assert max(gastos) >= 1000, f"maior gasto foi {max(gastos)} — sufixo ignorado"

    def test_pagamento_verificado_vira_sinal_de_confianca(self, leads):
        """Sem verificação o valor é None, e não 0.0: "não sei" e "não paga"
        são coisas diferentes, e o autopilot leria 0.0 como reprovação."""
        for lead in leads:
            assert lead.client_paid_percent in (None, 100.0)

    def test_nao_da_todo_cliente_por_verificado(self, leads):
        """O elemento `payment-verified` existe MESMO quando não é verificado —
        só o texto muda. Tratar a presença dele como confirmação faria o portão
        de reputação do autopilot aprovar qualquer um."""
        assert any(x.client_paid_percent is None for x in leads), (
            "nenhum cliente não-verificado: o parser está lendo a presença do "
            "elemento em vez do texto"
        )

    def test_a_maioria_tem_pais(self, leads):
        assert sum(1 for x in leads if x.client_country) >= len(leads) * 0.8


class TestTags:
    def test_a_maioria_tem_skills(self, leads):
        assert sum(1 for x in leads if x.skills) >= len(leads) * 0.8

    def test_skills_nao_vazam_para_o_titulo(self, leads):
        """O bug de 07/09/2026: `a[href*='/jobs/']` casava os links de SKILL
        (`/nx/search/jobs/?ontology_skill_uid=`) junto com o do projeto, e todo
        card falhava com "strict mode violation"."""
        for lead in leads:
            assert lead.title not in lead.skills


class TestOEnvioExiste:
    """A Fase 6 chegou: `send_proposal` preenche e envia de verdade.

    Este arquivo antes afirmava o contrário — que o envio recusava com
    instrução, porque a Fase 5 só buscava. A afirmação era certa até o
    formulário ser implementado; mantê-la agora seria o teste mentindo sobre o
    app. O que sobrevive daquela ideia é a RECUSA COM MOTIVO, que continua
    valendo para as vagas com perguntas de triagem (ver
    `test_upwork_formulario.py`).

    O preenchimento campo a campo é testado lá, contra o HTML real do
    formulário. Aqui só se prova que a superfície existe e que o adapter oferece
    o caminho de conferência.
    """

    def test_tem_envio_e_conferencia(self):
        adapter = UpworkAdapter()
        assert callable(adapter.send_proposal)
        # `prepare_in_browser` é o que torna a validação barata: preenche tudo e
        # entrega a janela sem clicar em enviar. A 9 connects por tentativa e um
        # saldo de 32, descobrir um seletor errado pelo caminho do envio custaria
        # um terço do saldo por erro.
        assert callable(adapter.prepare_in_browser)

    def test_os_seletores_do_formulario_existem(self):
        """Um YAML sem a seção `proposal` faria todo preenchimento virar `None`
        silenciosamente — o formulário abriria vazio e o envio falharia com
        "faltou um campo obrigatório", sem dizer qual."""
        sel = UpworkAdapter().sel
        for chave in ("form_ready", "message", "amount", "submit"):
            assert sel.chain("proposal", chave), f"cadeia vazia: {chave}"
