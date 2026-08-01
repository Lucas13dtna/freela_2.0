<#
.SYNOPSIS
    Gera o ícone do Windows (app_icon.ico) a partir do logo da marca.

.DESCRIPTION
    Lê `app\assets\logo.png` — o MESMO arquivo que a interface usa — e escreve
    `app\windows\runner\resources\app_icon.ico`. Ter um script em vez de um .ico
    versionado à mão é o que impede a interface e o ícone da barra de tarefas de
    mostrarem logos diferentes depois de uma troca de arte.

    O .ico sai multi-resolução (16 a 256 px). Isso não é excesso: o Windows
    escolhe o tamanho conforme o contexto — 16 no título da janela, 32 na barra
    de tarefas, 256 no Explorer em "ícones extra grandes". Um .ico com um tamanho
    só obriga o Windows a redimensionar, e o resultado borra exatamente nos
    tamanhos pequenos, onde o logo já é mais difícil de ler.

    Os quadros até 64px vão como DIB (o bitmap cru do formato original) e os de
    128 e 256 vão como PNG. Não é gosto: PNG dentro de .ico só existe desde o
    Vista, e ferramentas antigas — inclusive o GDI+ do próprio .NET — não leem
    esses quadros. Como 256px em DIB cru custa 256 KB e em PNG custa poucos KB,
    a divisão dá compatibilidade onde ela importa e tamanho onde ele importa. É
    exatamente o que os geradores de ícone consagrados fazem.

    Depois de rodar, é preciso recompilar o app: o ícone é embutido no exe pelo
    Runner.rc na hora do link, não lido em runtime.

.PARAMETER Origem
    PNG de entrada. Padrão: app\assets\logo.png

.PARAMETER Destino
    .ico de saída. Padrão: app\windows\runner\resources\app_icon.ico

.EXAMPLE
    .\tools\gerar-icone.ps1
#>

[CmdletBinding()]
param(
    [string]$Origem,
    [string]$Destino
)

$ErrorActionPreference = 'Stop'

$Raiz = Split-Path -Parent $PSScriptRoot
if (-not $Origem)  { $Origem  = Join-Path $Raiz 'app\assets\logo.png' }
if (-not $Destino) { $Destino = Join-Path $Raiz 'app\windows\runner\resources\app_icon.ico' }

if (-not (Test-Path $Origem)) {
    throw @"
Não achei o logo em:
  $Origem

Salve a arte da marca nesse caminho (PNG quadrado, de preferência com fundo
transparente e pelo menos 256x256) e rode de novo.
"@
}

Add-Type -AssemblyName System.Drawing

# 16..256: os tamanhos que o Windows realmente pede. Do maior para o menor
# porque o Explorer lê a primeira entrada compatível que encontra.
$tamanhos = @(256, 128, 64, 48, 32, 24, 16)

# Acima disto o quadro vai como PNG; até aqui, como DIB. Ver o cabeçalho.
$LimitePng = 64

<#
Converte um Bitmap 32bpp no bitmap cru que o formato .ico espera.

Três detalhes do formato que, errados, produzem um ícone de cabeça para baixo,
cortado ou invisível — e nenhum deles dá erro na hora de gravar:

  * a ALTURA no cabeçalho é o dobro da real, porque o bloco carrega a imagem
    colorida e a máscara AND empilhadas;
  * as linhas são gravadas de baixo para cima;
  * a máscara AND existe mesmo em 32bpp e é obrigatória. Zerada, ela diz "nada
    recortado aqui" e deixa a transparência por conta do canal alfa — que é o
    que queremos. Omiti-la desalinha tudo que vier depois no arquivo.
