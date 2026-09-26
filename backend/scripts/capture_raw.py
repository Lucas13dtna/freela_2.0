"""Captura o HTML de uma página QUALQUER, sem depender de seletor nenhum.

    python scripts/capture_raw.py                          # modo interativo
    python scripts/capture_raw.py --url "..." --out x.html # captura única

Existe porque `capture_fixture.py` NÃO serve para o primeiro contato com uma
plataforma nova: ele chama `adapter.search_url()`, lê `meta.logged_out_marker`
do YAML e roda `adapter.parse_listing(page)` — ou seja, exige que o adapter e os
seletores JÁ EXISTAM. Para a Workana funciona, porque tudo já existe. Para uma
plataforma nova é um ovo-e-galinha: seria preciso ter os seletores para capturar
o HTML de onde os seletores serão lidos.

Este script quebra o ciclo sendo burro de propósito: abre o navegador, deixa
você chegar onde quiser, e despeja `page.content()`. Nenhum parser, nenhum YAML,
nenhum adapter.

O MODO INTERATIVO é o que se usa na prática. Fazer login uma vez e capturar as
cinco superfícies da Upwork (listagem, projeto, connects, formulário, formulário
com perguntas) em cinco execuções separadas significaria cinco subidas do Chrome
e cinco verificações de sessão — que é exatamente o tipo de repetição que a
plataforma conta.

⚠️ O arquivo salvo é a SUA página logada. Antes de versionar, confira que não há
dado que você não queira commitar — na Upwork isso inclui nome de clientes,
saldo de connects e histórico de candidaturas.
"""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from freela.browser import browser  # noqa: E402

FIXTURES = Path(__file__).resolve().parents[1] / "tests" / "fixtures"


async def _perguntar(prompt: str) -> str:
    """`input()` numa thread, para o event loop continuar girando.

    Chamado direto, o `input()` bloqueia o loop do asyncio — e com o loop parado
    o cliente do Playwright para de responder ao protocolo do Chrome. O navegador
    fica esperando a confirmação de eventos que ninguém vai dar, e A PÁGINA NÃO
    CARREGA enquanto o terminal espera você digitar. O sintoma não parece um
    problema de terminal, e é exatamente isso.
    """
    return await asyncio.to_thread(input, prompt)


def _resolver_destino(nome: str) -> Path:
    """Nome solto vai para tests/fixtures/; caminho explícito é respeitado."""
    caminho = Path(nome)
    if caminho.suffix != ".html":
        caminho = caminho.with_suffix(".html")
    if caminho.is_absolute() or len(caminho.parts) > 1:
        return caminho
    return FIXTURES / caminho


async def _salvar(page, destino: Path) -> int:
    html = await page.content()
    destino.parent.mkdir(parents=True, exist_ok=True)
    destino.write_text(html, encoding="utf-8")
    return len(html)


async def _capturar_uma(url: str | None, saida: str, pausa: bool) -> int:
    destino = _resolver_destino(saida)
    async with browser.session("captura crua") as page:
        if url:
            await page.goto(url, wait_until="domcontentloaded")
        if pausa:
            await page.bring_to_front()
            print("\nO navegador está aberto. Faça login e/ou navegue até a página.")
            await _perguntar("Pressione ENTER para capturar... ")
        await page.wait_for_timeout(1500)
        tamanho = await _salvar(page, destino)
        url_final = page.url

    print(f"\nSalvo: {destino}  ({tamanho:,} bytes)")
    print(f"URL:   {url_final}")
    return 0


async def _abas(page):
    """As abas abertas AGORA, ignorando as em branco.

    Existe porque a Upwork abre a página do projeto e o formulário de proposta
    em ABA NOVA. Capturando só a `page` da sessão, três capturas seguidas saíram
    idênticas — todas a listagem — e a diferença não aparece em lugar nenhum do
    HTML, só no <title>. Uma captura errada que se parece com uma certa é pior
    do que uma que falha.
    """
    vivas = [p for p in page.context.pages if not p.is_closed()]
    return [p for p in vivas if p.url and p.url != "about:blank"] or vivas


async def _listar(page) -> None:
    abas = await _abas(page)
    print("\nabas abertas:")
    for i, aba in enumerate(abas):
        marca = "<- mais recente" if i == len(abas) - 1 else ""
        titulo = (await aba.title())[:38]
        print(f"  [{i}] {titulo:<38} {aba.url[:68]} {marca}")


