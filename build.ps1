<#
.SYNOPSIS
    Compila o MoveSet Freelas inteiro: backend (PyInstaller) + app (Flutter).

.DESCRIPTION
    Monta a pasta final na estrutura que o app espera em tempo de execução:

        Freelas.exe
        backend\
            freela-backend.exe      <- o que `backend.dart` procura
            _internal\...

    O caminho `backend\freela-backend.exe` NÃO é escolha deste script: está
    cravado em `app/lib/core/backend.dart`. Se um dia mudar lá, muda aqui —
    são as duas pontas do mesmo contrato.

    Antes disto o build era manual e meio documentado: o README ensinava o
    `flutter build windows`, e o empacotamento do backend não existia em lugar
    nenhum do repositório (o `.spec` estava até no `.gitignore`). Quem quisesse
    gerar o app precisava reinventar a receita.

.PARAMETER SkipBackend
    Só o Flutter. Útil quando você mexeu apenas em Dart — o PyInstaller é a
    parte lenta.

.PARAMETER SkipApp
    Só o backend.

.PARAMETER Run
    Abre o app ao final.

.EXAMPLE
    .\build.ps1
    .\build.ps1 -SkipBackend -Run
#>
[CmdletBinding()]
param(
    [switch]$SkipBackend,
    [switch]$SkipApp,
    [switch]$Run
)

$ErrorActionPreference = 'Stop'
$raiz = $PSScriptRoot
$inicio = Get-Date

function Etapa($texto) {
    Write-Host ''
    Write-Host "== $texto" -ForegroundColor Cyan
}
function Ok($texto) { Write-Host "   $texto" -ForegroundColor DarkGray }

# Roda um executável sem que a saída de ERRO dele vire exceção.
#
# Pegadinha do Windows PowerShell 5.1, e ela JÁ derrubou este script: com
# `$ErrorActionPreference = 'Stop'`, redirecionar o stderr de um programa nativo
# faz cada linha virar um `NativeCommandError` — e aí um `import PyInstaller`
# que falha de propósito (a sonda que decide se precisa instalar) mata o build
# em vez de responder "não está instalado". Pior: o PyInstaller e o Flutter
# escrevem PROGRESSO no stderr, então até um build bem-sucedido é um campo
# minado. Aqui dentro, quem decide sucesso é o código de saída — que é a única
# coisa que um programa nativo promete.
function Invoke-Nativo {
    param([Parameter(Mandatory)][scriptblock]$Bloco)
    $anterior = $ErrorActionPreference
    $ErrorActionPreference = 'Continue'
    try { & $Bloco } finally { $ErrorActionPreference = $anterior }
}

# O app abre o navegador com o NOSSO perfil e o backend mata órfãos desse mesmo
# perfil ao subir. Compilar por cima de uma instância aberta produz um erro de
# arquivo em uso no meio do link — melhor avisar antes de gastar minutos.
$rodando = Get-Process 'Freelas' -ErrorAction SilentlyContinue
if ($rodando) {
    throw "O MoveSet Freelas está aberto (PID $($rodando.Id -join ', ')). Feche antes de compilar."
}

$python = Join-Path $raiz 'backend\.venv\Scripts\python.exe'

