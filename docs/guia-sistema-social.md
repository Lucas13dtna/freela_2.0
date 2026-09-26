# Guia-base: sistema de automação de postagens em redes sociais

> Documento fundador do repo novo. Extrai o que o **MoveSet Freelas** (automação de
> Workana e Upwork) aprendeu pagando por cada lição, e diz o que copiar, o que **não**
> copiar e o que precisa ser construído do zero.
>
> Escrito em 09/09/2026 contra o estado do FREELA2 no branch `upwork-automation`.
> Toda afirmação sobre o sistema atual aponta para arquivo — confira antes de confiar.

## Perfil de operação (define quase tudo que vem depois)

| Dimensão | Decisão |
|---|---|
| Redes | Instagram, Facebook, LinkedIn, X, TikTok, YouTube |
| Contas | 10 a 25, **todas suas** (não de clientes) |
| Conteúdo | **Clusters por idioma/mercado**: entre contas equivalentes se repete; alguns clusters recebem uma *variante* do mesmo tema (pt-BR → en) |
| Via | Navegador, sem API oficial |
| Stack | Flutter Desktop + FastAPI, repo novo |
| Infra | Uma máquina, um IP residencial, sem proxy |

Três consequências que atravessam o documento inteiro e que vale internalizar antes de ler:

1. **Perfil ≠ conta.** Um login do Meta governa N Páginas e N contas de Instagram; um
   perfil do LinkedIn governa N Company Pages; uma conta Google governa N canais. TikTok
   e X são um login por conta. 20 contas viram ~3 perfis "hub" + ~10 "singles", não 20
   perfis. Essa assimetria organiza o pool, a política de evicção e o risco.
2. **O que vincula contas não é o fingerprint.** É IP e comportamento. Perseguir entropia
   de canvas é otimizar a variável errada — e é a única jogada que contradiz a tese medida
   do projeto atual.
3. **O idioma da conta vive no conteúdo, nunca no navegador.** Ver §3.

---

## 1. O que o sistema atual já provou

O FREELA2 não tem pasta `docs/`. O conhecimento vive em docstrings — `browser.py` abre com
130 linhas de justificativa medida. Esta tabela é o índice do que vale herdar.

| Padrão | Onde vive hoje | A lição, na voz do próprio código |
|---|---|---|
| Seletores em YAML, cada campo uma **lista** de candidatos | `platforms/selectors.py` (73 linhas) + `platforms/selectors/*.yaml` | *"O v1 tinha seletores espalhados pelo código... Quando o site mudava, o app silenciosamente parava de achar projetos e era preciso recompilar."* |
| `get()` **levanta** por padrão; `reload()` sem restart | `selectors.py:35-49,71` | Seletor ausente é erro alto, não `None` silencioso |
| Detecção de bloqueio em 3 camadas | `platforms/browser_base.py:102-156` | Status HTTP → seletores → texto do body. *"Um falso positivo custa uma pausa (barato); um falso negativo custa a conta (caro)."* |
| Marcador **negativo E positivo** de login | `selectors/workana.yaml:14-17`, `upwork.yaml` | *"Deslogado, a Workana devolve a página de login com HTTP 200, o parser não acha card nenhum, e a busca 'termina bem' com zero projetos."* |
| Confirmação **comportamental** de sucesso | `platforms/workana.py:824-836` | *"O v1 procurava um marcador de confirmação que nem sempre aparece... O sinal robusto é comportamental: ao enviar, a Workana SAI do formulário."* |
| Três desfechos: ok / falhou / **bloqueado** | `services/queue.py:585-759` | Bloqueado volta à fila **sem consumir tentativa** — não foi a proposta que deu errado |
| Falha é **estado persistido**, não sumiço | `db/models.py` (`status`, `error`, `attempts`) | `except Exception as exc: erro = f"{type(exc).__name__}: {exc}"` |
| Golden files rodando os métodos de **produção** | `tests/fixtures/*.html` + `page.set_content()` | *"errar aqui custa dinheiro. São 9 connects por proposta de um saldo de 32."* |
| Migrações leves como lista `(tabela, coluna, ddl)` | `db/session.py:36-100` | Sem Alembic; DEFAULT escolhido para que nenhum UPDATE seja necessário |
| Settings em 3 níveis + validação no PATCH | `config.py`, `api/routes.py` | *"uma escrita que não faz nada é indistinguível, para quem a fez, de uma que faz"* |
| Segredos no banco com sentinela `__KEEP__` | `api/routes.py:991-1003` | `GET /settings` nunca devolve o valor real |
| Painel de atividade alimentado por stdout + WS | `app/lib/features/shell/activity_panel.dart` | *"'Repontuar não faz nada' ficou meses no ar: a rota estourava 500... e a falha ia para um lugar sem leitor."* |
| Medir antes de afirmar | `tools/fingerprint_check.py:3` | *"Sem uma medida, 'consertamos' e 'achamos que consertamos' são indistinguíveis."* |

E o que o sistema atual **não** tem, e o novo precisa construir do zero:

- **Upload real de arquivo.** `grep -r "set_input_files\|expect_file_chooser" backend/src`
  devolve **zero**. Os "anexos" da Workana são arquivos já hospedados na plataforma,
  selecionados por nome. Nunca subiu um byte. → §6.
- **Manipulação de mídia.** Sem Pillow, sem ffmpeg. → §6.
- **Múltiplos perfis.** Um `user_data_dir` fixo, uma conta por plataforma. → §4.
- **Agendamento por calendário.** A fila é reativa; o `apscheduler` está declarado no
  `pyproject.toml:22` e **não é importado em lugar nenhum** — não copie a dependência. → §8.

---

## 2. Backend é necessário? Sim, e o motivo é específico

Não é preferência de arquitetura. São três fatos:

1. O Flutter não hospeda Playwright.
2. O escalonador é uma `asyncio.Task` de vida longa.
3. O Chrome é um processo persistente que precisa sobreviver entre telas.

Repita o esqueleto validado — ele já resolveu problemas que não são óbvios até doerem:

- **Flutter Desktop + FastAPI filho em `127.0.0.1`**, com `/health` como gate de boot
  (`app/lib/core/backend.dart`). A janela só aparece quando o backend responde.
- **`POST /shutdown` ANTES do `Process.kill()`.** No Windows não há SIGTERM, então o
  lifespan de shutdown do uvicorn nunca roda; sem isso o Chrome fica órfão segurando o
  lock do perfil — e a execução seguinte pede login **mesmo com a sessão intacta no disco**.
- **Adoção de backend já rodando** em dev (`_ping()` antes de subir outro), para conviver
  com `uvicorn --reload`.
- **Três canais, com papéis distintos:** HTTP REST para dados; WebSocket que
  **invalida providers** em vez de transportar dado (`ref.invalidate(...)`, um canal para
  notificar e outro para transportar); HTTP streaming para o texto da IA.
- **Exceções de domínio → handlers globais → status HTTP semântico**, traduzidas em
  exceções tipadas no Dart: `NotLoggedIn` → 401 (a UI mostra banner com botão de login),
  `ChallengeDetected` → 423, `ManualHold` → 409. Uma vez só, para todas as rotas.
- **Sem CORS, de propósito** (`main.py:110-116`): o cliente é `dart:io`, não navegador.
  `allow_origins=["*"]` deixaria qualquer página web ler `http://127.0.0.1:8765/settings`.
- **PyInstaller `--onedir`, nunca `--onefile`** (o onefile extrai o `node.exe` do driver a
  cada execução: lento e com cara de malware), `collect_all("patchright")`,
  `console=True` (o Flutter lê o stdout), `upx=False` (falso positivo de AV), e os YAMLs
  em `datas` para serem **editáveis sem recompilar**.

---

## 3. Stealth: a tese, e o que muda com N perfis

### 3.1 A tese, e por que ela não é negociável

> *"Um navegador que não mente não pode ser pego mentindo; um que mente em cinco lugares
> precisa acertar nos cinco, para sempre."* — `browser.py:11-13`

O launch de produção, e o mais importante é **o que não está nele**:

```python
# browser.py:128-141 — copie isto quase literalmente
{
    "user_data_dir": str(PERFIL_DIR),   # agora por perfil, ver §4
    "channel": "chrome",                # o Chrome REAL da máquina
    "headless": False,                  # sempre
    "no_viewport": True,
    "args": ["--no-first-run", "--no-default-browser-check"],
}
```

Cada override removido, com a medição que o condenou:

| Removido | O que a medição mostrou |
|---|---|
| `user_agent=` | Reescreve a string do UA e **não toca nos client hints**. O baseline dizia `Chrome/131` no UA e `HeadlessChrome v149` no `Sec-CH-UA` — que viaja em toda requisição. O disfarce anunciava o que tentava esconder. |
| `viewport=` | Descola `innerWidth` das dimensões reais da janela e do `devicePixelRatio` da máquina (que roda a 125%). |
| `locale="pt-BR"` | `navigator.languages` vira `["pt-BR"]` — **uma entrada**. O Chrome real diz `["pt-BR","pt","en-US","en"]`. Nenhum Chrome de verdade tem uma língua só, e o `Accept-Language` viaja em toda requisição. |
| `timezone_id=` | Não comprava nada: a máquina já resolve `America/Sao_Paulo`. Override cujo único efeito possível era ser pego. |
| `--disable-blink-features=AutomationControlled` | O Patchright trata na origem; a flag em si é observável. |
| playwright-stealth | Os patches são assinaturas conhecidas. O baseline mostrava "WebGL Intel Iris" só porque o stealth **mentia na string do vendor** enquanto o render real era SwiftShader por software. |

**Patchright, não Playwright.** A sonda decisiva é o vazamento de `Runtime.enable`
(`tools/fingerprint_check.py:67-80`): um cliente CDP escutando o console serializa os
argumentos, e serializar um `Error` faz o motor **ler a propriedade `stack`**. Uma página
normal nunca causa essa leitura. É a detecção mais confiável contra Playwright/Puppeteer, e
**nenhuma flag de linha de comando resolve**. Pine na mesma linha do Playwright que ele
acompanha (`patchright==1.61.*`) e importe sempre de `patchright.async_api`.

