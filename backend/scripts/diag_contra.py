"""Diagnóstico da busca no Contra: o que chegou pela rede e o que está na tela.

"0 vagas" no Contra tem causas indistinguíveis de fora: sessão caída (o HTML
servido é sempre o de log-in), a consulta do feed renomeada, o formato da
resposta mudado. Este script abre o feed UMA vez, pelo mesmo caminho da busca
do app, e conta cada coisa separadamente.

    python scripts/diag_contra.py

Precisa do app FECHADO: o perfil do navegador tem lock exclusivo.
"""

from __future__ import annotations

import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freela.browser import browser  # noqa: E402
from freela.platforms.base import SearchFilters  # noqa: E402
from freela.platforms.contra import ContraAdapter, parse_feed  # noqa: E402


async def main() -> int:
    adapter = ContraAdapter()
    op = adapter.sel.get("api", "feed_operation")
    vistas: list[str] = []

    await browser.start(offscreen=False)
    try:
        async with browser.session("diagnostico", platform="contra") as page:
            # Toda operação GraphQL que passar, para o caso de o nome ter mudado.
            page.on(
                "response",
                lambda r: vistas.append(r.url.split("operationName=")[1])
                if "operationName=" in r.url
                else None,
            )
            url = adapter.search_url(SearchFilters())
            print(f"\nabrindo: {url}")
            try:
                async with page.expect_response(adapter._e_do_feed, timeout=30_000) as info:
                    await page.goto(url, wait_until="domcontentloaded")
                resposta = await info.value
                payload = await resposta.json()
                leads = parse_feed(payload, adapter.sel.get("meta", "base_url"))
                print(f"feed pela rede : HTTP {resposta.status}, {len(leads)} vagas")
                for lead in leads[:5]:
                    print(f"  · {lead.title[:60]:60} {lead.budget_raw}")
            except Exception as exc:
                print(f"feed pela rede : NÃO CHEGOU ({type(exc).__name__}: {exc})")

            print(f"sessão ativa   : {await adapter._sessao_ativa(page)}")
            cards = await page.locator(adapter.sel.get("listing", "card")).count()
            print(f"cards na tela  : {cards}")
            print(f"URL final      : {page.url}")
            print(f"\noperações GraphQL vistas ({op} é a do feed):")
            for nome in dict.fromkeys(vistas):
                print(f"  {'->' if nome == op else '  '} {nome}")
        return 0
    finally:
        await browser.stop()


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
