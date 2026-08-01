"""Ensaio de proposta: preenche o formulário e PARA. Não envia.

    python scripts/dryrun_proposal.py

Carregar e preencher o formulário de proposta NÃO gasta conexão — só o envio
final gasta. Este script roda só a metade `_fill_proposal`, deixa o navegador
visível com tudo preenchido, e nunca clica em enviar. Serve para provar que os
seletores e a espera de renderização funcionam no formulário real, sem gastar
nada nem mandar mensagem a ninguém.

Também é a melhor forma de VER o preenchimento humanizado acontecendo: o valor
digitado com cadência irregular, a mensagem colada, os cliques com movimento de
mouse.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freela.browser import browser  # noqa: E402
from freela.platforms.base import ProposalDraft, SearchFilters  # noqa: E402
from freela.platforms.workana import WorkanaAdapter  # noqa: E402


async def main() -> int:
    adapter = WorkanaAdapter()
    await browser.start()  # sempre visível: o Chrome real não roda escondido
    try:
        print("buscando um projeto real...")
        leads = await adapter.search(SearchFilters(pages=1))
        # Pega o primeiro em que ainda não nos candidatamos.
        alvo = next((lead for lead in leads if not lead.already_applied), None)
        if alvo is None:
            print("nenhum projeto disponível para ensaiar.")
            return 1

        print(f"projeto: {alvo.title}")
        print(f"url:     {alvo.url}")
        print("\npreenchendo o formulário (SEM enviar)...")

        # `_fill_proposal` de propósito, e não `send_proposal`: é a metade que
        # não gasta conexão. A sessão fica aberta enquanto você confere.
        async with browser.session("ensaio de proposta") as page:
            await adapter._fill_proposal(  # noqa: SLF001 — o ponto do ensaio
                page,
                ProposalDraft(
                    lead_url=alvo.url,
                    message=(
                        "[ENSAIO] Esta proposta NÃO será enviada. "
                        "Teste de preenchimento."
                    ),
                    bid_amount=1234.0,  # valor óbvio de teste
                    client_name=(alvo.author or "").split()[0],
                    portfolio_refs=[],
                    attachment_names=[],
                ),
            )

            print("\nFormulário preenchido. Confira campo a campo no navegador:")
            print("  - valor deve estar R$ 1234")
            print("  - mensagem, perguntas, prazo preenchidos")
            print("\nNADA foi enviado. Feche quando terminar de conferir.")
            input("ENTER para fechar o navegador... ")
        return 0
    finally:
        await browser.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