**Headful sempre.** Esconder é **minimizar** via Win32 `ShowWindow(SW_SHOWMINNOACTIVE)`, e
isso foi medido em 04/08/2026 com a janela comprovadamente minimizada (`IsIconic`): `screen`
segue 1536x864, `devicePixelRatio` 1.25, barra de rolagem 15px, `visibilityState` continua
`visible`, `hasFocus()` continua `true`, cliques saem com `isTrusted: true`. O único efeito
observável é `requestAnimationFrame` caindo a ~2fps. Não use `--window-position=-32000,-32000`:
o Windows prende a janela na área de trabalho virtual **e o Chrome persiste a posição** em
`Preferences → browser.window_placement`, então o efeito sobrevive à remoção da flag.

### 3.2 A regra que sai do seu cluster em inglês

**O idioma da conta vive no conteúdo, nunca no navegador.**

A tentação é dar `locale="en-US"` ao perfil que opera a conta em inglês. Não faça. É
exatamente a mentira removida em 12/08/2026, e ela não compra nada: um brasileiro operando
uma conta em inglês é banal e perfeitamente coerente; um Chrome que se declara `en-US` numa
máquina `America/Sao_Paulo`, com fontes pt-BR e teclado ABNT2, não é. **Nenhum perfil recebe
`locale`, `timezone_id` ou `user_agent`, em nenhuma hipótese.**

O que muda por mercado é a `Variant` (§7) e o fuso do **agendamento** (§8) — dados do
domínio, não do navegador.

### 3.3 O que de fato vincula suas contas (e não é o canvas)

Com 10–25 contas na mesma máquina, todos os perfis terão fingerprint idêntico. Isso é
verdade, e **não** implica que as plataformas vinculam as contas por aí. Em ordem de força:

1. **Cookies e device-IDs em `localStorage`/IndexedDB** — o vinculador mais forte, e você
   **já o separou de graça**: `user_data_dir` distinto = jarra de cookies distinta.
2. **IP** — compartilhado. É o eixo real, e o remédio é teto, não disfarce (§8.6).
3. **Grafo comportamental e de conteúdo** — o mesmo MP4 em seis contas no mesmo minuto,
   sempre na mesma ordem de rede. É o mais denunciador **e o mais barato de consertar**.
4. **Dados de recuperação** — mesmo e-mail, mesmo telefone.
5. **Canvas/WebGL/screen/UA** — idênticos, sim. E fracos: milhões de máquinas compartilham
   `1536x864 @1.25 / Chrome / Intel iGPU`. Como vinculador isolado vale pouco.

Conclusão operacional: **forjar entropia em (5) é otimizar a variável errada.** O ganho
marginal é quase zero e o custo é uma mentira nova — o modo de falha medido do projeto.

### 3.4 Veredito de infra: sem proxy, sem VM, sem anti-detect

Para 10–25 contas próprias, num IP residencial e numa máquina, **a conta fecha** (a
aritmética está em §8.6). E cada alternativa compra pouco e custa caro:

| Caminho | Custo real |
|---|---|
| Proxy residencial por perfil | (i) IP em outra geografia contra o timezone e o `navigator.languages` da máquina **recria exatamente a incoerência que o projeto removeu** — para ficar coerente você precisa voltar a forjar `locale`/`timezone_id`; (ii) IP residencial vendido é **compartilhado**: você herda o histórico de outro, muitas vezes pior que seu IP doméstico limpo; (iii) proxy que cai no meio de um upload de 8 minutos é um modo de falha novo numa operação longa. |
| VM/máquina por perfil | Único caminho com fingerprint genuinamente distinto **e** coerente. Custo de licença, RAM e orquestração que 20 contas não justificam. |
| Anti-detect (Multilogin/GoLogin/Dolphin) | É proxy + forja de fingerprint. Contradiz a tese medida. **Rejeitar.** |

**Deixe a porta aberta sem atravessá-la:** o desenho acomoda proxy por perfil se um dia a
medição pedir — `proxy=` em `launch_kwargs` derivado da linha `Profile`, com locale, timezone
e geo trocados **em conjunto e nunca em pedaço**. Um proxy sem os três casados é pior que
proxy nenhum.

**Onde a relação É declarável, declare.** Business Suite, admin de Company Page, gerente de
canal: uma conta a que você tem acesso concedido não é vinculada suspeitamente, é
**documentada** — o mesmo IP passa a ser evidência a favor. Isso vale para Meta, LinkedIn e
YouTube. **Não vale para TikTok e X**, e é exatamente por isso que o risco se concentra lá.

### 3.5 Cloudflare e o `cf_clearance`

> *"Um `cf_clearance` velho é PIOR que nenhum: sem ele você faz o desafio uma vez; com ele
> mal casado, você faz para sempre."* — `tools/reset_session.py:12-16`

O token é emitido para o navegador que resolveu o desafio, **atrelado ao UA daquele
momento**. Se o navegador muda de identidade, o token deixa de bater e o desafio volta para
sempre. Traga o `reset_session.py --cloudflare`: apaga só os cookies `cf_*`/`__cf*` do SQLite
do perfil e **preserva o login**. Deixe o `Local State` de fora (ele guarda a chave DPAPI que
decifra os cookies).

O **interstitial** da Cloudflare se resolve sozinho em segundos — e a lição de 08/09/2026,
aprendida duas vezes no mesmo dia, é: **espere o ALVO, não a ausência do obstáculo.** A
Cloudflare remove o widget e **só então** navega; quando não conclui, sobra uma casca com o
Ray ID. Uma espera que olha o widget sumir dá "passou", e o erro real aparece 20s depois no
lugar errado.

### 3.6 Comportamento: a segunda pergunta

> *"O fingerprint responde quem é você; o comportamento responde você é uma pessoa? Um
> navegador perfeitamente disfarçado que carrega três páginas no mesmo milissegundo e envia
> propostas a cada 30 segundos cravados continua sendo obviamente um robô."* — `humanize.py:3-7`

Traga `services/humanize.py` inteiro, com as duas regras não óbvias intactas:

- **Campo curto digita, texto longo cola.** `fill()` injeta via CDP: nenhum `keydown`, valor
  atômico. Mas digitar 1500 caracteres tecla a tecla também não é humano — as pessoas colam.
  `TYPING_MAX_CHARS = 60`; acima disso, `keyboard.insert_text`.
- **Nada de intervalo constante.** Toda pausa sai de `random.uniform`.
- **O timeout tem que sair da mesma conta que a duração.** `_typing_timeout(text, delay)` =
  `3000 + len(text) * (delay + 80)`. O bug original — 5000ms fixos — não fazia falhar: fazia
  **truncar a resposta** e seguir em frente. Guarde esse modo de falha; ele reaparece em §9.

