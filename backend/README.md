# Freela Copilot 2.0 — Backend

Backend em Python que faz a automação (Playwright), o scoring de leads, a
integração com a Claude API e o cálculo financeiro. Roda como processo filho
do app Flutter, em `127.0.0.1`.

## Rodar em desenvolvimento

```bash
python -m venv .venv
.venv/Scripts/activate          # Windows
pip install -e ".[dev]"

uvicorn freela.main:app --reload --port 8765
```

Não há `playwright install`: a automação usa o **Chrome real instalado na
máquina** (`channel="chrome"`), não um Chromium baixado. Isso não é
conveniência — é o disfarce. Ver `src/freela/browser.py`.

Confira: <http://127.0.0.1:8765/health>

## Empacotar

Quem compila é o `build.ps1` da raiz; aqui ficam as duas peças que ele usa:

| Peça | Papel |
| --- | --- |
| `src/freela/__main__.py` | Ponto de entrada do `.exe`. O app Flutter executa o backend empacotado **sem argumento nenhum**, então a linha do uvicorn (host, porta 8765) mora aqui dentro. Serve em dev também: `python -m freela`. |
| `freela-backend.spec` | Receita do PyInstaller. **Versionada** — já esteve no `.gitignore`, e o efeito era o app saber procurar um executável que nada no repositório sabia produzir. |

Duas escolhas do `.spec` que não são default, e o porquê:

- **`--onedir`, não `--onefile`.** O onefile extrai tudo — inclusive o `node.exe`
  do driver do Patchright — para uma pasta temporária a cada execução: segundos
  no start e o padrão que antivírus trata como suspeito.
- **`collect_all("patchright")`.** O Patchright chama o driver do Playwright por
  subprocesso. Sem os binários junto, o `.exe` compila, sobe e responde
  `/health` — e só quebra na primeira busca, que é o pior momento para descobrir.

O PyInstaller **não** é dependência do projeto: o `build.ps1` o instala no venv
na primeira vez. Prendê-lo no `pyproject` faria todo mundo baixá-lo para rodar
um teste.

## Testes

```bash
pytest              # a suíte normal
pytest -m slow      # sobem o Chrome real: coerência do fingerprint
```

## Diagnóstico de fingerprint

Antes e depois de mexer em qualquer coisa do navegador:

```bash
python tools/fingerprint_check.py --diff tools/baseline-legacy.json
```

Mede CONTRADIÇÕES entre sinais (o UA bate com o `Sec-CH-UA`? um "Windows
desktop" responde `pointer: fine`?), não sinais isolados. O baseline guardado é
a configuração antiga, que anunciava `Sec-CH-UA: "HeadlessChrome"` em toda
requisição.

Os parsers são testados contra HTML real salvo em `tests/fixtures/` (golden
files). Quando a Workana ou o Contra mudam o layout, um teste quebra — em vez
de o app silenciosamente parar de achar projetos.

## Dados

Os dados do 2.0 vivem em `%APPDATA%/Freela_Copilot_2/`, **separados** do v1
(`%APPDATA%/Freela_Copilot/`). O script `scripts/migrate_v1.py` lê os JSONs do
v1 em modo somente-leitura e nunca os modifica.