# ----------------------------------------------------------------------
# Backend
# ----------------------------------------------------------------------
if (-not $SkipBackend) {
    Etapa 'Backend (PyInstaller)'

    if (-not (Test-Path $python)) {
        throw "Não achei o venv do backend em $python. Crie com: cd backend; python -m venv .venv; .venv\Scripts\pip install -e `".[dev]`""
    }

    # O PyInstaller não é dependência do projeto: só quem compila precisa dele,
    # e prendê-lo no pyproject faria todo mundo baixá-lo para rodar um teste.
    Invoke-Nativo { & $python -c "import PyInstaller" *> $null }
    if ($LASTEXITCODE -ne 0) {
        Ok 'PyInstaller ausente; instalando no venv...'
        Invoke-Nativo { & $python -m pip install --quiet pyinstaller }
        if ($LASTEXITCODE -ne 0) { throw 'Falhou instalar o PyInstaller.' }
    }

    Push-Location (Join-Path $raiz 'backend')
    try {
        # `--noconfirm` porque a pasta dist/ é sempre descartável; `--clean`
        # porque cache de build do PyInstaller entre versões diferentes de
        # dependência já produziu .exe que só quebrava em runtime.
        Invoke-Nativo { & $python -m PyInstaller --noconfirm --clean 'freela-backend.spec' }
        if ($LASTEXITCODE -ne 0) { throw "PyInstaller falhou (código $LASTEXITCODE)." }
    }
    finally { Pop-Location }

    $backendExe = Join-Path $raiz 'backend\dist\freela-backend\freela-backend.exe'
    if (-not (Test-Path $backendExe)) {
        throw "O PyInstaller terminou sem erro mas não produziu $backendExe."
    }
    Ok "backend: $backendExe"
}

# ----------------------------------------------------------------------
# App
# ----------------------------------------------------------------------
$releaseDir = Join-Path $raiz 'app\build\windows\x64\runner\Release'

if (-not $SkipApp) {
    Etapa 'App (Flutter)'
    Push-Location (Join-Path $raiz 'app')
    try {
        Invoke-Nativo { & flutter build windows --release }
        if ($LASTEXITCODE -ne 0) { throw "flutter build falhou (código $LASTEXITCODE)." }
    }
    finally { Pop-Location }

    if (-not (Test-Path (Join-Path $releaseDir 'Freelas.exe'))) {
        throw "Não achei o Freelas.exe em $releaseDir."
    }
    Ok "app: $releaseDir\Freelas.exe"
}

# ----------------------------------------------------------------------
# Montagem — é aqui que as duas metades viram um produto
# ----------------------------------------------------------------------
Etapa 'Montando o pacote'

if (-not (Test-Path $releaseDir)) {
    # Só é erro se ESTE build deveria tê-la criado. Com -SkipApp, o backend já
    # foi empacotado com sucesso e não há por que descartar isso com um throw.
    if ($SkipApp) {
        Write-Warning "Sem build do Flutter em $releaseDir — nada a montar."
        Write-Warning 'O backend está em backend\dist\freela-backend\. Rode sem -SkipApp para gerar o pacote completo.'
        return
    }
    throw "A pasta do Flutter não existe ($releaseDir)."
}

$origem = Join-Path $raiz 'backend\dist\freela-backend'
$destino = Join-Path $releaseDir 'backend'

if (Test-Path $origem) {
    # Remove antes de copiar: `Copy-Item -Recurse -Force` sobre uma pasta que já
    # existe MESCLA, e um arquivo que deixou de existir no build novo ficaria
    # para trás — o tipo de sobra que só aparece como bug meses depois.
    if (Test-Path $destino) { Remove-Item $destino -Recurse -Force }
    Copy-Item $origem $destino -Recurse -Force
    Ok "backend copiado para $destino"
}
elseif (-not (Test-Path (Join-Path $destino 'freela-backend.exe'))) {
    Write-Warning "Backend não empacotado e não há cópia anterior em $destino."
    Write-Warning "O app vai procurar o venv de desenvolvimento ao iniciar."
}
else {
    Ok "mantendo o backend já presente em $destino (-SkipBackend)"
}

# A prova real: o caminho exato que `backend.dart` procura.
$alvo = Join-Path $destino 'freela-backend.exe'
if (Test-Path $alvo) {
    Ok "conferido: $alvo"
}

$tamanho = '{0:N0} MB' -f ((Get-ChildItem $releaseDir -Recurse -File |
        Measure-Object -Property Length -Sum).Sum / 1MB)

Etapa 'Pronto'
Write-Host "   pasta:  $releaseDir"
Write-Host "   tamanho: $tamanho"
Write-Host ("   tempo:   {0:mm\:ss}" -f ((Get-Date) - $inicio))

if ($Run) {
    Etapa 'Abrindo'
    Start-Process (Join-Path $releaseDir 'Freelas.exe')
}
