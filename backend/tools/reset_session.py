"""Limpa o estado de sessão do perfil de automação.

Existe por causa de um modo de falha concreto: o **`cf_clearance` fica preso a
um fingerprint**. O Cloudflare (que é quem protege a Workana) emite esse token
para o navegador que resolveu o desafio, atrelado ao User-Agent daquele momento.
Se o navegador muda de identidade depois disso, o token deixa de bater com quem
o apresenta — e o Cloudflare desafia de novo, e de novo, para sempre. Foi
exatamente o que aconteceu ao trocarmos o headless por Chrome real: o token
antigo, emitido para `HeadlessChrome/149`, passou a ser apresentado por um
`Chrome/150`.

Um `cf_clearance` velho é PIOR que nenhum: sem ele você faz o desafio uma vez;
com ele mal casado, você faz para sempre.

Uso:

    # cirúrgico: derruba só os cookies do Cloudflare, PRESERVA o login
    python tools/reset_session.py --cloudflare

    # completo: derruba tudo, você faz login de novo
    python tools/reset_session.py --tudo

Sempre faz backup antes, e sempre se recusa a rodar com o perfil em uso.
"""

from __future__ import annotations

import argparse
import shutil
import sqlite3
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from freela import config  # noqa: E402

PERFIL = config.BROWSER_PROFILE_DIR
COOKIES = PERFIL / "Default" / "Network" / "Cookies"

#: Estado de site que carrega marcação de sessão e de rastreamento. `Local State`
#: fica DE FORA de propósito: ele guarda a chave que decifra os cookies e outros
#: ajustes do navegador; apagá-lo é uma pancada muito maior do que se pede aqui.
ESTADO_DE_SITE = [
    Path("Default") / "Network" / "Cookies",
    Path("Default") / "Network" / "Cookies-journal",
    Path("Default") / "Local Storage",
    Path("Default") / "Session Storage",
    Path("Default") / "Service Worker",
    Path("Default") / "IndexedDB",
]


def _perfil_em_uso() -> list[str]:
    """Quem está segurando o perfil agora.

    Mexer nos arquivos com o Chrome vivo corrompe o perfil — e, no Windows, o
    arquivo de cookies nem se deixa copiar (dá PermissionError). Este projeto já
    perdeu um dia para navegador órfão segurando o lock; a checagem não é
    paranoia.
    """
    try:
        import psutil
    except ImportError:
        return []

    alvo = str(PERFIL).lower()
    presos = []
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if "chrome" not in (proc.info["name"] or "").lower():
                continue
            if alvo in " ".join(proc.info["cmdline"] or []).lower():
                presos.append(f"PID {proc.info['pid']} ({proc.info['name']})")
        except Exception:
            continue
    return presos


def _backup() -> Path:
    destino = PERFIL.parent / "backups" / f"sessao-{datetime.now():%Y%m%d-%H%M%S}"
    destino.mkdir(parents=True, exist_ok=True)
    for rel in ESTADO_DE_SITE:
        origem = PERFIL / rel
        if not origem.exists():
            continue
        alvo = destino / rel
        alvo.parent.mkdir(parents=True, exist_ok=True)
        if origem.is_dir():
            shutil.copytree(origem, alvo, dirs_exist_ok=True)
        else:
            shutil.copy2(origem, alvo)
    return destino


def _limpar_cloudflare() -> int:
    """Derruba só os cookies do Cloudflare. O login sobrevive.

    É a opção certa quando o problema é o desafio, não a sessão: `workana_session`
    continua no lugar e você não precisa digitar senha nenhuma.
    """
    if not COOKIES.exists():
        print("  não há arquivo de cookies — nada a fazer.")
        return 0
    con = sqlite3.connect(COOKIES)
    try:
        cur = con.execute(
            "DELETE FROM cookies WHERE name LIKE 'cf_%' OR name LIKE '__cf%' "
            "OR host_key LIKE '%cloudflare%'"
        )
        con.commit()
        return cur.rowcount
    finally:
        con.close()


def _limpar_tudo() -> int:
    apagados = 0
    for rel in ESTADO_DE_SITE:
        alvo = PERFIL / rel
        if not alvo.exists():
            continue
        if alvo.is_dir():
            shutil.rmtree(alvo)
        else:
            alvo.unlink()
        apagados += 1
        print(f"  apagado: {rel}")
    return apagados


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    grupo = ap.add_mutually_exclusive_group(required=True)
    grupo.add_argument(
        "--cloudflare",
        action="store_true",
        help="só os cookies do Cloudflare; PRESERVA o login (comece por aqui)",
    )
    grupo.add_argument(
        "--tudo",
        action="store_true",
        help="todo o estado de site; você vai precisar fazer login de novo",
    )
    args = ap.parse_args()

    if not PERFIL.exists():
        print(f"O perfil não existe ainda: {PERFIL}")
        return 1

    presos = _perfil_em_uso()
    if presos:
        print("O perfil está EM USO. Feche o app antes de limpar:")
        for p in presos:
            print(f"  · {p}")
        return 2

    print(f"perfil: {PERFIL}")
    backup = _backup()
    print(f"backup: {backup}\n")

    if args.cloudflare:
        n = _limpar_cloudflare()
        print(f"  {n} cookie(s) do Cloudflare removido(s).")
        print("\nO login foi PRESERVADO. Abra o app e busque normalmente:")
        print("  o Cloudflare vai emitir um cf_clearance novo, agora casado")
        print("  com o Chrome real — que é o que faltava.")
    else:
        n = _limpar_tudo()
        print(f"\n  {n} item(ns) de estado removido(s).")
        print("\nVocê vai precisar FAZER LOGIN de novo:")
        print("  abra o app -> banner de sessão expirada -> 'Fazer login',")
        print("  ou o botão de login na tela de Leads.")

    print(f"\nSe algo der errado, o estado anterior está em:\n  {backup}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
