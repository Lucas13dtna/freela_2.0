"""Ponto de entrada do backend empacotado: `freela-backend.exe`.

Existe porque o app Flutter, quando encontra o backend empacotado, o executa
**sem argumento nenhum** (`backend.dart` → `_BackendExe(packaged.path, const [],
...)`). Em desenvolvimento ele monta a linha de comando do uvicorn na mão; o
executável precisa trazer essa linha dentro de si.

Host e porta ficam fixos aqui, e é de propósito: os dois lados da conversa
precisam concordar, e o lado Flutter tem a porta 8765 cravada em `backend.dart`.
Um valor configurável só neste lado seria um jeito de os dois discordarem.

Também serve em desenvolvimento:

    python -m freela
"""

from __future__ import annotations

import multiprocessing

HOST = "127.0.0.1"
PORT = 8765


def main() -> None:
    import uvicorn

    from freela.main import app

    # `reload` e `workers` ficam de fora deliberadamente: os dois reexecutam o
    # processo, e um .exe congelado que se reexecuta abre uma segunda janela do
    # app em vez de recarregar. O backend é um processo filho de vida curta,
    # atrelado à janela — não um servidor de produção.
    uvicorn.run(app, host=HOST, port=PORT, log_level="info")


if __name__ == "__main__":
    # Obrigatório em executável congelado no Windows: sem isto, qualquer módulo
    # que use `multiprocessing` (o `uvicorn[standard]` traz alguns) faz o filho
    # reexecutar o .exe do zero, e você ganha uma cópia nova do backend a cada
    # vez, cada uma tentando ocupar a porta 8765.
    multiprocessing.freeze_support()
    main()
