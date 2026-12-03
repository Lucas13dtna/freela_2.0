"""IA pelo PLANO do Claude (assinatura Pro/Max), via Claude Code em modo headless.

A camada de IA (`services.ai`) tenta este caminho PRIMEIRO e só cai na API
(cobrada por uso) quando ele falha: CLI ausente, login vencido, limite da janela
de 5h atingido, erro da Anthropic.

Como funciona: o Claude Code tem um modo sem tela (`claude -p`) que usa o login
do claude.ai do próprio computador. Rodamos ele como subprocesso, com:

- `--system-prompt-file` — SUBSTITUI o prompt do Claude Code pelo nosso (perfil
  + catálogo). Sem isto o modelo receberia instruções de agente de código.
- `--tools ""` e `--safe-mode` — sem ferramentas, sem CLAUDE.md, hooks, MCP ou
  plugins: é uma chamada de texto, não um agente mexendo no disco.
- `--no-session-persistence` — não enche o histórico do Claude Code de sessões.
- `--json-schema` (análise) — saída estruturada validada, como o
  `output_config.format` da API. Vem em `structured_output`.
- `stream-json` + `--include-partial-messages` (redação) — os mesmos eventos
  `content_block_delta` da API, linha a linha.

**A chave da API sai do ambiente do subprocesso.** Se `ANTHROPIC_API_KEY`
estiver definida, o Claude Code a usa no lugar do login — e a chamada "pelo
plano" seria cobrada na API, sem nenhum sinal disso. Medido em 13/11/2026: o
`auth status` desta máquina reportava `apiKeySource: ANTHROPIC_API_KEY`.

Uso pessoal: o login é o do Lucas, na máquina dele. Não é um recurso para
distribuir o app a terceiros com o plano de outra pessoa.
"""

from __future__ import annotations

import glob
import json
import logging
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from collections.abc import Iterator
from pathlib import Path

log = logging.getLogger("freela.ai.plano")

#: Variáveis que fariam o Claude Code usar a API em vez do plano.
_VARS_DA_API = ("ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN", "ANTHROPIC_BASE_URL")

#: Tempo máximo de uma chamada. O modelo pensa antes de responder, e uma
#: análise longa passa de um minuto; acima disto, algo travou.
TIMEOUT_S = 240

#: O `auth status` custa um processo (~1s). A tela consulta a disponibilidade a
#: cada abertura do diálogo, então a resposta fica guardada por um tempo.
_AUTH_TTL_S = 300
_auth_cache: dict[str, tuple[float, bool]] = {}


class PlanFailed(Exception):
    """O plano não atendeu esta chamada — a camada de IA tenta a API."""


class PlanRefused(Exception):
    """O modelo recusou o pedido. Não adianta tentar a API: é o mesmo modelo."""


# --------------------------------------------------------------------------
# Onde está o CLI
# --------------------------------------------------------------------------


def _candidatos() -> list[str]:
    """Lugares onde o Claude Code costuma estar no Windows, além do PATH.

    O instalador nativo põe em `~/.local/bin`; o npm, em `%APPDATA%\\npm`; e a
    extensão do VS Code traz o próprio binário — nesta máquina, o único
    (13/11/2026: nada no PATH). Das extensões, a versão mais nova primeiro.
    """
    home = Path.home()
    achados = [str(home / ".local" / "bin" / "claude.exe")]
    appdata = os.environ.get("APPDATA")
    if appdata:
        achados.append(str(Path(appdata) / "npm" / "claude.cmd"))
    extensoes: list[str] = []
    for editor in (".vscode", ".vscode-insiders", ".cursor", ".windsurf"):
        extensoes += glob.glob(
            str(home / editor / "extensions" / "anthropic.claude-code-*"
                / "resources" / "native-binary" / "claude.exe")
        )
    extensoes.sort(key=lambda p: os.path.getmtime(p), reverse=True)
    return achados + extensoes


