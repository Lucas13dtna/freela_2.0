"""Grava as respostas JSON que o SITE recebe, enquanto você navega.

    python scripts/capture_network.py --url "https://contra.com/jobs?preset=FOR_YOU"

Existe por causa do Contra (24/09/2026). O feed de jobs de lá é montado NO
NAVEGADOR a partir de GraphQL: o HTML servido é a página de log-in, e os cards
que aparecem depois não carregam nem link nem id do job — são `div[role=button]`
que abrem a vaga em aba nova via JavaScript. Nenhuma captura de HTML, por mais
completa, contém a URL de uma vaga. Ela só existe na resposta de rede que
montou a lista.

Então a fixture do Contra é esta: o JSON que o próprio site recebeu, com a
mesma regra das fixtures de HTML — capturado da conta real, nunca escrito de
memória.

Modo de uso, igual ao `capture_raw.py -i`: navegue no Chrome que abriu e, no
terminal, digite um NOME para gravar tudo o que chegou desde a última gravação
em `tests/fixtures/<nome>.json` (e o HTML da aba mais recente em
`<nome>.html`). ENTER vazio encerra.

O que é gravado: URL, método, status, o CORPO da requisição (é nele que vem o
nome da operação GraphQL) e o JSON da resposta. O que NÃO é: cookies e headers
— são a sessão, e uma fixture versionada não pode carregar a chave da conta.
Campos `email` são trocados por um marcador antes de gravar.

Precisa do app FECHADO: o perfil do navegador tem lock exclusivo.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from capture_raw import _abas, _perguntar, _resolver_destino, _salvar  # noqa: E402

from freela.browser import browser  # noqa: E402

#: Só respostas deste domínio interessam; o resto é analytics.
DOMINIO = "contra.com"
REDIGIDO = "<redigido>"


def _redigir(valor):
    """Troca o valor de toda chave `email`, em qualquer profundidade."""
    if isinstance(valor, dict):
        return {
            k: (REDIGIDO if k.lower() == "email" and v else _redigir(v))
            for k, v in valor.items()
        }
    if isinstance(valor, list):
        return [_redigir(v) for v in valor]
    return valor


def _corpo_da_requisicao(request) -> object:
    bruto = request.post_data
    if not bruto:
        return None
    try:
        return json.loads(bruto)
    except ValueError:
        return bruto[:2000]


async def _interativo(url: str | None) -> int:
    gravadas: list[dict] = []

    async def _ao_responder(response) -> None:
        request = response.request
        if request.resource_type not in ("fetch", "xhr"):
            return
        if DOMINIO not in response.url:
            return
        if "json" not in (response.headers.get("content-type") or ""):
            return
        try:
            corpo = await response.json()
        except Exception:
            return  # resposta sem corpo (redirect, 204) ou já descartada
        gravadas.append(
            {
                "url": response.url,
                "method": request.method,
                "status": response.status,
                "frame_url": response.frame.url if response.frame else "",
                "request": _corpo_da_requisicao(request),
                "response": corpo,
            }
        )

    print(
        "\nCaptura de REDE.\n"
        "  · Navegue no Chrome que abriu (role o feed até o fim).\n"
        "  · Digite um NOME e ENTER: grava o que chegou desde a última gravação\n"
        "    em <nome>.json, e o HTML da aba mais recente em <nome>.html.\n"
        "  · ENTER vazio encerra.\n"
        "\nSugestão para o Contra:\n"
        "  contra_feed_net  (feed For You carregado e rolado até o fim)\n"
        "  contra_apply_net (candidatura ENVIADA de verdade, logo após o submit)\n"
    )
    async with browser.session("captura de rede") as page:
        # No CONTEXTO, não na página: a vaga abre em aba nova, e um ouvinte
        # preso à primeira aba não ouviria nada do que acontece lá.
        page.context.on("response", _ao_responder)
        if url:
            print(f"abrindo {url} ...")
            await page.goto(url, wait_until="domcontentloaded")
        await page.bring_to_front()

        while True:
            try:
                nome = (await _perguntar("\nnome (ENTER para sair) > ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not nome:
                break

            destino = _resolver_destino(nome).with_suffix(".json")
            lote, gravadas[:] = list(gravadas), []
            destino.write_text(
                json.dumps(_redigir(lote), ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            alvo = (await _abas(page))[-1]
            tamanho = await _salvar(alvo, destino.with_suffix(".html"))
            print(f"  {len(lote)} resposta(s) -> {destino}")
            print(f"  html ({tamanho:,} bytes) -> {destino.with_suffix('.html')}")
            print(f"  aba: {alvo.url}")
    return 0


async def capture(url: str | None) -> int:
    await browser.start(offscreen=False)
    try:
        return await _interativo(url)
    finally:
        await browser.stop()


def main() -> int:
    parser = argparse.ArgumentParser(description="Grava as respostas JSON do site.")
    parser.add_argument("--url", help="abre esta URL antes de começar")
    args = parser.parse_args()
    return asyncio.run(capture(args.url))


if __name__ == "__main__":
    raise SystemExit(main())
