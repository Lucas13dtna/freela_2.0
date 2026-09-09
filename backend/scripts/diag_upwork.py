"""Diagnóstico da busca na Upwork: o que cada seletor casa na página AO VIVO.

Existe porque "0 projetos" tem causas indistinguíveis de fora: layout mudou,
busca sem resultados, sessão caída, conteúdo que renderiza depois. Este script
navega uma vez e conta CADA seletor separadamente, além de salvar o HTML para
comparação com a fixture.

    python scripts/diag_upwork.py

Precisa do app FECHADO: o perfil do navegador tem lock exclusivo.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freela.browser import browser  # noqa: E402
from freela.platforms import selectors  # noqa: E402
from freela.platforms.base import SearchFilters  # noqa: E402
from freela.platforms.upwork import UpworkAdapter  # noqa: E402

DESTINO = Path(__file__).resolve().parents[1] / "tests" / "fixtures" / "upwork_ao_vivo.html"


async def main() -> int:
    adapter = UpworkAdapter()
    sel = selectors.load("upwork")
    url = adapter.search_url(SearchFilters())

    await browser.start(offscreen=False)
    try:
        async with browser.session("diagnostico", platform="upwork") as page:
            print(f"\nabrindo: {url}")
            await page.goto(url, wait_until="domcontentloaded")

            # Amostra ao longo do tempo, sem nenhuma espera esperta no meio:
            # aqui o objetivo é ver o que EXISTE e QUANDO, não passar por
            # obstáculo. Se os cards aparecem só aos 12s, o problema é a espera;
            # se não aparecem nunca, é o seletor.
            css_card = ", ".join(sel.chain("listing", "card"))
            decorrido = 0
            for _ in range(9):
                await page.wait_for_timeout(3000)
                decorrido += 3
                cards = await page.locator(css_card).count()
                print(f"  +{decorrido:>2}s  cards: {cards}")
                if cards:
                    break

            print(f"\nURL final: {page.url}")
            print(f"Título   : {await page.title()}")

            print("\n=== contagem por seletor ===")
            alvos = {
                "card (nosso)": ", ".join(sel.chain("listing", "card")),
                "logado": sel.get("meta", "logged_in_marker"),
                "deslogado": sel.get("meta", "logged_out_marker"),
                "interstitial": ", ".join(
                    sel.get("meta", "interstitial_markers", default=[])
                ),
                "-- alternativas de card --": "",
                "article": "article",
                "[data-test=JobTile]": "[data-test='JobTile']",
                "[data-ev-opening_uid]": "[data-ev-opening_uid]",
                "[data-test*=job]": "[data-test*='job']",
                "[data-ev-sublocation]": "[data-ev-sublocation]",
                "link /jobs/": "a[href^='/jobs/']",
                "posted-on": "[data-test='posted-on']",
                "proposals-tier": "[data-test='proposals-tier']",
            }
            for rotulo, css in alvos.items():
                if not css:
                    print(f"  {rotulo}")
                    continue
                try:
                    print(f"  {rotulo:26} {await page.locator(css).count():>4}")
                except Exception as exc:
                    print(f"  {rotulo:26} erro: {exc}")

            print("\n=== data-ev-sublocation presentes ===")
            valores = await page.evaluate(
                "() => [...new Set([...document.querySelectorAll('[data-ev-sublocation]')]"
                ".map(e => e.getAttribute('data-ev-sublocation')))]"
            )
            print(" ", valores[:20] or "(nenhum)")

            print("\n=== primeiros data-test da pagina ===")
            dts = await page.evaluate(
                "() => [...new Set([...document.querySelectorAll('[data-test]')]"
                ".map(e => e.getAttribute('data-test')))]"
            )
            print(" ", dts[:40] or "(nenhum)")

            html = await page.content()
            DESTINO.write_text(html, encoding="utf-8")
            print(f"\nHTML salvo: {DESTINO}  ({len(html):,} bytes)")
        return 0
    finally:
        await browser.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