def find_cli(override: str = "") -> str | None:
    """O caminho do executável `claude`, ou None se não houver."""
    if override.strip():
        p = override.strip().strip('"')
        return p if os.path.isfile(p) else None
    no_path = shutil.which("claude")
    if no_path:
        return no_path
    return next((c for c in _candidatos() if os.path.isfile(c)), None)


# --------------------------------------------------------------------------
# Processo
# --------------------------------------------------------------------------


def _env() -> dict[str, str]:
    env = {k: v for k, v in os.environ.items() if k not in _VARS_DA_API}
    # Sem isto o CLI pode tentar desenhar cores/spinners num pipe.
    env.setdefault("NO_COLOR", "1")
    return env


def _flags_janela() -> dict:
    """Sem janela de console piscando a cada chamada no app empacotado."""
    if sys.platform == "win32":
        return {"creationflags": subprocess.CREATE_NO_WINDOW}
    return {}


def _base_args(cli: str, model: str, system_file: str) -> list[str]:
    args = [
        cli, "-p",
        "--system-prompt-file", system_file,
        "--tools", "",
        "--safe-mode",
        "--strict-mcp-config",
        "--no-session-persistence",
    ]
    if model:
        args += ["--model", model]
    return args


def _spawn(args: list[str]) -> subprocess.Popen:
    return subprocess.Popen(
        args,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        cwd=tempfile.gettempdir(),  # nunca um diretório de projeto
        env=_env(),
        **_flags_janela(),
    )


