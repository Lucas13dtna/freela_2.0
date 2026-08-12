# -*- mode: python ; coding: utf-8 -*-
"""Receita do backend empacotado. VERSIONADA de propósito.

Este arquivo já esteve no `.gitignore` (`*.spec`, a regra padrão do PyInstaller),
o que deixava o empacotamento irreprodutível: o `backend.dart` sabia PROCURAR o
`freela-backend.exe`, e nada no repositório sabia PRODUZI-LO. A receita existia
só na máquina de quem tinha rodado o comando uma vez.

Duas decisões que não são default:

**`--onedir`, não `--onefile`.** O onefile extrai tudo para uma pasta temporária
a CADA execução. Aqui dentro vai o driver do Patchright (um `node.exe` inteiro),
então a extração custa segundos no start e é exatamente o padrão que antivírus
trata como suspeito. Como esta pasta vive escondida dentro do diretório do
`Freelas.exe`, o usuário nunca vê a diferença — e o app inicia direto.

**`collect_all("patchright")`.** O Patchright não é Python puro: ele embute o
driver do Playwright (`driver/node.exe` + `driver/package/`) e o chama por
subprocesso. Sem coletar os binários e os dados junto, o .exe compila, inicia,
responde `/health` — e só quebra quando alguém manda buscar na Workana, que é o
pior momento possível para descobrir.
"""

from PyInstaller.utils.hooks import collect_all, collect_submodules

datas = []
binaries = []
hiddenimports = []

# O Patchright traz node.exe e o pacote do driver — binários e dados, não só
# módulos. `collect_all` é o único que pega os três.
for pacote in ("patchright",):
    d, b, h = collect_all(pacote)
    datas += d
    binaries += b
    hiddenimports += h

# O uvicorn resolve loop, protocolo e logging por STRING em tempo de execução
# ("auto", "h11", ...), então o analisador estático do PyInstaller não enxerga
# nenhum deles. Sem isto o .exe sobe e morre no primeiro request.
hiddenimports += collect_submodules("uvicorn")

# Os seletores são lidos do disco em tempo de execução
# (`config.SELECTORS_DIR = Path(__file__).parent / "platforms" / "selectors"`).
# São o mecanismo de conserto sem recompilar: quando a Workana muda o HTML, você
# edita o YAML. Precisam existir como ARQUIVO ao lado do código empacotado.
datas += [("src/freela/platforms/selectors", "freela/platforms/selectors")]

a = Analysis(
    ["src/freela/__main__.py"],
    pathex=["src"],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    # O backend empacotado não roda testes nem lê notebook. Fora do pacote,
    # cada um destes economiza dezenas de MB.
    excludes=["pytest", "ruff", "tkinter", "IPython", "matplotlib", "notebook"],
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="freela-backend",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,  # UPX em .exe que sobe subprocesso é fonte conhecida de falso
    # positivo de antivírus; o ganho de tamanho não paga.
    console=True,  # O Flutter LÊ o stdout/stderr do backend e mostra no log da
    # janela (`backend.dart` escuta os dois). Sem console não há o que ler.
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="freela-backend",
)
