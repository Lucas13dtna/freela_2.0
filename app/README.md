# MoveSet Freelas — app

Flutter desktop (Windows). Sobe o backend Python sozinho e espera o `/health`
antes de mostrar a janela.

## Identidade

| O quê | Onde |
| --- | --- |
| Marca (arte) | `assets/logo.png` — um arquivo só, usado pela UI e pelo ícone |
| Cor da marca | `lib/core/theme.dart` → `AppColors.primary` = `#1A3153` |
| Nome exibido | "MoveSet Freelas" |
| Executável | `Freelas.exe` (`windows/CMakeLists.txt` → `BINARY_NAME`) |
| Pacote Dart | `freela_app` — nome interno, não aparece para ninguém |

O `#1A3153` não foi escolhido a olho: é a cor por onde o degradê do logo passa no
centro (a lâmina vai de `#0E1B2D` a `#27487A`). É a mesma paleta da **MoveSet
Metrics**, o app irmão — os dois são o mesmo produto em momentos diferentes, e
abrir um depois do outro não pode parecer trocar de empresa.

### Trocar a arte

```powershell
# 1. substitua app\assets\logo.png (PNG quadrado, >=256px, fundo transparente)
# 2. regenere o ícone do Windows a partir dele
.\tools\gerar-icone.ps1
# 3. recompile: o ícone é embutido no exe na hora do link
cd app; flutter build windows
```

Nunca edite `windows/runner/resources/app_icon.ico` à mão — ele é derivado.

## Rodar em desenvolvimento

```powershell
# backend (opcional: o app o sobe sozinho se não achar ninguém no ar)
cd backend; .venv\Scripts\python.exe -m uvicorn freela.main:app --port 8765

# app
cd app; flutter run -d windows
```