#>
function ConvertTo-IconDib([System.Drawing.Bitmap]$bmp) {
    $largura = $bmp.Width
    $altura  = $bmp.Height

    $dados = $bmp.LockBits(
        (New-Object System.Drawing.Rectangle(0, 0, $largura, $altura)),
        [System.Drawing.Imaging.ImageLockMode]::ReadOnly,
        [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
    try {
        $pixels = New-Object byte[] ($dados.Stride * $altura)
        [System.Runtime.InteropServices.Marshal]::Copy($dados.Scan0, $pixels, 0, $pixels.Length)
    } finally {
        $bmp.UnlockBits($dados)
    }

    # A máscara AND é 1 bit por pixel, com as linhas alinhadas em 4 bytes.
    $bytesMascara = [Math]::Floor(($largura + 31) / 32) * 4
    $ms = New-Object System.IO.MemoryStream
    $w = New-Object System.IO.BinaryWriter($ms)
    try {
        # BITMAPINFOHEADER
        $w.Write([uint32]40)
        $w.Write([int32]$largura)
        $w.Write([int32]($altura * 2))
        $w.Write([uint16]1)
        $w.Write([uint16]32)
        $w.Write([uint32]0)   # BI_RGB, sem compressão
        $w.Write([uint32]($largura * $altura * 4))
        $w.Write([int32]0); $w.Write([int32]0)
        $w.Write([uint32]0); $w.Write([uint32]0)

        # Pixels BGRA, de baixo para cima.
        for ($y = $altura - 1; $y -ge 0; $y--) {
            $w.Write($pixels, $y * $dados.Stride, $largura * 4)
        }

        # Máscara AND zerada.
        $w.Write((New-Object byte[] ($bytesMascara * $altura)))

        $w.Flush()
        # A vírgula não é typo. Sem ela o PowerShell desenrola o byte[] na saída
        # e quem chama recebe um Object[] de bytes — que tem o Length certo, mas
        # que o BinaryWriter não escreve. O sintoma é um .ico com o cabeçalho
        # perfeito e nenhum pixel dentro.
        return ,$ms.ToArray()
    } finally {
        $w.Dispose()
        $ms.Dispose()
    }
}

$original = [System.Drawing.Image]::FromFile($Origem)
try {
    Write-Host "Origem:  $Origem ($($original.Width)x$($original.Height))"

    if ($original.Width -ne $original.Height) {
        Write-Host '  Aviso: o logo não é quadrado — o ícone vai sair distorcido.' -ForegroundColor Yellow
    }
    if ([Math]::Min($original.Width, $original.Height) -lt 256) {
        Write-Host '  Aviso: menor que 256px — o quadro grande vai sair interpolado.' -ForegroundColor Yellow
    }

    # Cada quadro vira um PNG em memória antes de saber onde ele cai no arquivo:
    # o cabeçalho do .ico precisa do tamanho E do offset de cada imagem, e os
    # offsets só existem depois que todos os tamanhos são conhecidos.
    $quadros = foreach ($lado in $tamanhos) {
        $bmp = New-Object System.Drawing.Bitmap($lado, $lado, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
        $g = [System.Drawing.Graphics]::FromImage($bmp)
        try {
            $g.InterpolationMode  = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
            $g.PixelOffsetMode    = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
            $g.SmoothingMode      = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
            # SourceCopy, não SourceOver: sem isso o GDI+ compõe o PNG sobre o
            # preto transparente do bitmap novo e as bordas do logo escurecem.
            $g.CompositingMode    = [System.Drawing.Drawing2D.CompositingMode]::SourceCopy
            $g.CompositingQuality = [System.Drawing.Drawing2D.CompositingQuality]::HighQuality
            $g.DrawImage($original, (New-Object System.Drawing.Rectangle(0, 0, $lado, $lado)))
        } finally {
            $g.Dispose()
        }

        try {
            if ($lado -gt $LimitePng) {
                $ms = New-Object System.IO.MemoryStream
                try {
                    $bmp.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
                    [pscustomobject]@{ Lado = $lado; Formato = 'PNG'; Bytes = $ms.ToArray() }
                } finally {
                    $ms.Dispose()
                }
            } else {
                [pscustomobject]@{ Lado = $lado; Formato = 'DIB'; Bytes = (ConvertTo-IconDib $bmp) }
            }
        } finally {
            $bmp.Dispose()
        }
    }
} finally {
    $original.Dispose()
}

$destinoDir = Split-Path -Parent $Destino
if (-not (Test-Path $destinoDir)) {
    New-Item -ItemType Directory -Path $destinoDir -Force | Out-Null
}

$saida = [System.IO.File]::Create($Destino)
try {
    $w = New-Object System.IO.BinaryWriter($saida)

    # ICONDIR: reservado, tipo (1 = ícone), quantidade.
    $w.Write([uint16]0)
    $w.Write([uint16]1)
    $w.Write([uint16]$quadros.Count)

    # O primeiro byte de imagem vem logo depois do diretório inteiro.
    $offset = 6 + (16 * $quadros.Count)

    foreach ($q in $quadros) {
        # Largura e altura ocupam 1 byte cada, então 256 é escrito como 0 —
        # não é gambiarra, é como o formato representa o tamanho máximo.
        $dim = if ($q.Lado -ge 256) { 0 } else { $q.Lado }

        $w.Write([byte]$dim)      # largura
        $w.Write([byte]$dim)      # altura
        $w.Write([byte]0)         # cores da paleta (0 = sem paleta)
        $w.Write([byte]0)         # reservado
        $w.Write([uint16]1)       # planos
        $w.Write([uint16]32)      # bits por pixel
        $w.Write([uint32]$q.Bytes.Length)
        $w.Write([uint32]$offset)

        $offset += $q.Bytes.Length
    }

    foreach ($q in $quadros) {
        $w.Write($q.Bytes)
    }

    $w.Flush()
} finally {
    $saida.Dispose()
}

$tamanhoKb = [Math]::Round((Get-Item $Destino).Length / 1KB, 1)
$resumo = ($quadros | ForEach-Object { "$($_.Lado)/$($_.Formato)" }) -join ' '
Write-Host "Destino: $Destino ($tamanhoKb KB)" -ForegroundColor Green
Write-Host "  quadros: $resumo" -ForegroundColor DarkGray
Write-Host ''
Write-Host 'O ícone é embutido no exe na hora do link — recompile para vê-lo:' -ForegroundColor DarkGray
Write-Host '  cd app; flutter build windows' -ForegroundColor DarkGray
