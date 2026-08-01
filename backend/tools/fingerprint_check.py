"""Diagnóstico de fingerprint: o navegador se contradiz?

Rode ANTES e DEPOIS de mexer no disfarce. Sem uma medida, "consertamos" e
"achamos que consertamos" são indistinguíveis — e o `test_stealth.py` antigo era
a prova viva disso: ele passava afirmando que o WebGL não era genérico, porque o
playwright-stealth mentia na *string* do vendor enquanto o render continuava
sendo SwiftShader por software.

O que este script mede não são sinais isolados ("tem `navigator.webdriver`?"),
e sim CONTRADIÇÕES entre sinais. Um navegador que diz ser Chrome no Windows e
responde `pointer: coarse` não está disfarçado: está gritando.

Uso:

    # o que roda hoje em produção (o alvo)
    .venv/Scripts/python.exe tools/fingerprint_check.py

    # a configuração ANTIGA (playwright + stealth + headless shell), para comparar
    .venv/Scripts/python.exe tools/fingerprint_check.py --profile legacy

    # compara com uma medição anterior
    .venv/Scripts/python.exe tools/fingerprint_check.py --diff caminho/para/sinais.json

O relatório vai para `%APPDATA%/Freela_Copilot_2/logs/fingerprint/<perfil>-<data>/`.
Nunca usa o perfil de navegador de produção — cada execução cria um perfil
descartável, para não mexer no login da Workana nem disputar o lock.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from datetime import datetime
from pathlib import Path

# Permite rodar como script solto, sem instalar o pacote.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from freela import config  # noqa: E402

#: Páginas públicas de teste. São um bônus visual (screenshot para olho humano);
#: o veredito real vem das sondas locais abaixo, que não dependem de rede.
PAGINAS_ONLINE = {
    "sannysoft": "https://bot.sannysoft.com/",
    "creepjs": "https://abrahamjuliot.github.io/creepjs/",
}

#: As sondas. Cada uma devolve um valor bruto; o veredito é montado depois, em
#: `_avaliar`, porque o que importa é a COERÊNCIA entre elas.
SONDAS = r"""
() => {
    const media = (q) => window.matchMedia(q).matches;

    let webgl = { vendor: null, renderer: null };
    try {
        const gl = document.createElement('canvas').getContext('webgl');
        const ext = gl.getExtension('WEBGL_debug_renderer_info');
        if (ext) {
            webgl.vendor = gl.getParameter(ext.UNMASKED_VENDOR_WEBGL);
            webgl.renderer = gl.getParameter(ext.UNMASKED_RENDERER_WEBGL);
        }
    } catch (e) { webgl.erro = String(e); }

    // Vazamento de CDP (Runtime.enable). Quando um cliente CDP está escutando o
    // console, ele serializa os argumentos — e serializar um Error faz o motor
    // LER a propriedade `stack`. Uma página normal nunca causa essa leitura.
    // É a detecção mais confiável contra Playwright/Puppeteer, e é justamente o
    // que o Patchright corrige. Nenhuma flag de linha de comando resolve isso.
    let cdpLeak = false;
    try {
        const e = new Error('sonda');
        Object.defineProperty(e, 'stack', {
            configurable: false,
            get() { cdpLeak = true; return ''; },
        });
        console.debug(e);
    } catch (e) { /* ignorado de propósito */ }

    return {
        userAgent: navigator.userAgent,
        userAgentData: navigator.userAgentData ? {
            brands: navigator.userAgentData.brands,
            mobile: navigator.userAgentData.mobile,
            platform: navigator.userAgentData.platform,
        } : null,
        webdriver: navigator.webdriver,
        plugins: navigator.plugins.length,
        mimeTypes: navigator.mimeTypes.length,
        languages: navigator.languages,
        language: navigator.language,
        platform: navigator.platform,
        hardwareConcurrency: navigator.hardwareConcurrency,
        deviceMemory: navigator.deviceMemory ?? null,
        temChrome: typeof window.chrome === 'object',
        temChromeRuntime: !!(window.chrome && window.chrome.runtime),
        pointerCoarse: media('(pointer: coarse)'),
        pointerFine: media('(pointer: fine)'),
        hoverHover: media('(hover: hover)'),
        hoverNone: media('(hover: none)'),
        // Barra de rolagem: 0 significa --hide-scrollbars, que é headless.
        // Forçamos o transbordo antes de medir — numa página que não rola, a
        // largura é 0 mesmo num Chrome normal, e a sonda mediria a página em
        // vez do navegador.
        larguraDaBarraDeRolagem: (() => {
            const antes = document.documentElement.style.height;
            document.documentElement.style.height = '5000px';
            const largura = window.innerWidth - document.documentElement.clientWidth;
            document.documentElement.style.height = antes;
            return largura;
        })(),
        webgl,
        devicePixelRatio: window.devicePixelRatio,
        screen: { w: screen.width, h: screen.height, availH: screen.availHeight },
        window: { innerW: window.innerWidth, outerW: window.outerWidth,
                  innerH: window.innerHeight, outerH: window.outerHeight },
        notificationPermission: (typeof Notification !== 'undefined')
            ? Notification.permission : null,
        cdpLeak,
        // Objetos que o Playwright cru deixa no mundo principal.
        vestigios: Object.getOwnPropertyNames(window)
            .filter(n => /playwright|puppeteer|pwInitScripts|__driver|cdc_/i.test(n)),
    };
}
"""


def _avaliar(s: dict, sec_ch_ua: str | None) -> list[dict]:
    """Traduz os sinais brutos em veredicto. Cada item é uma contradição
    verificável, não uma opinião."""
    ok, ruim = "ok", "RUIM"
    r: list[dict] = []

    def check(nome: str, passou: bool, detalhe: str) -> None:
        r.append({"sinal": nome, "veredito": ok if passou else ruim, "detalhe": detalhe})

    ua = s.get("userAgent") or ""
    uad = s.get("userAgentData") or {}
    marcas = {b["brand"]: b["version"] for b in (uad.get("brands") or [])}

    # A contradição nº1: o UA do header/JS versus os client hints. A opção
    # `user_agent=` do Playwright NÃO reescreve Sec-CH-UA nem userAgentData.
    versao_ua = ""
    if "Chrome/" in ua:
        versao_ua = ua.split("Chrome/")[1].split(".")[0]
    versoes_hints = {v for k, v in marcas.items() if "Brand" not in k}
    check(
        "UA x userAgentData",
        bool(versao_ua) and versao_ua in versoes_hints,
        f"UA diz Chrome/{versao_ua or '?'}; userAgentData diz {sorted(versoes_hints) or '—'}",
    )
    if sec_ch_ua is not None:
        check(
            "UA x header Sec-CH-UA",
            bool(versao_ua) and f'v="{versao_ua}"' in sec_ch_ua,
            f"UA diz Chrome/{versao_ua or '?'}; header envia {sec_ch_ua!r}",
        )
        check(
            "marca no Sec-CH-UA",
            "Google Chrome" in sec_ch_ua,
            f"{sec_ch_ua!r} — Chrome de verdade anuncia 'Google Chrome', "
            "Chromium avulso não",
        )

    # Um "Windows desktop" com ponteiro grosso e sem hover é o --blink-settings
    # que o Playwright empurra em headless. Detecção de uma linha de JS.
    check("pointer: fine", bool(s.get("pointerFine")) and not s.get("pointerCoarse"),
          f"fine={s.get('pointerFine')} coarse={s.get('pointerCoarse')} "
          "— desktop tem ponteiro fino")
    check("hover: hover", bool(s.get("hoverHover")) and not s.get("hoverNone"),
          f"hover={s.get('hoverHover')} none={s.get('hoverNone')} "
          "— desktop com mouse tem hover")

    # --hide-scrollbars. No Windows, Chrome de verdade reserva ~15px.
    barra = s.get("larguraDaBarraDeRolagem")
    check("barra de rolagem", isinstance(barra, int) and barra > 0,
          f"{barra}px — 0 significa --hide-scrollbars (headless)")

    rend = str(s.get("webgl", {}).get("renderer") or "")
    check("WebGL por hardware",
          bool(rend) and "swiftshader" not in rend.lower() and "llvmpipe" not in rend.lower(),
          f"{rend or 'indisponível'} — SwiftShader é render por software")

    check("navigator.webdriver", s.get("webdriver") in (False, None),
          f"{s.get('webdriver')}")
    check("plugins", (s.get("plugins") or 0) > 0, f"{s.get('plugins')} plugins")
    check("window.chrome", bool(s.get("temChrome")), f"{s.get('temChrome')}")

    check("idioma coerente", (s.get("languages") or [""])[0].startswith("pt"),
          f"languages={s.get('languages')} language={s.get('language')}")

    # O que só o Patchright resolve.
    check("sem vazamento de CDP", not s.get("cdpLeak"),
          "Runtime.enable detectado pela leitura de Error.stack"
          if s.get("cdpLeak") else "nenhuma leitura suspeita de Error.stack")
    check("sem vestígios no window", not s.get("vestigios"),
          f"{s.get('vestigios') or 'nenhum'}")

    return r


async def _medir(perfil: str, online: bool, destino: Path) -> dict:
    perfil_descartavel = tempfile.mkdtemp(prefix=f"fpcheck-{perfil}-")

    if perfil == "legacy":
        # A configuração ANTIGA, reproduzida verbatim para servir de baseline.
        # Depende de playwright + playwright-stealth, que saíram do pyproject —
        # o baseline já foi medido e está em `tools/baseline-legacy.json`. Isto
        # fica só para reproduzir a medição se alguém duvidar dela.
        try:
            from playwright.async_api import async_playwright
            from playwright_stealth import Stealth
        except ImportError as exc:  # pragma: no cover - caminho de arqueologia
            raise SystemExit(
                "O perfil 'legacy' precisa das bibliotecas antigas:\n"
                "  pip install playwright playwright-stealth\n"
                "A medição original está em tools/baseline-legacy.json."
            ) from exc

        ua_antigo = (
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
        )
        abrir = lambda pw: pw.chromium.launch_persistent_context(  # noqa: E731
            user_data_dir=perfil_descartavel,
            headless=True,
            viewport={"width": 1366, "height": 900},
            user_agent=ua_antigo,
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
            args=[
                "--disable-blink-features=AutomationControlled",
                "--no-first-run",
                "--no-default-browser-check",
            ],
        )
        pos_abertura = Stealth(
            navigator_languages_override=("pt-BR", "pt"),
            navigator_user_agent_override=ua_antigo,
            init_scripts_only=True,
        ).apply_stealth_async
    else:
        # A configuração de PRODUÇÃO, importada de browser.py para que o
        # diagnóstico nunca divirja do que o app realmente faz.
        from freela.browser import async_playwright, launch_kwargs

        abrir = lambda pw: pw.chromium.launch_persistent_context(  # noqa: E731
            **{**launch_kwargs(headless=False), "user_data_dir": perfil_descartavel}
        )
        pos_abertura = None

    async with async_playwright() as pw:
        contexto = await abrir(pw)
        if pos_abertura is not None:
            await pos_abertura(contexto)

        page = contexto.pages[0] if contexto.pages else await contexto.new_page()

        # Captura o Sec-CH-UA REALMENTE enviado — é o que o servidor vê, e é
        # onde o UA falso é pego na mentira.
        enviados: dict[str, str] = {}
        page.on("request", lambda req: enviados.update(
            {k.lower(): v for k, v in (req.headers or {}).items()}
            if req.is_navigation_request() else {}
        ))

        await page.goto("https://example.com/", wait_until="domcontentloaded")
        sinais = await page.evaluate(SONDAS)
        sec_ch_ua = enviados.get("sec-ch-ua")

        if online:
            for nome, url in PAGINAS_ONLINE.items():
                try:
                    await page.goto(url, wait_until="domcontentloaded", timeout=45000)
                    await page.wait_for_timeout(6000)
                    await page.screenshot(path=str(destino / f"{nome}.png"), full_page=True)
                    print(f"  screenshot: {nome}.png")
                except Exception as exc:
                    print(f"  {nome} falhou (segue o jogo): {exc}")

        await contexto.close()

    return {
        "perfil": perfil,
        "quando": datetime.now().isoformat(timespec="seconds"),
        "sec_ch_ua": sec_ch_ua,
        "sinais": sinais,
        "veredito": _avaliar(sinais, sec_ch_ua),
    }


def _imprimir(rel: dict) -> int:
    print(f"\n=== fingerprint: perfil {rel['perfil']} ===")
    ruins = 0
    for item in rel["veredito"]:
        marca = "ok  " if item["veredito"] == "ok" else "RUIM"
        if item["veredito"] != "ok":
            ruins += 1
        print(f"  [{marca}] {item['sinal']:<26} {item['detalhe']}")
    print(f"\n  {ruins} contradição(ões) de {len(rel['veredito'])} sinais.")
    return ruins


def _comparar(antes: dict, agora: dict) -> None:
    print(f"\n=== antes ({antes['perfil']}, {antes['quando']}) x agora ===")
    a = {i["sinal"]: i["veredito"] for i in antes["veredito"]}
    for item in agora["veredito"]:
        v_antes, v_agora = a.get(item["sinal"], "—"), item["veredito"]
        if v_antes != v_agora:
            seta = "->" if v_agora == "ok" else "-> PIOROU"
            print(f"  {item['sinal']:<26} {v_antes} {seta} {v_agora}")


async def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--profile", choices=["prod", "legacy"], default="prod",
                    help="prod = a configuração atual de browser.py; legacy = a antiga")
    ap.add_argument("--offline", action="store_true",
                    help="pula sannysoft/creepjs (não precisa de rede)")
    ap.add_argument("--diff", type=Path, help="compara com um sinais.json anterior")
    args = ap.parse_args()

    destino = (
        config.LOG_DIR / "fingerprint"
        / f"{args.profile}-{datetime.now():%Y%m%d-%H%M%S}"
    )
    destino.mkdir(parents=True, exist_ok=True)

    rel = await _medir(args.profile, online=not args.offline, destino=destino)
    (destino / "sinais.json").write_text(
        json.dumps(rel, indent=2, ensure_ascii=False), encoding="utf-8"
    )

    ruins = _imprimir(rel)
    if args.diff and args.diff.exists():
        _comparar(json.loads(args.diff.read_text(encoding="utf-8")), rel)

    print(f"\n  relatório: {destino}")
    return 1 if ruins else 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
