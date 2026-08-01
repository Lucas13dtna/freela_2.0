"""Testes do parser da Workana contra o HTML REAL do site (golden file).

O fixture `workana_listing.html` foi capturado da Workana logada
(`scripts/capture_fixture.py workana --login`). Os testes carregam esse HTML com
`page.set_content()` e rodam o MESMO `parse_listing` que roda em produção, com o
mesmo motor de seletores.

Quando a Workana mudar o layout, estes testes quebram — em vez de o app
silenciosamente parar de achar projetos, que era o comportamento do v1.

As asserções são deliberadamente ESTRUTURAIS (todo lead tem título completo,
orçamento coerente, dossiê do cliente) em vez de amarradas a anúncios
específicos, que somem da listagem em poucos dias.
"""

from __future__ import annotations

from pathlib import Path

import pytest_asyncio
from patchright.async_api import async_playwright

from freela.platforms.workana import WorkanaAdapter

FIXTURE = Path(__file__).parent / "fixtures" / "workana_listing.html"


@pytest_asyncio.fixture(scope="module")
async def page():
    async with async_playwright() as pw:
        browser = await pw.chromium.launch(headless=True)
        page = await browser.new_page()
        await page.set_content(FIXTURE.read_text(encoding="utf-8"))
        yield page
        await browser.close()


@pytest_asyncio.fixture(scope="module")
async def leads(page):
    return await WorkanaAdapter().parse_listing(page)


class TestEncontraLeads:
    async def test_extrai_a_pagina_inteira(self, leads):
        # A listagem da Workana traz ~20 projetos por página.
        assert len(leads) >= 15

    async def test_todo_lead_tem_identidade(self, leads):
        for lead in leads:
            assert lead.title, "lead sem título"
            assert lead.url.startswith("https://www.workana.com/job/"), lead.url
            assert lead.external_id, "lead sem external_id"

    async def test_external_id_e_unico(self, leads):
        ids = [lead.external_id for lead in leads]
        assert len(ids) == len(set(ids)), "external_id duplicado — dedupe quebraria"


class TestTituloCompleto:
    async def test_nenhum_titulo_vem_truncado(self, leads):
        # A Workana trunca o texto VISÍVEL do título ("...para E-commerc...").
        # O parser lê o atributo `title`, que traz o texto inteiro.
        truncados = [lead.title for lead in leads if lead.title.endswith("...")]
        assert not truncados, f"títulos truncados: {truncados}"

    async def test_titulos_tem_tamanho_plausivel(self, leads):
        assert all(len(lead.title) > 15 for lead in leads)


class TestOrcamento:
    async def test_todo_lead_tem_orcamento_legivel(self, leads):
        sem_orcamento = [
            lead.title for lead in leads if lead.budget_min is None and lead.budget_max is None
        ]
        assert not sem_orcamento, f"orçamento ilegível em: {sem_orcamento}"

    async def test_minimo_nunca_e_maior_que_o_maximo(self, leads):
        # O bug do milhar brasileiro fazia "R$ 500 - 1.300" virar (1.3, 500.0),
        # invertendo a faixa e envenenando o scoring e a sugestão de preço.
        for lead in leads:
            if lead.budget_min is not None and lead.budget_max is not None:
                assert lead.budget_min <= lead.budget_max, f"faixa invertida: {lead.budget_raw}"

    async def test_valores_em_reais_tem_ordem_de_grandeza_plausivel(self, leads):
        # Se o milhar virasse decimal, apareceriam orçamentos de "R$ 2,50".
        for lead in leads:
            valor = lead.budget_max or lead.budget_min
            assert valor is None or valor >= 50, f"orçamento suspeito: {lead.budget_raw} -> {valor}"


class TestFrescorEConcorrencia:
    async def test_toda_data_e_interpretada(self, leads):
        # A Workana escreve "Agora mesmo" e "Há quase uma hora" — sem dígito.
        # Frescor é a alavanca nº1, não pode ficar nulo.
        sem_data = [lead.title for lead in leads if lead.posted_at is None]
        assert not sem_data, f"data ilegível em: {sem_data}"

    async def test_numero_de_propostas_concorrentes(self, leads):
        sem_bids = [lead.title for lead in leads if lead.bids_count is None]
        assert not sem_bids, f"nº de propostas ilegível em: {sem_bids}"
        assert all(lead.bids_count >= 0 for lead in leads)


class TestDossieDoCliente:
    """A reputação do cliente vive escondida no `data-content` do card.

    É o sinal mais forte que a Workana oferece — e o v1 ignorava por completo.
    """

    async def test_todo_lead_traz_a_taxa_de_pagamento(self, leads):
        sem_dossie = [lead.title for lead in leads if lead.client_paid_percent is None]
        assert not sem_dossie, f"dossiê não extraído em: {sem_dossie}"

    async def test_taxa_de_pagamento_e_percentual_valido(self, leads):
        assert all(0 <= lead.client_paid_percent <= 100 for lead in leads)

    async def test_pagos_nunca_excedem_publicados(self, leads):
        for lead in leads:
            assert lead.client_projects_paid <= lead.client_projects_posted, lead.title

    async def test_nota_do_cliente(self, leads):
        assert all(0 <= lead.client_rating <= 5 for lead in leads)

    async def test_pais(self, leads):
        assert all(lead.client_country for lead in leads)


class TestSkills:
    async def test_leads_trazem_as_tags_da_workana(self, leads):
        # Sinal gratuito e forte para o scoring e para o casamento de portfólio.
        com_skills = [lead for lead in leads if lead.skills]
        assert len(com_skills) >= len(leads) * 0.8

    async def test_skills_sao_textos_limpos(self, leads):
        for lead in leads:
            for skill in lead.skills:
                assert skill.strip() == skill
                assert len(skill) > 1


class TestDescricao:
    async def test_descricao_nao_e_corroida_pelo_bug_do_strip(self, leads):
        # O v1 usava str.strip("... Ver mais detalhes"), que remove QUALQUER
        # caractere daquele conjunto das pontas — comendo letras do texto.
        for lead in leads:
            assert lead.description, f"descrição vazia em {lead.title}"
            assert "Ver mais detalhes" not in lead.description
