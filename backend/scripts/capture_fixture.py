"""Captura o HTML real de uma plataforma e salva como golden file.

    python scripts/capture_fixture.py workana --login

O `--login` abre o navegador VISÍVEL para você entrar na conta. O login fica
salvo no perfil persistente, então só é preciso fazer isso uma vez.

Depois de capturar, os testes em `tests/test_workana_parser.py` passam a rodar
contra o HTML de verdade — e vão quebrar (de propósito) quando a Workana mudar
o layout, em vez de o app silenciosamente parar de achar projetos.

Nota: o arquivo capturado é a SUA página logada. Confira antes de versionar se
não há dado pessoal que você não queira commitar.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freela.browser import browser  # noqa: E402
from freela.platforms import selectors  # noqa: E402
from freela.platforms.base import SearchFilters  # noqa: E402
from freela.platforms.workana import WorkanaAdapter  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


async def capture(platform: str, login: bool) -> int:
    if platform != "workana":
        print(f"plataforma ainda não suportada: {platform}")
        return 1

    adapter = WorkanaAdapter()
    sel = selectors.load(platform)
    url = adapter.search_url(SearchFilters())

    await browser.start()
    try:
        async with browser.session("capturar fixture") as page:
            await page.goto(url, wait_until="domcontentloaded")

            logged_out = await page.locator(sel.get("meta", "logged_out_marker")).count() > 0
            if logged_out:
                if not login:
                    print(
                        "Você não está logado na Workana.\n"
                        "Rode com --login para abrir o navegador e entrar na conta:\n"
                        "    python scripts/capture_fixture.py workana --login"
                    )
                    return 2
                print("\nO navegador abriu. Faça login na Workana e volte aqui.")
                input("Pressione ENTER quando estiver logado... ")
                await page.goto(url, wait_until="domcontentloaded")

            await page.wait_for_timeout(1500)
            html = await page.content()

            FIXTURES.mkdir(parents=True, exist_ok=True)
            destino = FIXTURES / f"{platform}_listing.html"
            destino.write_text(html, encoding="utf-8")

            leads = await adapter.parse_listing(page)
            print(f"\nHTML salvo em: {destino}  ({len(html):,} bytes)")
            print(f"O parser encontrou {len(leads)} leads nessa página:\n")
            for lead in leads[:5]:
                bids = f"{lead.bids_count} propostas" if lead.bids_count is not None else "?"
                print(f"  · {lead.title[:56]:<56} | {lead.budget_raw[:22]:<22} | {bids}")
            if len(leads) > 5:
                print(f"  ... e mais {len(leads) - 5}")

            if not leads:
                print(
                    "\nATENÇÃO: nenhum lead foi extraído. Provavelmente a Workana mudou o\n"
                    "HTML. Abra o arquivo salvo, encontre os novos seletores e atualize\n"
                    "  src/freela/platforms/selectors/workana.yaml"
                )
                return 3
            return 0
    finally:
        await browser.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Captura HTML real como golden file.")
    parser.add_argument("platform", choices=["workana"])
    parser.add_argument("--login", action="store_true", help="abre o navegador visível para login")
    args = parser.parse_args()
    return asyncio.run(capture(args.platform, args.login))


if __name__ == "__main__":
    raise SystemExit(main())