#: Nomes sugeridos por plataforma. Só impressos — a captura não depende deles.
SUGESTOES = {
    "upwork": (
        "  upwork_listing  ·  upwork_job  ·  upwork_connects\n"
        "  upwork_apply    ·  upwork_apply_questions\n"
    ),
    # O Contra mudou desde o v1: as capturas vêm antes de qualquer seletor.
    # `contra_applied` só existe depois de UM envio feito à mão — é dela que
    # sai o marcador de sucesso, que o v1 nunca conferiu.
    "contra": (
        "  contra_feed          ·  contra_all        ·  contra_job\n"
        "  contra_apply         ·  contra_apply_projects\n"
        "  contra_apply_filled  ·  contra_applied    ·  contra_logged_out\n"
    ),
}


async def _interativo(url: str | None = None, plataforma: str = "upwork") -> int:
    """Login uma vez, capturas quantas quiser."""
    print(
        "\nModo interativo.\n"
        "  · Navegue no Chrome que abriu (faça login se precisar).\n"
        "  · Aqui, digite o NOME do arquivo e ENTER para capturar.\n"
        "  · Captura a aba MAIS RECENTE — projeto e proposta abrem em aba nova.\n"
        "  · '?' lista as abas; '2:nome' captura a aba 2.\n"
        "  · ENTER vazio encerra.\n"
        f"\nSugestão de nomes para a {plataforma.capitalize()}:\n"
        + SUGESTOES[plataforma]
    )
    capturas = 0
    async with browser.session("captura crua (interativa)") as page:
        if url:
            # Vale como DIAGNÓSTICO, além de conveniência: se esta navegação
            # funciona, a conexão com o Chrome está de pé, e uma página que não
            # carrega depois é problema do site, não do script.
            print(f"abrindo {url} ...")
            await page.goto(url, wait_until="domcontentloaded")
            print(f"carregou: {page.url}")
        await page.bring_to_front()
        while True:
            try:
                nome = (await _perguntar("\nnome do arquivo (ENTER para sair) > ")).strip()
            except (EOFError, KeyboardInterrupt):
                break
            if not nome:
                break

            if nome == "?":
                await _listar(page)
                continue

            abas = await _abas(page)
            # "2:nome" escolhe a aba 2. Sem prefixo, a MAIS RECENTE — que é a
            # que a Upwork acabou de abrir quando você clicou em algo.
            alvo = abas[-1]
            if ":" in nome:
                indice, _, nome = nome.partition(":")
                if not indice.isdigit() or int(indice) >= len(abas):
                    print(f"  aba {indice!r} não existe. Digite ? para listar.")
                    continue
                alvo = abas[int(indice)]

            destino = _resolver_destino(nome)
            tamanho = await _salvar(alvo, destino)
            capturas += 1
            print(f"  salvo: {destino}  ({tamanho:,} bytes)")
            print(f"  url:   {alvo.url}")
            print(f"  aba:   {(await alvo.title())[:60]}")

    print(f"\n{capturas} captura(s). Fim.")
    return 0


async def capture(
    url: str | None, saida: str | None, pausa: bool, interativo: bool, plataforma: str = "upwork"
) -> int:
    # `offscreen=False` sempre: a janela precisa estar VISÍVEL, porque a
    # premissa deste script é você navegar nela.
    await browser.start(offscreen=False)
    try:
        if interativo or not saida:
            return await _interativo(url, plataforma)
        return await _capturar_uma(url, saida, pausa)
    finally:
        # O `stop()` é o que faz o Chromium gravar os cookies no disco — sem
        # ele, o login feito aqui não sobrevive para a próxima execução.
        await browser.stop()


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Captura HTML cru, sem seletores. Para o primeiro contato com uma plataforma."
    )
    parser.add_argument("--url", help="abre esta URL antes de capturar")
    parser.add_argument("--out", help="nome do arquivo (vai para tests/fixtures/ se for nome solto)")
    parser.add_argument("--pause", action="store_true", help="espera ENTER antes de capturar")
    parser.add_argument("-i", "--interactive", action="store_true", help="captura várias em sequência")
    parser.add_argument(
        "--platform", choices=sorted(SUGESTOES), default="upwork",
        help="só muda os nomes sugeridos no modo interativo",
    )
    args = parser.parse_args()
    return asyncio.run(
        capture(args.url, args.out, args.pause, args.interactive, args.platform)
    )


if __name__ == "__main__":
    raise SystemExit(main())