def _system_file(texto: str) -> str:
    """O system prompt vai por ARQUIVO: na linha de comando, o perfil + o
    catálogo encostariam no teto de 32 mil caracteres do Windows."""
    fd, caminho = tempfile.mkstemp(prefix="freela-sp-", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(texto)
    return caminho


def _falha_do_resultado(r: dict) -> str | None:
    """O motivo, se o evento `result` do CLI for uma falha; None se deu certo."""
    if r.get("is_error") or r.get("subtype") not in (None, "success") or (
        r.get("terminal_reason") not in (None, "completed")
    ):
        motivo = r.get("result") or r.get("terminal_reason") or r.get("subtype") or "erro"
        status = r.get("api_error_status")
        return f"{motivo} (HTTP {status})" if status else str(motivo)
    return None


def _recusou(r: dict) -> bool:
    return r.get("stop_reason") == "refusal"


# --------------------------------------------------------------------------
# Login
# --------------------------------------------------------------------------


def logged_in(cli: str) -> bool:
    """O Claude Code desta máquina está logado numa conta claude.ai?"""
    agora = time.monotonic()
    guardado = _auth_cache.get(cli)
    if guardado and agora - guardado[0] < _AUTH_TTL_S:
        return guardado[1]
    ok = False
    try:
        out = subprocess.run(
            [cli, "auth", "status"],
            capture_output=True, timeout=30, env=_env(),
            cwd=tempfile.gettempdir(), **_flags_janela(),
        )
        dados = json.loads(out.stdout.decode("utf-8", "replace") or "{}")
        ok = bool(dados.get("loggedIn")) and dados.get("authMethod") == "claude.ai"
    except (OSError, subprocess.SubprocessError, ValueError) as e:
        log.info("auth status do Claude Code falhou: %s", e)
    _auth_cache[cli] = (agora, ok)
    return ok


def forget_auth() -> None:
    """Esquece o login guardado — depois de uma falha, a próxima consulta refaz."""
    _auth_cache.clear()


# --------------------------------------------------------------------------
# Chamadas
# --------------------------------------------------------------------------


def run_json(cli: str, model: str, system: str, prompt: str, schema: dict) -> dict:
    """Uma chamada com saída estruturada. Devolve o objeto validado."""
    sp = _system_file(system)
    try:
        args = _base_args(cli, model, sp) + [
            "--output-format", "json",
            "--json-schema", json.dumps(schema, ensure_ascii=False, separators=(",", ":")),
        ]
        try:
            proc = _spawn(args)
            out, err = proc.communicate(prompt.encode("utf-8"), timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired as e:
            proc.kill()
            raise PlanFailed("o Claude Code não respondeu a tempo") from e
        except OSError as e:
            raise PlanFailed(f"não consegui abrir o Claude Code: {e}") from e

        texto = out.decode("utf-8", "replace").strip()
        resultado = None
        for linha in reversed(texto.splitlines()):
            try:
                cand = json.loads(linha)
            except ValueError:
                continue
            if isinstance(cand, dict) and cand.get("type") == "result":
                resultado = cand
                break
        if resultado is None:
            raise PlanFailed(_resumo_erro(err, proc.returncode))
        if _recusou(resultado):
            raise PlanRefused()
        motivo = _falha_do_resultado(resultado)
        if motivo:
            raise PlanFailed(motivo)

        dados = resultado.get("structured_output")
        if not isinstance(dados, dict):
            try:
                dados = json.loads(resultado.get("result") or "")
            except ValueError:
                dados = None
        if not isinstance(dados, dict) or not dados:
            raise PlanFailed("o Claude Code não devolveu JSON estruturado")
        return dados
    finally:
        _apagar(sp)


def stream_text(cli: str, model: str, system: str, prompt: str) -> Iterator[str]:
    """Texto em pedaços, como o `text_stream` do SDK.

    Falha ANTES do primeiro pedaço levanta `PlanFailed` — a camada de IA ainda
    pode cair na API sem que a tela perceba. Depois do primeiro, uma falha
    também levanta, mas aí o texto já começou a aparecer.
    """
    sp = _system_file(system)
    args = _base_args(cli, model, sp) + [
        "--output-format", "stream-json",
        "--verbose",
        "--include-partial-messages",
    ]
    try:
        proc = _spawn(args)
    except OSError as e:
        _apagar(sp)
        raise PlanFailed(f"não consegui abrir o Claude Code: {e}") from e

    # Um vigia mata o processo se ele travar; ler stdout linha a linha não tem
    # timeout próprio.
    vigia = threading.Timer(TIMEOUT_S, proc.kill)
    vigia.daemon = True
    vigia.start()
    # stderr num fio à parte: se encher o buffer sem ninguém ler, o CLI trava.
    erros: list[bytes] = []
    leitor = threading.Thread(target=lambda: erros.append(proc.stderr.read()), daemon=True)
    leitor.start()
    try:
        assert proc.stdin is not None and proc.stdout is not None
        proc.stdin.write(prompt.encode("utf-8"))
        proc.stdin.close()

        resultado: dict | None = None
        for bruta in proc.stdout:
            try:
                ev = json.loads(bruta)
            except ValueError:
                continue
            tipo = ev.get("type")
            if tipo == "stream_event":
                e = ev.get("event") or {}
                # Só o agente principal; subagentes não existem sem ferramentas,
                # mas o filtro custa nada.
                if ev.get("parent_tool_use_id") is None and e.get("type") == "content_block_delta":
                    d = e.get("delta") or {}
                    if d.get("type") == "text_delta" and d.get("text"):
                        yield d["text"]
            elif tipo == "result":
                resultado = ev
        proc.wait(timeout=30)
        if resultado is None:
            leitor.join(timeout=5)
            raise PlanFailed(_resumo_erro(b"".join(erros), proc.returncode))
        if _recusou(resultado):
            raise PlanRefused()
        motivo = _falha_do_resultado(resultado)
        if motivo:
            raise PlanFailed(motivo)
    finally:
        vigia.cancel()
        if proc.poll() is None:
            proc.kill()
        _apagar(sp)


def _resumo_erro(err: bytes, codigo: int | None) -> str:
    texto = (err or b"").decode("utf-8", "replace").strip()
    ultima = texto.splitlines()[-1] if texto else ""
    return ultima[:300] or f"o Claude Code saiu sem resposta (código {codigo})"


def _apagar(caminho: str) -> None:
    try:
        os.remove(caminho)
    except OSError:
        pass