Primitivas a herdar sem mudança: `jitter`, `pause`, `dwell` (permanência antes de agir — *"o
código anterior ia de goto para parse em zero milissegundo, o que é fisicamente impossível
para um leitor humano"*), `human_scroll`, `human_click` (mouse por cima, ponto **aleatório**
do elemento — *"uma sequência de cliques todos no pixel central de cada botão é um padrão que
nenhum mouse humano produz"*), `human_type`, `paste_text`.

E o escalonamento de abas: 0,4 a 1,6s sorteado entre aberturas, porque *"três abas nascendo
no mesmo milissegundo é a assinatura que nenhum disfarce de navegador desfaz."*

### 3.7 Verificação: teste coerência, nunca sinal isolado

> *"O teste antigo afirmava que o WebGL não é genérico e passava — porque o playwright-stealth
> mentia na string do vendor enquanto o render continuava sendo SwiftShader. **O teste media
> a mentira, não a verdade.** Daí a regra: não teste sinais isolados, teste a COERÊNCIA entre
> eles. Um navegador que responde `pointer: coarse` num Windows desktop não está mal
> disfarçado — está gritando."* — `tests/test_stealth.py:3-17`

Traga os dois, quase sem tocar:

- **`tools/fingerprint_check.py`** — sonda única que colhe UA, `userAgentData`, `webdriver`,
  plugins, languages, `hardwareConcurrency`, `window.chrome`, media queries `pointer`/`hover`,
  **largura da barra de rolagem** (forçando `height: 5000px`), WebGL via
  `WEBGL_debug_renderer_info`, `devicePixelRatio`, `screen`/`window`, **cdpLeak**, e vestígios
  no `window`. Captura o `Sec-CH-UA` **realmente enviado** via `page.on("request")` — *"é o que
  o servidor vê, e é onde o UA falso é pego na mentira."* Exit code = nº de contradições.
- **`tests/test_stealth.py`** — as mesmas asserções como pytest, marcadas `slow`, importando
  `launch_kwargs` **de produção**. Um diagnóstico que monta a própria configuração mede a si
  mesmo, não o app. Por isso `launch_kwargs()` fica em nível de módulo.

Grave um baseline novo no primeiro dia. Sem ele, "consertamos" e "achamos que consertamos"
seguem indistinguíveis.

---

## 4. Pool de perfis: hubs e singles

### 4.1 Perfil ≠ conta — a decisão que reorganiza tudo

| Rede | O que é "a conta" | Quantos logins de navegador |
|---|---|---|
| Facebook | uma **Página**, administrada de um perfil pessoal | **1** para N Páginas |
| Instagram | conta profissional **vinculada à Página** (aparece no Business Suite) | **1** para N contas |
| LinkedIn | uma **Company Page**, administrada do perfil pessoal | **1** para N Pages |
| YouTube | um **canal** (conta de marca) | **1** conta Google para N canais |
| TikTok | login próprio | **1 por conta** |
| X | login próprio | **1 por conta** |

Com 20 contas suas, isso dá tipicamente **~3 perfis "hub"** (Meta, LinkedIn, Google) **+
~8–12 perfis "single"** (um por conta de TikTok e de X). Não 20 perfis. Consequências
diretas: o teto de contextos abertos cai muito, a RAM deixa de ser o problema central, e o
modelo de dados precisa de `Account` **separada** de `Profile` (§7).

> ⚠️ Uma conta de Instagram só cai no hub do Meta se estiver **vinculada a uma Página**.
> Contas de criador não vinculadas viram singles. Faça esse inventário **antes** de
> dimensionar o pool — ele muda o número de perfis mais do que qualquer outra decisão.

### 4.2 A assimetria hub/single, e por que ela organiza o resto

|  | Hub (Meta, LinkedIn, Google) | Single (TikTok, X) |
|---|---|---|
| Contas por perfil | muitas | uma |
| Blast radius de perder o login | **catastrófico** | uma conta |
| Contenção do lock de perfil | **alta** (tudo passa por ele) | nula |
| Custo de reaquecer | alto (SPA pesada) | baixo |
| Política de evicção | **fixado** | evacuável à vontade |

Três consequências concretas:

**(a) Evicção LRU com hubs fixados e vagas reservadas.** Evacuar o hub do Meta para abrir o
TikTok de uma conta troca 1–2s de ganho por reaquecer uma SPA pesada e mexer no único login
que governa dez contas.

**(b) Os dois locks trocam de papel entre hub e single — e é por isso que os dois são
necessários.** No hub, todas as Páginas e todos os IG passam pelo mesmo `_perfil[slug]`: ele
já serializa tudo, e o `_rede[network]` é quase redundante. No TikTok são oito perfis
distintos numa rede só, e o `_rede["tiktok"]` é a **única** coisa que impede oito contas do
mesmo IP agindo juntas. Manter os dois não é conservadorismo: cada um é load-bearing num
cenário em que o outro não faz nada.

**(c) Backup do perfil hub é operação de primeira classe.** Perder `profiles/meta` é perder o
acesso a todas as Páginas de uma vez, com 2FA para refazer. Copie o diretório do perfil
**junto do `Local State`** (que guarda a chave DPAPI dos cookies — o `reset_session.py` já
documenta isso), restaurável **na mesma máquina e no mesmo usuário do Windows**, nunca em
outra. Faça o backup com o Chrome **fechado**: o Chromium só grava os cookies no disco quando
fecha direito.

### 4.3 O `ProfilePool`

Hoje `BrowserManager` funde três coisas num objeto e num `_op_lock`: identidade (quem o site
vê), recurso (quantos Chromes cabem) e plausibilidade (uma pessoa faz uma coisa de cada vez).
Com N perfis esses eixos divergem e cada um precisa da própria primitiva.

```python
class ProfilePool:
    def __init__(self, root: Path, max_open: int = 3, pinned: set[str] = frozenset()) -> None:
        self._playwright: Playwright | None = None            # UM por processo
        self._vivos: OrderedDict[str, _LiveProfile] = OrderedDict()   # LRU
        #: Nível 1 — UMA operação por perfil. Herdeiro direto do `_op_lock`.
        self._perfil: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        #: Nível 2 — nunca duas CONTAS DA MESMA REDE agindo do mesmo IP.
        #: Não existe hoje porque só havia um perfil. É o que segura o TikTok.
        self._rede: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)
        #: Nível 3 — teto de contextos vivos. É RECURSO, não comportamento.
        self._vagas = asyncio.Semaphore(max_open)
        self._pinned = pinned                                  # hubs
        self._breaker = Breaker()

    @asynccontextmanager
    async def session(
        self, *, profile: str, network: str, reason: str, tabs: int = 1
    ) -> AsyncIterator[list[Page]]:
        """O único caminho de acesso. `profile` e `network` são OBRIGATÓRIOS.

        Sem default, e de propósito: no app de freelas `platform="*"` existia para as
        chamadas posicionais antigas continuarem valendo. Aqui um `"*"` significaria
        "tranque o portão de TODAS as redes", serializando a operação inteira em
        silêncio — a pior forma de um default errado.
        """
```

**Ordem de aquisição: rede → perfil → vaga. Sempre.** Um perfil age em várias redes; se uma
operação pegasse o perfil e pedisse a rede enquanto outra segura a rede e pede o perfil, você
tem ciclo. Ordem total fixa elimina.

O `reason` continua indo para o log — *"saber quem estava segurando é a diferença entre
depurar e adivinhar."*

**O portão de rede não é mutex simples.** Um upload de 8 minutos é byte subindo, não pessoa
clicando; segurar o portão durante ele serializa a operação inteira atrás de um vídeo grande.
Solte-o durante a **transferência** e reimponha **antes do clique que publica** — que é o
gesto que ele existe para espaçar. Duas transferências simultâneas do mesmo IP parecem duas
abas de uma pessoa; duas **publicações** no mesmo segundo, não. Some um `min_gap` no release
(§8.6) para que uma rajada de vencidas saia gotejando.

### 4.4 Ciclo de vida

```python
@dataclass(slots=True)
class _LiveProfile:
    slug: str
    context: BrowserContext
    tab: Page | None
    manual_hold: bool = False       # POR PERFIL, não global
    opened_at: datetime
    last_used_at: datetime
```

- **Evacuar é `context.close()`, NUNCA kill.** O `_kill_leftover_browsers` é rede de
  segurança de *startup*, não ferramenta de rotina: o Chromium só grava cookies ao fechar
  direito, e matá-lo a cada troca de perfil reproduziria, de dentro do app, exatamente o bug
  do "pede login toda vez" que ele existe para consertar.
- **Só evacue perfil cujo lock está livre.** Se nada é evacuável, **espere**: reabrir custa
  1–2s e uma publicação dura minutos; a espera some no ruído.
- **Reaper de ociosidade** como `asyncio.Task`, fechando contexto parado além de N minutos
  mesmo abaixo do teto. Dois motivos: um Chrome vivo segura o lock do perfil e impede você de
  logar à mão naquela conta; e uma aba de rede social aberta em background faz sync, autoplay
  e telemetria em nome de uma conta sem que ninguém tenha pedido.
- **`manual_hold` por perfil**, não global: você logando no TikTok da conta A não pode parar
  a publicação no LinkedIn.

### 4.5 Disjuntor por par, com escalada

A pergunta certa é: *um captcha do TikTok no perfil A é evidência sobre o quê?* Sobre a conta
A — não sobre o TikTok da conta B. Mas **três desafios em três perfis diferentes na mesma
hora não são três problemas de conta: são um problema de IP.**

```python
BlockKey = tuple[str, str]      # (rede, perfil); "*" = todas / todos

class Breaker:
    #: Quatro chaves consultadas, da mais específica para a mais ampla:
    #: (r,p) → (r,*) → (*,p) → (*,*)
    _blocks: dict[BlockKey, tuple[str, datetime]]
    _eventos: deque[tuple[str, str, datetime]]      # histórico curto, só para a escalada

#: N desafios na MESMA rede, em perfis DIFERENTES, dentro da janela → escala para (rede, "*").
#: Dois, e não três: com N contas, esperar o terceiro é esperar a terceira conta ser marcada.
ESCALADA_N = 2
ESCALADA_JANELA = timedelta(hours=1)
BLOCK_COOLDOWN = timedelta(hours=2)
```

Isso preserva a lição do `_blocks` atual (*"um desafio em QUALQUER lugar parava TUDO... um
captcha na Upwork mataria a fila da Workana junto"*) e a estende: com N perfis, o disjuntor
por rede volta a ser errado — **exceto** quando a evidência atravessa perfis, que é o único
caso em que ela é sobre o IP e não sobre a conta.

Duas regras herdadas literalmente:

- **Recheque o disjuntor DENTRO do lock.** Ele pode ter sido aberto por quem estava na frente
  na fila.
- **Nunca se libere sozinho com confiança.** O cooldown de 2h é *"um piso de segurança para o
  caso de o app ficar aberto sozinho"*; a liberação real é humana, por rota.
- **Suspensão ≠ desafio.** *"Um captcha passa em duas horas; uma conta suspensa não passa. O
  disjuntor comum expira sozinho e volta a bater na mesma porta — que é o pior comportamento
  possível diante de uma suspensão, porque cada nova tentativa é mais evidência contra a
  conta."* Cooldown separado, longuíssimo, e marcadores próprios no YAML.
- **`screenshot_evidence()` no momento do bloqueio.** *"Sem isto, 'fomos bloqueados' é
  indepurável: você não sabe se era captcha, manutenção do site ou um seletor que mudou. A
  foto responde em 2 segundos."* Num hub, mostre na UI **quais contas** o bloqueio derrubou —
  isso precisa estar visível, não deduzido.

### 4.6 Três bugs do código atual que você NÃO deve copiar

**(a) Casamento de perfil por substring do cmdline.** `_pids_do_perfil` e
`_kill_leftover_browsers` procuram o diretório do perfil como substring da linha de comando.
Com um perfil só é seguro. Com N, `profiles/acme` é prefixo de `profiles/acme-2`: minimizar a
janela de um minimiza a do outro, e um kill de um **mata o Chrome do outro no meio de um
upload**. Case pelo token exato:

```python
def _user_data_dir_do_processo(cmdline: list[str]) -> str | None:
    for arg in cmdline:
        if arg.startswith("--user-data-dir="):
            return arg.split("=", 1)[1].rstrip("\\/").lower()
    return None
```

Mantenha, porém, a regra de ouro do original: casar pelo diretório de perfil é **a única
coisa** que separa o navegador do app do seu Chrome pessoal. *"Nunca afrouxar."*

**(b) O default `platform: str = "*"` em `session_pages`.** É artefato de migração — o
docstring diz isso. Num repo novo não há chamada antiga, e o default silencioso trancaria
todas as redes. Torne `network` e `profile` obrigatórios.

**(c) O `_confirmar` que retorna em silêncio.** Ver §9.1 — é o mais caro dos três.

---

## 5. Sessões e 2FA em escala

Com ~12 perfis × 6 redes, sessão expirada deixa de ser evento e vira custo operacional
recorrente. E é o modo de falha mais traiçoeiro que o FREELA2 documenta:

> *"Deslogado, a Workana devolve a página de login com HTTP 200, o parser não acha card
> nenhum, e a busca termina bem com zero projetos. Você achava que não havia trabalho, quando
> na verdade estava deslogado."*

Numa publicação isso é pior: o composer não abre, o adapter conclui "não deu", e você tem uma
falha cuja causa real (sessão caída) é indistinguível de um seletor quebrado.

O que o guia prescreve:

- **Marcador POSITIVO de login por rede no YAML, não só o negativo.** O `logged_out_marker`
  pega o caso da página de login; o `logged_in_marker` pega o caso — real na Upwork — do site
  que mostra conteúdo parcial a deslogados. Redes sociais fazem isso o tempo todo.
- **Checagem de saúde barata antes de cada publicação**, dentro da sessão que já está aberta.
  Não abra um contexto só para conferir.
- **`NotLoggedIn` e `ChallengeDetected` são exceções diferentes com tratamento oposto**:
  *"sessão caída se resolve LOGANDO; desafio se resolve PARANDO. Cada nova tentativa contra um
  bloqueio ativo confirma para a plataforma que existe um robô do outro lado, e é assim que um
  bloqueio leve vira um pesado."*
- **Tela de Sessões**: uma linha por (perfil, rede) com estado vivo/expirado/desafiado, última
  verificação e botão "logar agora" que chama `begin_manual(url)` no perfil certo, mostra a
  janela e devolve o controle quando você terminar.
- **TOTP local para as contas próprias.** É o que qualquer gerenciador de senhas faz. Guarde a
  seed no mesmo SQLite, sob a mesma redaction `__KEEP__` das outras chaves, e **nunca** a
  devolva por `GET /settings`. Isso torna o relogin uma operação de segundos em vez de uma
  caça ao celular ×12.
- **Uma conta por `user_data_dir`, sempre.** Duas sessões da mesma rede na mesma jarra de
  cookies fazem um logout cascatear e apagam a única separação forte que você tem de graça.

---

## 6. Upload de mídia: a peça que não existe hoje

`grep -r "set_input_files\|expect_file_chooser" backend/src` devolve **zero**. Os "anexos" da
Workana são arquivos já hospedados na plataforma, selecionados por nome visível. Nunca subiu
um byte, e não há Pillow nem ffmpeg. Esta seção é toda construção nova — mas a **disciplina**
é herdada: agir e **verificar**, nunca agir e torcer.

### 6.1 Os três caminhos, e a ordem importa

**A — `set_input_files` no `input[type=file]` escondido. Preferido.** A maioria dos uploaders
SPA renderiza um input `display:none` e um botão estilizado que chama `input.click()`. O
Playwright **não aplica checagem de visibilidade a `input[type=file]`**, então funciona no
input escondido. É determinístico e não tem corrida.

**B — `expect_file_chooser`.** O diálogo nativo do Windows é modal ao processo do browser, o
CDP não o alcança, e uma operação presa nele fica **segurando o lock do perfil** até estourar
— num hub, isso congela dez contas. O `expect_file_chooser` é exatamente a interceptação que
evita isso: o Playwright captura `Page.fileChooserOpened` e **o diálogo nativo nunca abre**.

> **O bug mais caro desta seção:** a interceptação tem que estar **ARMADA ANTES do clique**.
> Escrever "clica, depois espera" abre o diálogo de verdade e trava tudo.

```python
async def enviar_arquivo(
    page: Page, caminhos: list[Path], *,
    input_chain: list[str], button_chain: list[str],
    timeout_ms: int = 20_000,
) -> str:
    """Entrega arquivos ao formulário. Devolve o caminho usado ("input" | "chooser")."""
    if (inp := await first_match(page, input_chain)) is not None:
        await inp.set_input_files([str(p) for p in caminhos])
        return "input"

    botao = await first_match(page, button_chain)
    if botao is None:
        raise RuntimeError("nem input de arquivo nem botão de seleção nesta tela")

    async with page.expect_file_chooser(timeout=timeout_ms) as info:   # ARMA
        await humanize.human_click(botao)                              # depois clica
    chooser = await info.value
    if len(caminhos) > 1 and not chooser.is_multiple():
        raise RuntimeError("esta tela aceita um arquivo só — o carrossel não cabe aqui")
    await chooser.set_files([str(p) for p in caminhos])
    return "chooser"
```

**C — drag & drop sintético.** Fabrica um `DataTransfer` e despacha `drop`. **Último recurso,
documentado como tal**, porque a cadeia de eventos é fabricada e o `drop` sai com
`isTrusted: false`. É a única primitiva do sistema que mente, e por isso não deve ser o padrão
de nenhuma rede. Se um dia for a única saída numa rede, isso é informação **sobre aquela
rede**, não sobre a função.

### 6.2 Esperar o processamento sem `sleep` cego

Quatro sinais, do mais causal ao mais semântico:

1. **A resposta HTTP do upload** (`page.expect_response(predicado)`) — o único sinal
   causalmente ligado ao upload, e o mais frágil (URLs internas mudam). Predicado vindo do YAML.
2. **A barra de progresso** (`[role=progressbar][aria-valuenow]`) — serve para **medir**, não
   para concluir.
3. **O `blob:` virando URL de CDN no preview** — a diferença entre "o navegador está te
   mostrando o seu arquivo local" e "o servidor tem o arquivo".
4. **O botão de avançar/publicar saindo de `disabled`** — o sinal **semântico** de pronto: a
   UI não deixa prosseguir enquanto a mídia não for utilizável. O mais robusto e o menos
   frágil. Prefira este como condição de conclusão.

**O relógio é do progresso, não da parede.**

```python
async def aguardar_processamento(
    page: Page, *,
    pronto_chain: list[str], progresso_chain: list[str], erro_chain: list[str],
    sem_avanco_s: float = 90.0,        # watchdog de ENVIO
    transcode_s: float = 8 * 60,       # espera de PROCESSAMENTO (fica sem progresso)
    teto_absoluto_s: float = 45 * 60,
    on_progress: Callable[[UploadProgress], Awaitable[None]] | None = None,
) -> UploadProgress:
    """Espera o site aceitar a mídia.

    Um teto de PAREDE é a escolha errada num upload de vídeo: 300MB numa conexão ruim
    leva 8 minutos legitimamente, e o mesmo teto que cobre isso deixa uma barra travada
    em 3% consumir 8 minutos antes de falhar. O watchdog mede outra coisa — "faz 90s que
    o número não muda" — e essa condição é FALSA num upload lento e VERDADEIRA num morto.

    Duas etapas, com relógios diferentes, e confundi-las mata upload saudável: depois de
    100% vem o TRANSCODE, que fica minutos sem mexer em nada. Aplicar ali o watchdog de
    90s aborta o que está dando certo.
    """
```

O teto absoluto existe para o site travar de vez, mas **nunca deve ser quem dispara**. Se
disparar, é bug. E reporte o progresso pelo bus: um upload de 8 minutos sem nada na tela é
indistinguível de um app travado.

### 6.3 Verificação em três momentos

**(1) Anexou?** Duas leituras, porque provam coisas diferentes:

```python
n = await inp.evaluate("el => el.files.length")   # o NAVEGADOR aceitou
# + a contagem de thumbnails que O SITE renderizou
```

A primeira prova o DOM; a segunda, a opinião do site. Divergência entre as duas é diagnóstico,
não ruído.

**(2) Processou?** = `aguardar_processamento`.

**(3) Publicou?** **A única prova forte é o permalink.** Toast de sucesso não é post.

```python
@dataclass(slots=True)
class PublishResult:
    ok: bool
    post_url: str = ""          # o permalink — a ÚNICA prova forte
    verified_by: str = ""       # "permalink" | "feed" | "toast"
    message: str = ""
    evidence_shot: str | None = None
    discovered_options: dict[str, list[str]] = field(default_factory=dict)
```

`discovered_options` vem direto do `ProposalResult` atual, e o motivo se repete aqui: dropdowns
cujas opções **não existem no DOM antes do clique** não são capturáveis por fixture. Em vez de
listas escritas de memória, o adapter **lê do site e devolve**; a rota grava nos Settings. *"Um
rótulo que a plataforma mude conserta-se sozinho na conferência seguinte."*

Onde a rede não devolve link, use um **reconciliador**: abre a página de posts da própria conta
e casa por prefixo de legenda + janela de tempo. Estado correspondente: `NEEDS_CHECK`, que
**nunca reexecuta sozinho**. A regra vem do `recover_orphaned_sends`, com uma diferença de grau
que muda a categoria: uma proposta duplicada incomoda um cliente; **um post duplicado é público,
é visto pela audiência e não se desfaz em silêncio.**

### 6.4 Pré-voo: o item de maior retorno do sistema

Move a falha de "o site recusou 8 minutos depois" para "sabíamos antes de abrir o Chrome".

```python
# media/probe.py, media/preflight.py, media/render.py

@dataclass(frozen=True, slots=True)
class MediaProbe:
    """O que o arquivo É. Lido uma vez com ffprobe/Pillow, cacheado por sha256."""
    path: Path; kind: str; width: int; height: int
    duration_s: float | None; fps: float | None
    video_codec: str | None; audio_codec: str | None; has_audio: bool
    bytes: int; container: str; sha256: str

@dataclass(frozen=True, slots=True)
class MediaSpec:
    """O que uma rede ACEITA, numa superfície. Vem de `specs/<rede>.yaml`, versionado
    junto do código e recarregável como os seletores."""
    spec_id: str                 # "instagram:reels:v1" — VERSIONADO
    aspect_min: float; aspect_max: float; aspect_preferred: float | None
    min_width: int; max_pixels: int | None
    duration_min_s: float | None; duration_max_s: float | None
    max_bytes: int
    video_codecs: frozenset[str]; audio_codecs: frozenset[str]
    containers: frozenset[str]
    max_items: int
    caption_max_chars: int

@dataclass(slots=True)
class PreflightIssue:
    severity: str    # "block" | "fix" | "warn"
    code: str        # "aspect" | "duration" | "codec" | "size" | "caption"
    message: str
    recipe: str = "" # o comando ffmpeg exato, quando é "fix"
```

Decisões a nomear:

- **Três severidades, e a distinção é o produto.** `block` = recusamos e dizemos por quê (um
  vídeo de 20 min para Reels — cortar não é decisão nossa). `fix` = normalizamos
  deterministicamente (HEVC→H.264, downscale, remux MOV→MP4, pad dentro de um delta pequeno).
  `warn` = passa, mas degrada.
- **Nunca cortar automaticamente.** Corte decide enquadramento, e enquadramento é editorial.
  **Pad** (letterbox) é seguro; **crop** não é. Crop existe como escolha explícita por
  publicação, com `crop_rect` gravado.
- **`spec_id` versionado.** Quando o Instagram subir o limite de Reels, `instagram:reels:v1` →
  `v2`, e as renditions antigas param de ser reaproveitadas **em silêncio**. É o mesmo
  mecanismo dos marcadores versionados de migração do `session.py`.
- **Pré-voo roda no SALVAR, não no publicar.** Descobrir que a mídia é inválida às 18:00 de
  terça é descobrir tarde demais. No publicar, roda só uma recheca barata (o arquivo pode ter
  sumido).
- **ffmpeg embarcado (~80MB no instalador).** Divergência consciente do precedente "use o
  binário real da máquina" que vale para o Chrome: o Chrome está lá, o ffmpeg não. Pillow
  resolve imagem — mas **não lê HEIC sem plugin**, e foto de celular é HEIC: trate como `block`
  com mensagem específica.
- **Dedupe de renditions.** Um post para 6 redes costuma precisar de 2 arquivos distintos
  (9:16 e 1:1), não 6. Chave `(sha256, spec_id)`; specs que resolvem para a mesma receita
  compartilham arquivo.

### 6.5 Restrições por rede

> ⚠️ **Isto é uma SEMENTE, não uma verdade** — mesma disciplina do `upwork_duration_options`.
> Três linhas mudaram nos últimos ~18 meses (Shorts 60s→3min, Reels 90s→3min, carrossel IG
> 10→20). **Verifique cada linha contra o site antes de confiar**, e trate um `block` de
> pré-voo que o site aceita como sinal de que a spec envelheceu — não como bug do site.

| Rede | Superfície | Aspecto | Duração | Tamanho | Codec | Legenda | Múltiplos |
|---|---|---|---|---|---|---|---|
| Instagram | feed imagem | 4:5 → 1.91:1 | — | ~30MB | JPEG/PNG | 2.200 | 20 |
| Instagram | Reels / feed vídeo | 9:16 (0.5625) | 3s–3min | ~4GB | H.264/HEVC + AAC, ≤60fps | 2.200 | 20 (misto) |
| Facebook | feed imagem | livre (1.91:1 → 4:5 recom.) | — | ~30MB | JPEG/PNG | 63.206 | 10+ |
| Facebook | feed vídeo | 16:9 → 9:16 | até 240min | ~10GB | H.264 + AAC | 63.206 | — |
| Facebook | Reels | 9:16 | 3s–90s | ~4GB | H.264 | 2.200 | — |
| LinkedIn | post | 1:2.4 → 2.4:1 | 3s–30min | 5GB vídeo / ~36MB img | H.264 + AAC | 3.000 | carrossel = PDF |
| X | post | 1:3 → 3:1 | ≤2:20 grátis / até 4h Premium | 512MB grátis / 16GB Premium | H.264 High + AAC LC | **280 grátis / 25.000 Premium** | 4 imagens |
| TikTok | upload web | 9:16 preferido | 3s–10min | ~2GB web | H.264/H.265; MP4/MOV/WEBM | 2.200 | fotos até ~35 |
| YouTube | Shorts | ≤1:1, vertical | ≤3min | limite geral da conta | H.264 | título 100 / descr. 5.000 | — |
| YouTube | longo | 16:9 | ≤15min não verificado / ≤12h verificado | 256GB | H.264/VP9/AV1 | título 100 / descr. 5.000 | — |

Três consequências de desenho saem direto daqui:

- **280 contra 63.206 é 225× de amplitude.** É a prova de que a legenda não pode ser uma só —
  ver §7.
- **9:16 contra 16:9 contra 4:5** força renditions distintas por superfície, e é por isso que o
  corte tem que sair do navegador para o ffmpeg: lá é determinístico, testável sem rede e sem
  risco de conta.
- **Duração é o principal gerador de `block`** — é a única dimensão que não se conserta sem
  decisão editorial.

---

## 7. Modelo de dados: fan-out de dois níveis

O seu modelo de conteúdo — clusters por idioma/mercado, com repetição dentro do cluster e
variação entre clusters — **não é um fan-out plano**. São dois níveis:

```
Profile ──< Account
                │
Post ──< Variant ──< Publication >── Account
  (a ideia)  (idioma/mercado)   (conta × superfície)
                │                      │
                └──< MediaAsset        ├──< PublicationMedia >── MediaRendition
                                       └──< PublicationAttempt
```

### 7.1 Por que `Variant` precisa ser tabela, não coluna

1. **Seis contas pt-BR compartilham uma legenda.** Com fan-out plano, corrigir um typo são
   seis edições idênticas — e na sétima você esquece uma.
2. **A variante `en` não é "a mesma legenda traduzida".** Pode ter mídia diferente (legenda
   queimada, overlay de texto, thumbnail própria), e mídia diferente significa `MediaAsset`
   diferente. Isso não cabe numa coluna de texto por publicação.
3. **É onde a IA trabalha.** Uma chamada por `Variant` devolve todas as legendas por rede
   (§10), e o prefixo cacheável é a voz daquele cluster.

`Publication.caption` continua existindo, com a marca `caption_edited`, mas agora herda da
`Variant`. O ajuste fino por conta (uma menção, uma hashtag local) segue possível sem quebrar
o cluster.

### 7.2 As tabelas

```python
class Profile(SQLModel, table=True):
    """Uma IDENTIDADE DE NAVEGADOR. Vira um diretório de perfil.

    NÃO é uma conta. Um perfil dirige várias contas: um login do Meta comanda N Páginas
    e N contas de Instagram; um login do Google, N canais. Separar os dois é o que faz o
    pool ter 3 hubs + 10 singles em vez de 20 perfis.
    """
    slug: str          # nome do diretório, index/unique
    label: str
    kind: str          # "hub" | "single" — governa evicção e blast radius (§4.2)
    timezone: str = "America/Sao_Paulo"
    active: bool = True

class Network(SQLModel, table=True):
    """instagram | facebook | linkedin | x | tiktok | youtube.

    `name` é a CHAVE (banco, disjuntor, selectors.load); `display_name` é o RÓTULO.
    Mesma separação do adapter atual, e pelo mesmo motivo: bastaria um "99Freelas"
    para o acidente do `.lower()` acontecer.
    """

class Account(SQLModel, table=True):
    """O DESTINO: (perfil que a dirige) × (rede) × (handle)."""
    profile_id: int; network_id: int
    handle: str
    #: Para redes em que a conta é uma PÁGINA/CANAL dentro de um login: o identificador
    #: que o site usa para trocar de contexto. Vazio = o login É a conta (TikTok, X).
    surface_id: str = ""
    #: A que cluster de conteúdo esta conta pertence: "pt-br-pro", "en-pro"...
    cluster: str = ""
    timezone: str = ""          # herda do perfil quando vazio
    active: bool = True

class Post(SQLModel, table=True):
    """A IDEIA. Não conhece rede nem idioma."""
    title: str = ""             # interno, para achar na lista
    brief: str = ""             # a pauta
    # SEM `status`: é DERIVADO dos filhos. Ver 7.3.

class Variant(SQLModel, table=True):
    """A ideia num idioma/mercado. É o que os clusters compartilham."""
    post_id: int
    cluster: str                # casa com Account.cluster
    locale: str                 # "pt-BR" | "en" — do CONTEÚDO, nunca do navegador (§3.2)
    body: str = ""              # a legenda canônica desta variante, sem limite
    first_comment: str = ""     # hashtags do IG, thread do X

class MediaAsset(SQLModel, table=True):
    """Um arquivo de ORIGEM, pendurado na Variant. Imutável: nunca reescrito nem movido."""
    variant_id: int; ordinal: int = 0
    source_path: str; sha256: str
    kind: str; width: int; height: int
    duration_s: float | None; fps: float | None
    video_codec: str | None; audio_codec: str | None
    bytes: int; container: str; probed_at: datetime | None

class MediaRendition(SQLModel, table=True):
    """O arquivo DERIVADO que uma spec exige. CACHE, não verdade.

    Chaveado por (asset, spec_id): duas redes que pedem 9:16 H.264 recebem o MESMO
    arquivo. Sem isto, um post para 6 redes reencoda seis vezes o mesmo vídeo.
    """
    asset_id: int; spec_id: str          # unique juntos
    path: str; bytes: int; built_at: datetime
    #: O comando ffmpeg EXATO. Sem ele, "por que este arquivo ficou assim" é
    #: irrespondível seis meses depois.
    recipe: dict[str, Any]               # JSON

class PublicationStatus(StrEnum):
    DRAFT = "draft"
    SCHEDULED = "scheduled"
    PUBLISHING = "publishing"
    PUBLISHED = "published"
    FAILED = "failed"
    NEEDS_CHECK = "needs_check"        # o app caiu entre o clique e a confirmação
    NEEDS_DECISION = "needs_decision"  # venceu com o app fechado, atraso além do automático
    BLOCKED = "blocked"                # disjuntor aberto; volta SEM consumir tentativa
    SKIPPED = "skipped"
    CANCELLED = "cancelled"

class Publication(SQLModel, table=True):
    """UMA variante, numa CONTA, numa superfície. A unidade de trabalho do escalonador."""
    variant_id: int; account_id: int
    surface: str = "feed"                # feed | reels | short | long | story
    caption: str = ""                    # nasce da Variant
    caption_edited: bool = False         # a partir daqui, é INDEPENDENTE
    #: SEM default: o padrão do YouTube é "Privado" em alguns fluxos e "Público" em
    #: outros, e as duas formas de errar são ruins (publicar privado é no-op silencioso;
    #: publicar público o que era não listado é vazamento).
    visibility: str
    scheduled_for: datetime | None       # UTC, o único campo COMPARADO
    scheduled_local: str = ""            # a INTENÇÃO: "18:00 de terça"
    scheduled_tz: str = ""
    jitter_seconds: int = 0              # sorteado UMA vez, no agendamento (§8.3)
    status: PublicationStatus
    error: str | None; attempts: int = 0
    post_url: str = ""; verified_by: str = ""
    published_at: datetime | None; evidence_path: str | None

class PublicationMedia(SQLModel, table=True):
    """Qual rendition vai em qual publicação, em que ordem.

    Tabela à parte e não lista JSON: é aqui que moram "esta rede leva só as 3 primeiras
    do carrossel" e o `crop_rect` que ninguém consegue inferir.
    """
    publication_id: int; rendition_id: int; ordinal: int = 0
    crop_rect: dict[str, Any] | None

class PublicationAttempt(SQLModel, table=True):
    """Uma linha por tentativa, COM A ETAPA em que parou.

    Um contador `attempts` bastava no app de freelas, onde um envio é um formulário.
    Aqui a operação tem cinco etapas e dura minutos: "falhou três vezes em aguardando
    processamento" e "falhou três vezes em abrir o composer" são diagnósticos opostos, e
    o contador não distingue. É a diferença entre depurar e adivinhar.
    """
    publication_id: int; started_at: datetime; ended_at: datetime | None
    stage: str      # "abrir" | "anexar" | "processar" | "legenda" | "publicar" | "verificar"
    outcome: str    # "ok" | "erro" | "bloqueado"
    error: str | None; evidence_path: str | None
```

Duas regras herdadas do `models.py` atual, e que continuam valendo: **tudo tem `id`** (o v1
identificava por título+data), e **datas nunca são sobrescritas** — cada transição tem seu
campo, o que torna o funil mensurável. Use o helper `enum_col()` para gravar o **valor** do
enum, não o nome, para o banco falar a mesma língua do JSON entregue ao Flutter.

### 7.3 `Post` não tem coluna `status`

É derivado dos filhos (`draft` / `scheduled` / `partial` / `done` / `failed`). Mesma lição que
o projeto atual documenta ter pago caro com o score: *"o score é dado DERIVADO, não um fato
gravado"* — os ajustes estavam certos no banco e a tela mostrava valores velhos. Um
`Post.status` gravado dessincroniza na primeira falha parcial.

### 7.4 Por que falha parcial é cidadã de primeira classe

1. **É o caso normal, não a exceção.** Seis redes, seis fluxos independentes, seis sites que
   mudam sem avisar. P(as seis darem certo) = p⁶. Com p = 0,95 por rede — otimista para UI
   raspada — dá **74%**. Um post em cada quatro é parcial.
2. **A unidade de retentativa é a perna, nunca o lote.** Se o status mora no `Post`, retentar
   republica as cinco que deram certo. Um post duplicado é público e não se desfaz.
3. **A verdade depois de uma parcial é heterogênea.** Cinco pernas têm permalink; uma tem
   string de erro. Não existe campo no `Post` que caiba nas duas.
4. **Assimetria de custo entre pernas.** Reenviar 200MB para o YouTube porque a legenda do X
   estourou 280 caracteres é minutos de banda por um bug de texto.
5. **Três desfechos, não dois** — herdado literalmente do `_send_one`: `ok` / `falhou` /
   `BLOQUEADO`, com o bloqueado voltando a `SCHEDULED` **sem consumir tentativa**, porque não
   foi a publicação que deu errado. Copie esse trecho quase letra por letra.

---

## 8. Agendamento por calendário, e o planejador de capacidade

### 8.1 Publicar no instante, ou delegar o instante à plataforma?

Você decidiu automação por navegador, e isto **não** é uma proposta de API: **Meta Business
Suite, YouTube Studio e LinkedIn têm agendamento nativo**, e automatizar "abrir o Business
Suite, montar o post, escolher 18:00 de terça, clicar em Agendar" é 100% navegador.

| | Delegar o instante | Publicar no instante |
|---|---|---|
| App precisa estar vivo às 18:00 | **não** | sim |
| Falha de energia / máquina dormindo | irrelevante | mata a publicação |
| Contenção do lock do hub | baixa (delega em lote, num acesso só) | alta |
| Verificação | "a plataforma diz que está agendado" | permalink de verdade |
| Controle do momento exato | da plataforma | seu |

**Recomendação: suporte aos dois, com o modo declarado por `(rede, superfície)` em YAML.**
Delegue onde a plataforma agenda bem (FB, IG via Business Suite, LinkedIn, YouTube) e publique
no instante onde não agenda (X sem Premium, TikTok). Isso derruba drasticamente a superfície de
falha do sistema, e a §8 inteira continua valendo — para as redes delegadas ela decide *quando
enfileirar o agendamento*, não *quando clicar em publicar*.

### 8.2 O escalonador

O `QueueDrainer` pergunta "o que existe?" e dorme um intervalo sorteado. O escalonador pergunta
"o que está NA HORA?" e dorme **até o próximo vencimento** — o que cria um requisito que o
drainer não tem: **agendar algo novo precisa ACORDAR o sono.**

```python
class PublicationScheduler:
    """Uma asyncio.Task, no molde do QueueDrainer e do LeadPoller."""

    def __init__(self) -> None:
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()
        #: Acorda o sono quando a AGENDA muda. O drainer não precisava disto.
        self._acordar = asyncio.Event()

    def notify_changed(self) -> None:
        """A rota chama isto depois de agendar/editar/cancelar."""
        self._acordar.set()

    async def _dormir_ate(self, quando: datetime) -> None:
        """Espera até `quando`, acordando por parada ou por mudança de agenda.

        Com TETO de 5 minutos por rodada, e o laço reavalia. Um `sleep` de nove horas
        atravessa suspensão do Windows, mudança de relógio e horário de verão — e o
        asyncio não promete nada sobre nenhum dos três. Reavaliar de 5 em 5 minutos
        custa nada e torna o laço indiferente a tudo isso.
        """
```

Traga do drainer, sem inventar: `asyncio.Event` como **sleep interrompível** (`asyncio.wait_for`
sobre `self._stop.wait()`) — o botão de pânico para na hora, não no fim do sono; e
`except Exception: log.exception(...)` **dentro** do laço, para *"nunca deixar o escalonador
morrer em silêncio"*.

Recuperação no boot, do `recover_orphaned_sends`: qualquer coisa em `PUBLISHING` vai para
`NEEDS_CHECK` e **nunca reexecuta**.

### 8.3 Jitter: unilateral, e sorteado uma vez só

- **`jitter_before = 0`. Nunca publicar adiantado.** Um post que sai antes da hora pode furar
  embargo ou lançamento coordenado. Isto é asserção, não ajuste.
- **`jitter_after`**: `random.uniform(0, publish_jitter_max_seconds)`, padrão 0–600s. Aditivo e
  unilateral — **não** é o `humanize.jitter`, que é multiplicativo em torno de uma base.
- **Sorteado UMA vez, no agendamento, e gravado** em `Publication.jitter_seconds`. Sorteado a
  cada volta do laço, o alvo andaria para frente e para trás, a publicação venceria e
  "desvenceria", e o log ficaria ilegível.

### 8.4 Escalonamento em dois eixos — e o segundo é o que importa

**Eixo 1, entre redes do mesmo post:** espaçamento sorteado de 4–25 min entre as pernas, **com
a ordem das redes embaralhada por post** — sempre-Instagram-primeiro é uma assinatura por si só.

**Eixo 2, entre contas do mesmo cluster: este é o mecanismo de segurança mais importante do
sistema.** Seis contas pt-BR publicando o mesmo MP4 no mesmo minuto é o vinculador mais forte
que existe — muito acima de qualquer fingerprint (§3.3). Espalhe as contas de um cluster ao
longo de horas, não de minutos, e embaralhe a ordem entre elas a cada post.

**Espalhe no AGENDAMENTO, não em execução.** O calendário passa a mostrar "18:04 IG @conta1,
18:31 LinkedIn @conta2, 19:12 IG @conta3" e isso é honesto. Espalhar só em execução mantém o
calendário limpo e faz ele **mentir** sobre quando as coisas acontecem — exatamente o modo de
falha "mudei o ajuste e nada aconteceu" que este projeto documenta ter pago caro mais de uma
vez. Custo aceito: reespalhar quando você editar a hora-base.

### 8.5 Conteúdo duplicado dentro do cluster

O mesmo conteúdo em N contas equivalentes é **intencional** no seu modelo. Duas coisas
precisam ficar claras:

1. **É problema de alcance antes de ser problema de detecção.** As plataformas suprimem
   duplicata por recomendação — TikTok e Instagram de forma agressiva. O custo aparece na
   métrica muito antes de aparecer em qualquer bloqueio.
2. **Os remédios honestos são de conteúdo, não de disfarce:** espalhar no tempo (§8.4), e dar
   variação genuína e barata por conta — primeiro comentário próprio, hashtags próprias, corte
   nativo da superfície daquela conta. Isso é o que um social media faz de qualquer forma, e
   incidentalmente já produz arquivos distintos.

**Não** perturbe o arquivo para mudar o hash. É maquiagem para um problema de conteúdo, não
resolve a supressão (que também olha áudio, texto e trajetória de engajamento) e contradiz a
tese do projeto. Se duas contas precisam do mesmo post e você não quer que compitam entre si,
a resposta é o calendário, não o encoder.

### 8.6 Tetos: quatro contadores que medem coisas diferentes

Mesmo raciocínio do `queue_max_per_day` contra o `connects_budget_per_day` no `_teto_atingido`
— e como lá, **devolva o MOTIVO em texto, não um booleano**, porque ele vai para o painel.

```python
def _tetos(session, *, network: str, profile: str, account_id: int) -> str | None:
    """Devolve o motivo, ou None. Quatro contadores:

      * (rede, conta, dia)  — PLAUSIBILIDADE da conta. Uma conta que posta 12 vezes
        por dia no LinkedIn é uma conta que ninguém segue.
      * (rede, perfil, dia) — o freio do NAVEGADOR. Num hub, é o que impede dez
        Páginas do mesmo login saindo em rajada.
      * (rede, dia, GLOBAL) — o freio do IP, e é ele que a análise de vinculação diz
        ser o que de fato liga as contas. NÃO EXISTE no app de freelas, cujos tetos
        param na plataforma. Aqui é o GOVERNADOR do sistema.
      * (conta, hora)       — o freio de RAJADA. Um teto diário não impede seis posts
        às 18:00.
    """
```

Sementes a calibrar (zero = sem limite, como sempre significou nesse código): IG 3/conta/dia,
LinkedIn 2, X 8, TikTok 3, FB 5, YouTube 2; **global por rede/dia 10–15**; 1/conta/hora;
`min_gap_between_publications` global de 90s.

**A aritmética que fecha a decisão de não usar proxy (§3.4):** 20 contas × 1–2 publicações/dia
= 20–40 publicações. Com gap global de 90s, isso ocupa 30–60 minutos de relógio num dia — folga
enorme. O número apertado é o **por rede**: ~8 contas de TikTok × 2 = 16 posts/dia do mesmo IP.
É a primeira linha a medir e a mais fácil de errar para cima.

**Ao bater no teto: REAGENDA, não descarta.** Aqui divirja do drainer, que para a fila da
plataforma pelo resto do dia. Lá, o item continua válido amanhã. Aqui, o conteúdo é datado e
descartar em silêncio perde trabalho. Empurre para o próximo slot permitido **e diga**.

**Planejador de capacidade.** Com 20 contas e tetos por IP, o calendário pode pedir mais do que
o dia permite. A tela precisa dizer isso **no momento do agendamento**: "seu calendário pede 34
publicações amanhã; os tetos permitem 22 — 12 caem para quinta". Descobrir isso só na execução
é a mesma classe de erro de um calendário que mente.

### 8.7 Fuso e horários

- `scheduled_for` (UTC) é o único campo comparado. `scheduled_local` + `scheduled_tz` guardam a
  **intenção**: "18:00 de terça" não é o mesmo instante depois de uma mudança de horário de verão.
- O fuso vem de `Account.timezone`, caindo em `Profile.timezone`. **Nunca da máquina** — o
  cluster `en` provavelmente agenda no fuso do **mercado**, não no seu.
- Slots recorrentes guardam **hora local de parede** e são reresolvidos a cada ocorrência.
- Transições de horário de verão: hora **inexistente** → empurra para o primeiro instante
  válido; hora **ambígua** → `fold=0`. Documente e não deixe levantar exceção: um `ZoneInfo` que
  estoura no agendamento derruba a task inteira.
- **Horário de silêncio por perfil** (ex.: nada entre 01:00 e 06:00 local): **avise no
  agendamento, não bloqueie em execução.** Um freio em runtime que contraria um horário
  explícito é a "janela de horário" que o FREELA2 removeu, e pelo mesmo motivo: contraria a
  única promessa que o agendamento faz.

### 8.8 Vencidos depois de o app ficar fechado

Três faixas, porque "publicar atrasado / pular / perguntar" não tem uma resposta só:

```python
#: Até aqui, publica assim mesmo. Um post de conteúdo não é um lembrete:
#: 20 minutos tarde é indistinguível de "postei quando deu".
OVERDUE_PUBLICAR = timedelta(minutes=45)     # setting
#: Daqui em diante não publica sozinho: PERGUNTA. Publicar às 23h algo que era
#: para as 18h é pior do que não publicar.
OVERDUE_PERGUNTAR = timedelta(hours=6)       # setting
#: Além disso, PULA e grava o motivo. Um post de terça saindo na quinta
#: descontextualiza a campanha, e ninguém autorizou isso.
```

- `atraso ≤ 45min` → publica agora, **com o jitter suprimido** (já está atrasado; adiar mais é absurdo).
- `45min < atraso ≤ 6h` → `NEEDS_DECISION`, evento no bus, UI oferece Publicar agora /
  Reagendar / Pular. **Não segura a fila** — as outras seguem.
- `atraso > 6h` → `SKIPPED`, com erro legível.

**A recuperação nunca publica direto.** Ela produz *decisões*; o laço normal as executa. Se o
app ficou fechado uma semana e há 40 vencidas, mesmo as três publicáveis respeitam o gap mínimo
e os tetos.

---

## 9. Extensões em `humanize.py`

### 9.1 O bug do `_confirmar` — e ele é pior do que parece

```python
# humanize.py:150-153, hoje
try:
    atual = await locator.input_value(timeout=2000)
except Exception:
    return  # não é input/textarea (contenteditable, etc.): nada a conferir
```

O comentário diz "nada a conferir"; a verdade é "não sei conferir". E a verificação some
exatamente onde a falha é mais provável: os editores de legenda do **Instagram** (Draft-like),
do **X** (Lexical) e do **LinkedIn** são rich-text — interceptam entrada, normalizam espaço,
autolinkam, e transformam `@`/`#` em widgets. `insert_text` num editor desses é o caminho mais
frágil do sistema, e hoje é o único **sem rede**.

Correção em quatro partes:

```python
async def _valor_atual(locator: Locator) -> str | None:
    """O texto que o campo REALMENTE tem. `None` = NÃO CONSEGUI LER.

    `None` e `""` são coisas diferentes, e o código atual as confunde. String vazia é
    "o campo está vazio, o preenchimento falhou"; `None` é "não sei ler este campo".
    """
    try:
        tag, editavel = await locator.evaluate(
            "el => [el.tagName.toLowerCase(), el.isContentEditable]"
        )
    except Exception:
        return None
    if tag in ("input", "textarea"):
        try:
            return await locator.input_value(timeout=2000)
        except Exception:
            return None
    if editavel:
        try:
            # innerText, NÃO textContent: o innerText respeita as quebras que o editor
            # renderiza como <div>/<br> e é o que a pessoa veria. O textContent cola os
            # parágrafos e faria toda legenda de duas linhas parecer divergente.
            return await locator.evaluate("el => el.innerText")
        except Exception:
            return None
    return None


def _dobrar(texto: str) -> str:
    """Dobra o que um editor rich-text introduz e que NÃO é divergência de conteúdo:
    NBSP por espaço, CRLF por LF, largura-zero fora, e a quebra final que quase todo
    editor acrescenta sozinho. Sem isto, a verificação nova daria falso positivo em
    toda legenda."""
    return (texto.replace("\u00a0", " ")   # NBSP -> espaco normal
                 .replace("\u200b", "")    # largura-zero
                 .replace("\ufeff", "")    # BOM
                 .replace("\r\n", "\n")
                 .rstrip("\n"))


async def _limpar(locator: Locator) -> None:
    """Esvazia o campo. `fill('')` num contenteditable de editor rich-text mexe no DOM
    sem avisar o MODELO do editor: o campo parece vazio e o editor ainda acha que tem
    texto — e é o modelo dele que vai para o servidor. Ctrl+A + Delete é o gesto de
    gente, e o editor observa os dois."""
    await locator.click()
    await locator.press("Control+a")
    await locator.press("Delete")


class CampoDivergente(Exception):
    """O campo não ficou com o texto pedido e a correção não resolveu.

    LEVANTA em vez de seguir, e essa é uma mudança DELIBERADA de política em relação ao
    app de freelas, onde `_confirmar` conserta em silêncio e nunca levanta. Lá, uma
    proposta truncada chega mal escrita a um cliente. Aqui, uma legenda truncada é
    publicada na conta e é pública. É a mesma lição do timeout constante que TRUNCAVA a
    resposta e seguia em frente — agora com plateia.
    """
```

**Por que a lacuna sobreviveu até hoje:** os golden files existentes (`upwork_apply.html` etc.)
não têm nenhum campo contenteditable, e `test_humanize.py` usa `<input>` e `<textarea>`.
Capture uma fixture com um contenteditable real do composer do X ou do Instagram **no primeiro
dia** — sem ela, esta correção volta a apodrecer.

### 9.2 Primitivas novas

**`tempo_de_dialogo()`** — a pausa que uma pessoa leva escolhendo o arquivo. Um
`set_input_files` acontece em zero milissegundo depois do clique, e ninguém escolhe arquivo
instantaneamente. Mesma família do `dwell`: `pause(1.8, 6.5)`.

**`mencionar(campo, handle, sugestao_chain)` — e esta é a que quase todo mundo erra.** Colar
`@joao` deixa **texto puro**: a marcação é criada pelo componente quando a pessoa **escolhe na
lista de sugestões**. É a diferença entre a conta mencionada ser notificada e não ser, e ela é
invisível no texto — a assinatura exata do modo de falha que este projeto inteiro combate.
Consequência de modelagem: **uma legenda com menções não pode ser colada inteira**; precisa ser
fatiada em (texto, menção, texto, ...) e reproduzida por partes. A `Variant` precisa carregar as
posições das menções.

**`proporcao_do_preview(locator) -> float | None`** — mede a razão da **caixa** do preview.
Mesma disciplina do `_turnstile_token`, que lê o token e não o checkbox: o marcador `selected`
no menu de corte é a *opinião* do site; a caixa do preview é o *fato*. Um 9:16 entregue com
corte 1:1 corta a cabeça de todo mundo, e o erro é invisível no app e visível na conta.
**Mas o caminho primário é não usar o cortador:** se a rendition já sai no aspecto exato da spec
(§6.4), "Original" é a resposta certa e não há interação de corte. Empurre o problema do
navegador para o ffmpeg, onde é determinístico e testável sem rede.

**`anexar_varios(...) -> int`** — devolve quantos itens **o site** renderizou, não quantos
mandamos. Um carrossel que engole o item 4 em silêncio é exatamente a categoria de falha que o
app existe para não cometer. `chooser.is_multiple()` decide entre um `set_files([...])` só e o
laço com "adicionar mais".

**`escolher_opcao(page, abrir_chain, item_template, valor, marcador_template)`** — generaliza o
que a Workana já faz com portfólios (`portfolio_template` + `portfolio_selected_marker`) e o que
a Upwork faz com os dropdowns Vue. Usado para audiência/visibilidade, e a regra é:
`Publication.visibility` é obrigatório e o adapter **relê o valor selecionado antes de submeter**.

**`esperar_habilitado(locator)`** — o botão de publicar saindo de `disabled`/`aria-disabled` é o
sinal universal de "o site acha que está pronto". É o `pronto_chain` mais robusto de §6.2. E
existe pelo mesmo motivo do `_clicar_quando_habilitar` da Upwork:

> *"`human_click` clica por COORDENADA (`page.mouse.click`)... num botão desabilitado o clique
> acerta o pixel, o navegador ignora, e **nenhuma exceção é levantada**. O código acha que
> clicou."*

**`rolar_dentro(locator, delta)`** — `human_scroll` usa `page.mouse.wheel`, que rola a página
**atrás** do modal. Os composers do Instagram são três modais aninhados. Precisa de `hover()` no
alvo antes da roda.

**`soltar_arquivo`** (§6.1, caminho C), marcado como último recurso.

**Promova `_primeiro_visivel` de método privado da Upwork para helper compartilhado.** O
comentário dele documenta o modo de falha exato que os composers de rede social produzem em
série: com modais empilhados e variantes desktop/mobile no mesmo DOM, o clique por coordenada
acerta o elemento escondido e o navegador ignora sem levantar nada. Use
`locator("visible=true")`.

**Não mexa em `TYPING_MAX_CHARS = 60`.** Toda legenda vai ser colada, e está certo: quem tem
texto pronto, cola. O `_typing_timeout` proporcional também fica como está.

---

## 10. IA: um trabalho maior do que no FREELA2

No app de freelas a IA é um redator opcional. Aqui ela é o **motor do fan-out de variantes** —
e é onde a maior parte do valor do produto está, porque escrever 6 legendas × 2 clusters à mão
é o trabalho que o sistema existe para eliminar.

Reaproveite `services/ai.py` **sem mudança estrutural**:

- **Anthropic SDK, tool use forçado para saída estruturada.** Uma chamada por `Variant` devolve
  todas as legendas por rede, cada uma já dentro do limite de caracteres da sua superfície:
  ```python
  tools=[_LEGENDAS_TOOL], tool_choice={"type": "tool", "name": "record_captions"}
  ```
  Valide com Pydantic e **validadores tolerantes** (`@field_validator(mode="before")`): o modelo
  devolve números como int JSON, o Pydantic v2 não converte int→str sozinho, e isso quebrava
  intermitentemente **depois da chamada já ter sido paga**.
- **`cache_control` no prefixo estável** — e aqui o prefixo é a **voz do cluster** (`ai_profile`
  escopado por cluster, no lugar de por plataforma), porque é o texto grande que se repete em
  toda chamada daquele cluster.
- **Prompts como settings editáveis na UI, não constantes de código.** Foi assim que o
  `ai_profile` e o `ai_draft_guidance` funcionam hoje, e é o que permite ajustar o tom sem
  recompilar.
- **Medidor de custo por chamada** (`AiUsage`: purpose, model, tokens, `cost_usd`), com
  `_DEFAULT_PRICING` = o modelo **mais caro**, *"para o medidor nunca SUBestimar"*, e teto
  mensal com `unavailable_reason()` devolvendo a frase exata para a UI **explicar** em vez de só
  falhar.
- **Degradação graciosa:** sem chave ou desligada, tudo cai num template estático e nenhuma tela
  quebra.
- **Streaming para a UI** via `StreamingResponse`, abrindo a própria `Session` (o
  `Depends(get_session)` da rota já fechou quando o gerador é consumido).

Três acréscimos que o domínio novo exige:

1. **Transcriação, não tradução.** A variante `en` do post pt-BR é **reescrita para o mercado**,
   não traduzida. O prompt precisa dizer isso explicitamente, com a mesma disciplina de regra de
   precedência que o `_draft_prompt` usa hoje (*"a POSIÇÃO DA PROPOSTA vence as ORIENTAÇÕES DE
   ESCRITA em caso de conflito"*).
2. **O limite de caracteres entra no prompt E é conferido no código.** Pedir "máximo 280" ao
   modelo não garante 280. O pré-voo (§6.4) trata `caption_max_chars` como as outras specs, e
   estourar é `block`, não `warn` — no X isso é a diferença entre publicar e não publicar.
3. **`estilo.filtrar_stream()` fica mais importante, não menos.** Travessão é o delator nº 1 de
   texto gerado, e agora com plateia. A justificativa original vale palavra por palavra:
   *"instrução de estilo vaza... uma substituição determinística acontece sempre, e é
   conferível"* — e filtrar na saída, não no envio, garante que **o que você lê é exatamente o
   que será publicado**.

---

## 11. Layout do repo novo e roteiro de arranque

```
backend/src/social/
  browser/
    pool.py         # ProfilePool, session(profile=, network=), LRU, reaper
    windows.py      # Win32 ShowWindow + pids por perfil (token exato, não substring)
    breaker.py      # disjuntor por (rede, perfil) + escalada para (rede, "*")
  networks/
    base.py         # NetworkAdapter (Protocol), PublishDraft, PublishResult
    browser_base.py # first_match, _goto, _check_challenge   <- copiar quase igual
    selectors.py    # idêntico ao de hoje
    selectors/*.yaml
    specs/*.yaml    # MediaSpec por (rede, superfície) — NOVO, versionado (:v1)
    instagram.py facebook.py linkedin.py x.py tiktok.py youtube.py
  media/
    probe.py preflight.py render.py     # ffprobe / Pillow / ffmpeg
  services/
    humanize.py     # + confirmar_texto, mencionar, corte, carrossel, audiência
    upload.py       # set_input_files / expect_file_chooser / aguardar_processamento
    scheduler.py    # PublicationScheduler
    caption.py      # fan-out de legenda por limite de caracteres
    verify.py       # reconciliador de permalink
    ai.py estilo.py
  db/models.py db/session.py
  api/routes.py api/events.py
  tests/fixtures/*.html
  tools/fingerprint_check.py reset_session.py capture_raw.py capture_fixture.py
```

**O que copiar quase sem tocar:** `selectors.py` inteiro; `browser_base._check_challenge`
inteiro (*"a razão de extrair não é elegância, é risco — é a peça cujo falso-negativo custa a
conta"*); a estrutura de migrações leves versionadas por marcador; os três níveis de settings; o
padrão de golden file com `page.set_content()` rodando os métodos de produção; os três desfechos
do `_send_one`; `humanize.py` (com as correções da §9).

**O que NÃO copiar:** o default `platform="*"`; o `_confirmar` que retorna em silêncio; o
casamento de perfil por substring; a dependência morta `apscheduler`.

### Roteiro sugerido

1. **`capture_raw.py` antes de qualquer seletor.** Ele é burro de propósito: sem parser, sem
   YAML, sem adapter. *"Para uma plataforma nova é um ovo-e-galinha: seria preciso ter os
   seletores para capturar o HTML de onde os seletores serão lidos."* E a lição que justifica a
   ordem: *"a primeira versão deste arquivo, escrita de memória, acertou 2 de 11 seletores."*
   Modo interativo (login uma vez, N capturas) e captura da **aba mais recente**, porque
   composers abrem em aba nova.
2. **Regra de seletor, escrita no topo de cada YAML.** Prefira sempre `[data-test="..."]` ou
   equivalente: são os ganchos da suíte de testes **deles** e sobrevivem a redesenho; uma classe
   gerada por build é dívida com vencimento em semanas.
3. **Uma rede de ponta a ponta antes de generalizar — e que seja um HUB** (LinkedIn ou Meta).
   É onde `Profile` / `Account` / `Variant` são exercitados de verdade; começar por um single
   (X) esconde o problema central do modelo.
4. **Golden file com contenteditable real desde o primeiro dia** (§9.1).
5. **Baseline de fingerprint no primeiro dia**, e `fingerprint_check.py --diff` como parte da
   rotina — não como arqueologia depois de um bloqueio.
6. **Só então a segunda rede**, e o `NetworkAdapter` refatorado com o que as duas *de fato*
   compartilham. Extrair contrato a partir de uma implementação só é como escrever seletores de
   memória.

### Onde o desenho pode dar errado, resumido

| Risco | Sinal precoce | Mitigação |
|---|---|---|
| Teto por IP calibrado alto demais | desafios em perfis **diferentes** da mesma rede | escalada do disjuntor (§4.5) → baixar o teto global |
| Seletor quebrado que passa por sessão caída | publicação falha "sem motivo" | marcador **positivo** de login (§5) |
| Diálogo nativo travando o lock do hub | operação pendurada, dez contas paradas | interceptação armada antes do clique (§6.1) |
| Legenda truncada num contenteditable | ninguém percebe até um seguidor comentar | `CampoDivergente` levanta (§9.1) |
| Calendário que mente | "agendei 18:00 e saiu 19:40" | espalhar no agendamento, não em execução (§8.4) |
| Supressão por duplicata | alcance despenca sem bloqueio nenhum | espalhar no tempo + variação genuína (§8.5) |
