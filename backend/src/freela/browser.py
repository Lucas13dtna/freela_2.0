"""Gerenciamento do navegador.

Três decisões carregam este arquivo, e as três vieram de medição, não de palpite
(ver `tools/fingerprint_check.py`):

**1. O navegador não mente mais.** A versão anterior usava o Chromium embutido do
Playwright em modo headless e sobrescrevia o user-agent para dizer "Chrome/131".
O baseline medido mostrou o resultado: o header `Sec-CH-UA`, enviado em TODA
requisição, dizia ``"HeadlessChrome";v="149"``. A opção `user_agent=` reescreve a
string do UA e não toca nos client hints — então o disfarce anunciava, a cada
requisição, exatamente aquilo que tentava esconder. Agora usamos o **Chrome real
instalado na máquina**, visível, sem sobrescrever coisa nenhuma. Um navegador que
não mente não pode ser pego mentindo.

**2. Uma OPERAÇÃO por vez — não uma aba por vez.** Antes, o semáforo de 3
páginas era global e cego: qualquer coisa podia rodar junto de qualquer coisa, e
duas chamadas ainda furavam o semáforo abrindo páginas direto no contexto. O
problema nunca foi haver várias abas — abrir três abas para ler três páginas de
uma listagem é o que qualquer pessoa faz com Ctrl+clique. O problema era não
haver dono: um envio de proposta podia acontecer no meio de uma varredura, na
mesma sessão. Agora todo acesso passa por `session_pages()`, que segura um lock
por OPERAÇÃO e empresta quantas abas aquela operação precisar.

**3. Desafio para tudo.** O `_blocked_until` é um disjuntor: ao primeiro captcha,
toda operação seguinte é recusada até o Lucas liberar. Insistir contra um
bloqueio ativo é o que transforma um captcha em conta suspensa.
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timedelta

from patchright.async_api import (
    BrowserContext,
    Page,
    Playwright,
    async_playwright,
)

from freela import config

log = logging.getLogger("freela.browser")

__all__ = [
    "BrowserBlocked",
    "BrowserManager",
    "ManualHold",
    "async_playwright",
    "browser",
    "launch_kwargs",
]

#: Quanto tempo a automação fica travada depois de um desafio, se o Lucas não
#: liberar à mão. Não é para "esperar passar" — é um piso de segurança para o
#: caso de o app ficar aberto sozinho.
BLOCK_COOLDOWN = timedelta(hours=2)

#: Como esconder a janela — a história de três tentativas.
#:
#: 1. `--window-position=-32000,-32000`. Não funciona: o Windows PRENDE a janela
#:    na área de trabalho virtual, então ela reaparecia numa borda, mostrando só
#:    uma tirinha.
#: 2. Minimizar (`SW_SHOWMINNOACTIVE`). A janela continua existindo, com
#:    métricas reais, mas fica na barra de tarefas e — medido em 26/10/2026 —
#:    CONTINUA COM O FOCO quando o tinha: o que o Lucas digitasse ia para o
#:    Chrome minimizado.
#: 3. (a atual) Janela RESTAURADA, mas transparente (alpha 0), atravessável
#:    pelo mouse (`WS_EX_TRANSPARENT`) e fora da barra de tarefas e do Alt+Tab
#:    (`WS_EX_TOOLWINDOW`). Para o Chrome é uma janela normal, coberta, que não
#:    é estrangulada (`--disable-backgrounding-occluded-windows`, que o
#:    Patchright já passa). Medido: 19 ms por clique, rAF a 59/s. Veio do
#:    Social Poster, onde a janela minimizada deixava cada clique em 1,3 s.
_SW_HIDE = 0
_SW_SHOWNOACTIVATE = 4
_SW_MINIMIZE = 6
_SW_SHOWNA = 8
_SW_RESTORE = 9

_GWL_EXSTYLE = -20
_WS_EX_TRANSPARENT = 0x20
_WS_EX_TOOLWINDOW = 0x80
_WS_EX_APPWINDOW = 0x40000
_WS_EX_LAYERED = 0x80000
_LWA_ALPHA = 0x2
_ESTILO_OCULTO = _WS_EX_LAYERED | _WS_EX_TRANSPARENT | _WS_EX_TOOLWINDOW


def launch_kwargs(headless: bool = False, offscreen: bool = False) -> dict:
    """Os argumentos de abertura do navegador, em um lugar só.

    Fica em nível de módulo para que `tools/fingerprint_check.py` meça
    EXATAMENTE o que a produção usa. Um diagnóstico que monta a própria
    configuração mede a si mesmo, não o app.

    Sobre o que NÃO está aqui, que é o mais importante:

    - **`user_agent=`** — removido. Era a origem da contradição `Chrome/131` no
      UA contra `HeadlessChrome/149` no `Sec-CH-UA`. O Chrome real se apresenta
      sozinho, coerente em todas as camadas.
    - **`viewport=`** — removido em favor de `no_viewport`. Um viewport sintético
      descola `innerWidth` das dimensões reais da janela e do `devicePixelRatio`
      da máquina (o Lucas roda a 125%).
    - **`--disable-blink-features=AutomationControlled`** — removido. O Patchright
      já trata isso na origem; passar a flag junto é redundante e, pior, a flag
      em si é observável.
    - **`locale=` e `timezone_id=`** — removidos em 12/08/2026, e pelo mesmo
      motivo de todo o resto: eram a última mentira que sobrou. Medido, com
      perfil novo dos dois lados: com `locale="pt-BR"`, `navigator.languages`
      vira `["pt-BR"]` — UMA entrada — e o `Accept-Language` sai como `pt-BR`
      cru, sem q-values. O Chrome desta máquina, sem override, diz
      `["pt-BR","pt","en-US","en"]`. Nenhum Chrome de verdade tem uma língua só,
      e o `Accept-Language` viaja em TODA requisição — é a mesma forma exata do
      bug do `Sec-CH-UA: "HeadlessChrome"`, uma linha abaixo. O `timezone_id`
      era pior porque não comprava nada: a máquina já resolve
      `America/Sao_Paulo` sozinha, então era um override cujo único efeito
      possível era ser pego. O site continua vindo em português: sem override o
      `Accept-Language` ainda começa em `pt-BR`.
    - **playwright-stealth** — removido. Os patches dele são hoje assinaturas
      conhecidas, e existiam para maquiar um headless. Com Chrome real não há o
      que maquiar: o baseline mostrava "WebGL por hardware: Intel Iris" só porque
      o stealth MENTIA na string do vendor, enquanto o render de fato era
      SwiftShader por software.

    **Por que não voltamos ao headless** (medido em 31/07, não deduzido). Com
    Chrome real e `--headless=new` boa parte do problema some: o `Sec-CH-UA`
    fica limpo e o WebGL continua sendo a GPU de verdade. Mas restam sinais:

    - o `User-Agent`, no header HTTP E em `navigator.userAgent`, vira
      `HeadlessChrome/150`;
    - `--hide-scrollbars` zera a largura da barra de rolagem;
    - **`screen` vira 800x600** e `availHeight` fica IGUAL a `screen.height` —
      isto é, uma área de trabalho do Windows sem barra de tarefas, que não
      existe. E `devicePixelRatio` cai para 1 (a máquina roda a 125%).

    Os dois primeiros se fecham; o terceiro só parcialmente, e cada correção é
    mais um override — o mesmo empilhamento de mentiras que produziu o
    `Chrome/131` contra o `HeadlessChrome/149`. Um navegador que não mente não
    pode ser pego mentindo; um que mente em cinco lugares precisa acertar nos
    cinco, para sempre.
    """
    return {
        "user_data_dir": str(config.BROWSER_PROFILE_DIR),
        # O Chrome REAL da máquina, não o Chromium embutido. É o que faz o
        # `Sec-CH-UA` dizer "Google Chrome" em vez de "HeadlessChrome".
        "channel": "chrome",
        # Existe para o diagnóstico poder MEDIR o headless e comparar. A
        # produção nunca liga isto — ver o bloco acima.
        "headless": headless,
        "no_viewport": True,
        # Sem `locale`/`timezone_id`: o Chrome da máquina já é pt-BR e
        # America/Sao_Paulo, e o override quebrava `navigator.languages`.
        # Ver o bloco acima.
        "args": [
            "--no-first-run",
            "--no-default-browser-check",
            # Sem estas duas, a janela MINIMIZADA para de gerar quadros depois
            # de ~10s (medido em 02/10/2026, Chrome 154): a página segue
            # "visible", mas cada evento de mouse espera ~1s por um quadro e um
            # `human_click` passava de 0,5s para ~13s. O envio arrastava por
            # minutos e o Turnstile estourava os 20s e chamava o Lucas. Com
            # elas, o clique volta a ~0,45s minimizado, e o
            # `requestAnimationFrame` visível segue em ~60/s (sem rAF
            # destravado, que seria observável).
            "--disable-gpu-vsync",
            "--disable-frame-rate-limit",
        ],
    }


def _pids_do_perfil() -> set[int]:
    """Os processos Chrome que estão usando o NOSSO perfil.

    Casar pelo diretório de perfil é o que separa o nosso navegador do Chrome
    pessoal do Lucas — agora que os dois são o mesmo binário, é a ÚNICA coisa
    que separa. Nunca afrouxar.
    """
    try:
        import psutil
    except ImportError:  # pragma: no cover - dependência declarada
        return set()

    alvo = str(config.BROWSER_PROFILE_DIR).lower()
    nossos: set[int] = set()
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            if "chrome" not in (proc.info["name"] or "").lower():
                continue
            if alvo in " ".join(proc.info["cmdline"] or []).lower():
                nossos.add(proc.info["pid"])
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    return nossos


def _janelas_do_perfil() -> list[int]:
    """Os `HWND` das janelas do nosso Chrome (lista vazia fora do Windows).

    Substitui o `--window-position=-32000,-32000`, que não funcionava: o Windows
    PRENDE a janela na área de trabalho virtual, então em vez de sumir ela
    encostava numa borda mostrando só uma tirinha — e continuava na barra de
    tarefas do mesmo jeito.

    Minimizar não mexe em nada que o site consiga observar — isto foi MEDIDO em
    04/08/2026, com a janela comprovadamente minimizada (`IsIconic`): `screen`
    segue 1536x864, `devicePixelRatio` 1.25, a barra de rolagem 15px, e —
    o que surpreende — `document.visibilityState` continua `"visible"` e
    `document.hasFocus()` continua `true`. A página não percebe a minimização,
    porque o Patchright já passa `--disable-backgrounding-occluded-windows` e
    `--disable-renderer-backgrounding`. É o preço zero que o headless não paga.

    A automação também não sofre: rolagem, clique (`isTrusted: true`), digitação
    e `bounding_box` funcionam minimizados, e `setInterval` mantém a cadência
    (20 disparos em 1s).

    **Revisto em 02/10/2026 (Chrome 154): a premissa acima deixou de valer.**
    Depois de ~10s minimizada, a janela cai para ~1 quadro por segundo, e o
    Playwright espera um quadro a cada evento de mouse: clique ~2s, cada passo
    do `mouse.move` ~1s, `human_click` ~13s. O remédio está em
    `launch_kwargs` (`--disable-gpu-vsync`, `--disable-frame-rate-limit`).

    **Revisto em 26/10/2026:** esconder deixou de ser minimizar — ver o bloco
    das constantes. As duas flags ficam: protegem o caso de o Lucas minimizar
    a janela à mão (medido: sem elas, 1130 ms por clique minimizada).
    """
    if sys.platform != "win32":
        return []
    nossos = _pids_do_perfil()
    if not nossos:
        return []

    import ctypes
    from ctypes import wintypes

    user32 = ctypes.windll.user32
    achadas: list[int] = []

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def _visitar(hwnd, _lparam):
        # Só janelas de topo com título: o Chrome cria várias janelas-fantasma
        # (mensagens, GPU) que não têm nada a ver com o que aparece na tela. A
        # janela escondida CONTINUA visível para o Windows (alpha 0 não é
        # invisível), e por isso o restaurar ainda a encontra.
        if not user32.IsWindowVisible(hwnd) or not user32.GetWindowTextLengthW(hwnd):
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        if pid.value in nossos:
            achadas.append(hwnd)
        return True

    user32.EnumWindows(_visitar, 0)
    return achadas


def _trocar_estilo(user32, hwnd: int, estilo: int) -> None:
    """Troca o estilo estendido com a janela oculta por um instante.

    A barra de tarefas só relê `WS_EX_TOOLWINDOW` numa transição de
    visibilidade: sem o `SW_HIDE`/`SW_SHOWNA`, o botão da janela ficava lá,
    apontando para uma janela que ninguém vê.
    """
    user32.ShowWindow(hwnd, _SW_HIDE)
    user32.SetWindowLongW(hwnd, _GWL_EXSTYLE, estilo)
    if estilo & _WS_EX_LAYERED:
        user32.SetLayeredWindowAttributes(hwnd, 0, 0, _LWA_ALPHA)
    user32.ShowWindow(hwnd, _SW_SHOWNA)


#: Quanto da janela precisa estar visível para a posição salva ser aceitável.
_MINIMO_VISIVEL_PX = 200


def _reparar_posicao_salva() -> bool:
    """Descarta a posição de janela salva no perfil quando ela é inalcançável.

    O Chrome PERSISTE onde a janela estava (`browser.window_placement` no
    `Preferences`) e restaura ali na próxima abertura. Isso transformou o
    `--window-position=-32000,-32000` — que já era ruim — num problema
    permanente: o Windows grampeou a janela em `left=-1318, right=32`, o Chrome
    gravou essa posição, e ela passou a ser restaurada a cada início MESMO
    depois de a flag sair do código. Tirar a causa não desfaz o efeito.

    Roda antes do launch, com o navegador fechado (rodando, o Chrome
    sobrescreveria). Apagar a chave faz o Chrome escolher uma posição padrão.
    """
    prefs = config.BROWSER_PROFILE_DIR / "Default" / "Preferences"
    if not prefs.exists():
        return False
    try:
        dados = json.loads(prefs.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        log.debug("não consegui ler as preferências do perfil: %s", exc)
        return False

    lugar = dados.get("browser", {}).get("window_placement")
    if not isinstance(lugar, dict):
        return False

    # Quanto da janela cai dentro da área de trabalho.
    largura = min(lugar.get("right", 0), lugar.get("work_area_right", 0)) - max(
        lugar.get("left", 0), lugar.get("work_area_left", 0)
    )
    altura = min(lugar.get("bottom", 0), lugar.get("work_area_bottom", 0)) - max(
        lugar.get("top", 0), lugar.get("work_area_top", 0)
    )
    if largura >= _MINIMO_VISIVEL_PX and altura >= _MINIMO_VISIVEL_PX:
        return False

    del dados["browser"]["window_placement"]
    try:
        prefs.write_text(json.dumps(dados), encoding="utf-8")
    except OSError as exc:
        log.warning("não consegui corrigir a posição da janela: %s", exc)
        return False
    log.info(
        "posição de janela inalcançável descartada (só %dx%d px ficavam visíveis)",
        max(0, largura),
        max(0, altura),
    )
    return True


def _esconder_janelas_do_perfil() -> int:
    """Esconde sem minimizar e sem ficar com o foco. Idempotente.

    Devolve quantas janelas achou.
    """
    if sys.platform != "win32":
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    janelas = _janelas_do_perfil()
    for hwnd in janelas:
        estilo = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if estilo & _ESTILO_OCULTO != _ESTILO_OCULTO:
            _trocar_estilo(user32, hwnd, (estilo | _ESTILO_OCULTO) & ~_WS_EX_APPWINDOW)
        if user32.GetForegroundWindow() == hwnd:
            # O Chrome pega o foco ao abrir. Invisível e com o foco, ele recebia
            # o que o Lucas digitasse. Medido: só `SW_MINIMIZE` entrega o foco
            # à janela anterior (`SW_SHOWMINNOACTIVE` e `SW_HIDE` o deixam no
            # Chrome), e a troca não é síncrona — restaurar na hora devolvia o
            # foco ao Chrome em duas de três rodadas.
            user32.ShowWindow(hwnd, _SW_MINIMIZE)
            prazo = time.monotonic() + 0.5
            while user32.GetForegroundWindow() == hwnd and time.monotonic() < prazo:
                time.sleep(0.02)
            time.sleep(0.1)
        if user32.IsIconic(hwnd):
            # Minimizada (por aqui, pela versão antiga, ou à mão): restaurar
            # SEM ativar.
            user32.ShowWindow(hwnd, _SW_SHOWNOACTIVATE)
    return len(janelas)


def _restaurar_janelas_do_perfil() -> int:
    if sys.platform != "win32":
        return 0
    import ctypes

    user32 = ctypes.windll.user32
    janelas = _janelas_do_perfil()
    for hwnd in janelas:
        estilo = user32.GetWindowLongW(hwnd, _GWL_EXSTYLE)
        if estilo & _ESTILO_OCULTO:
            # Tirar `WS_EX_LAYERED` desfaz o alpha junto.
            _trocar_estilo(user32, hwnd, estilo & ~_ESTILO_OCULTO)
        user32.ShowWindow(hwnd, _SW_RESTORE)
    return len(janelas)


class BrowserBlocked(Exception):
    """Disjuntor aberto: um desafio foi detectado e a automação está parada."""

    def __init__(
        self, reason: str, until: datetime | None, platform: str = "*"
    ) -> None:
        self.reason = reason
        self.until = until
        #: Qual plataforma está barrada. "*" = o navegador inteiro.
        self.platform = platform
        alvo = "o navegador" if platform == "*" else f"a {platform.capitalize()}"
        super().__init__(
            f"Automação parada: {reason}. "
            f"Abra {alvo}, resolva o desafio e libere no app."
        )


class BusyElsewhere(Exception):
    """Outra operação está com a sessão. Não é erro — é "agora não".

    Existe para o poller. Esperar quatro minutos atrás de um envio de proposta
    entrega dados velhos de qualquer jeito, e ainda ocupa a sessão na janela em
    que o Lucas está mexendo no app. Pular e tentar no próximo ciclo é
    estritamente melhor: nada se perde, porque o ciclo seguinte vem em minutos
    e a listagem só ficou mais fresca.
    """

    def __init__(self) -> None:
        super().__init__("o navegador está ocupado com outra operação")


class ManualHold(Exception):
    """O Lucas está usando o navegador à mão (login). A automação espera."""

    def __init__(self) -> None:
        super().__init__(
            "O navegador está em uso manual (login aberto). "
            "Termine e clique em 'Já fiz login' para liberar a automação."
        )


def _kill_leftover_browsers() -> int:
    """Mata navegadores que sobraram segurando o lock do NOSSO perfil.

    Por que isto existe: se o backend morre sem fechar o navegador (crash, ou o
    app sendo morto pelo Gerenciador de Tarefas), o Chrome sobrevive como órfão e
    continua segurando o lock do perfil. A execução seguinte não consegue usar o
    perfil e a Workana pede login de novo — mesmo com o `workana_session` intacto
    no disco. Foi exatamente o bug do "pede login toda vez".

    O caminho normal é o `/shutdown`, que fecha tudo com graça; isto é a rede de
    segurança. É seguro porque casa pelo NOSSO diretório de perfil, que é
    exclusivo do app — agora que usamos o Chrome real da máquina, essa é a única
    coisa que separa o nosso navegador do navegador pessoal do Lucas. Nunca
    afrouxar este casamento.
    """
    try:
        import psutil
    except ImportError:  # pragma: no cover - psutil é dependência declarada
        return 0

    alvo = str(config.BROWSER_PROFILE_DIR).lower()
    mortos = 0
    for proc in psutil.process_iter(["pid", "name", "cmdline"]):
        try:
            nome = (proc.info["name"] or "").lower()
            if "chrome" not in nome and "headless_shell" not in nome:
                continue
            cmdline = " ".join(proc.info["cmdline"] or []).lower()
            if alvo not in cmdline:
                continue
            proc.kill()
            mortos += 1
        except (psutil.NoSuchProcess, psutil.AccessDenied, psutil.ZombieProcess):
            continue
    if mortos:
        log.warning(
            "%d navegador(es) órfão(s) do perfil foram encerrados — sobra de um "
            "fechamento sujo anterior",
            mortos,
        )
    return mortos


class BrowserManager:
    """Dono do ciclo de vida do navegador. Uma instância por processo.

    Serializa o acesso INTEIRO: `session()` é o único caminho, e ela segura um lock
    global. Isso não é conservadorismo — é o modelo de uso que a plataforma
    espera ver. Uma pessoa tem um navegador, uma aba em foco, e faz uma coisa de
    cada vez.
    """

    def __init__(self) -> None:
        self._playwright: Playwright | None = None
        self._context: BrowserContext | None = None
        self._offscreen: bool = False
        #: UMA operação de navegador por vez, no app inteiro.
        self._op_lock = asyncio.Lock()
        #: Guarda o ciclo de vida (start/stop), separado do lock de operação.
        self._life_lock = asyncio.Lock()
        #: A aba, reaproveitada entre operações. Um humano não abre 60 abas.
        self._tab: Page | None = None
        #: True enquanto o Lucas está logando à mão.
        self._manual_hold = False
        # --- Disjuntor, POR PLATAFORMA ---
        #: chave -> (motivo, até quando). A chave "*" é o bloqueio GLOBAL: algo
        #: que não é de uma plataforma, mas do navegador em si. Um bloqueio "*"
        #: recusa tudo; um bloqueio "upwork" recusa só a Upwork.
        #:
        #: Era um par de campos soltos, e o efeito era um desafio em QUALQUER
        #: lugar parar TUDO. Com uma plataforma só isso era conservadorismo
        #: barato. Com duas passa a ser errado: a Upwork interpõe desafio muito
        #: mais, e um captcha lá mataria a fila da Workana junto — sem que nada
        #: na Workana tivesse acontecido.
        self._blocks: dict[str, tuple[str, datetime]] = {}

    # ------------------------------------------------------------------
    # Estado
    # ------------------------------------------------------------------

    @property
    def is_running(self) -> bool:
        return self._context is not None

    @property
    def offscreen(self) -> bool:
        return self._offscreen

    @property
    def manual_hold(self) -> bool:
        return self._manual_hold

    def _purge_expired(self) -> None:
        """Tira do mapa os bloqueios cujo cooldown venceu.

        Não é "liberado com confiança": é só deixar de recusar, e o próximo
        desafio trava de novo na hora. Antes isto morava dentro do getter
        `blocked`; virou método porque agora há vários leitores.
        """
        agora = datetime.now()
        vencidos = [k for k, (_, ate) in self._blocks.items() if agora >= ate]
        for chave in vencidos:
            del self._blocks[chave]

    def blocked_for(self, platform: str) -> bool:
        """True se ESTA plataforma está barrada — pelo bloqueio dela ou pelo global."""
        self._purge_expired()
        return "*" in self._blocks or platform in self._blocks

    def block_reason_for(self, platform: str) -> str:
        self._purge_expired()
        entrada = self._blocks.get(platform) or self._blocks.get("*")
        return entrada[0] if entrada else ""

    def blocked_until_for(self, platform: str) -> datetime | None:
        self._purge_expired()
        entrada = self._blocks.get(platform) or self._blocks.get("*")
        return entrada[1] if entrada else None

    def active_blocks(self) -> dict[str, tuple[str, datetime]]:
        """Todos os bloqueios ativos, para a barra de status.

        A UI precisa poder dizer QUAL plataforma caiu: "automação bloqueada"
        sem o nome manda o Lucas conferir as duas.
        """
        self._purge_expired()
        return dict(self._blocks)

    @property
    def blocked(self) -> bool:
        """Existe QUALQUER bloqueio ativo.

        Mantida — e não trocada por `blocked_for` em todo lugar — porque quem
        pergunta sem dizer a plataforma (o `/status`, a barra) quer exatamente
        isto: "tem alguma coisa travada?".
        """
        self._purge_expired()
        return bool(self._blocks)

    @property
    def block_reason(self) -> str:
        """O motivo de um dos bloqueios ativos; o global tem precedência.

        Quando o bloqueio é de uma plataforma, o nome dela vai junto: sem isso
        a mesma frase serviria para os dois casos e não diria qual.
        """
        self._purge_expired()
        if not self._blocks:
            return ""
        if (glob := self._blocks.get("*")) is not None:
            return glob[0]
        chave, (motivo, _) = next(iter(self._blocks.items()))
        return f"{chave}: {motivo}"

    @property
    def blocked_until(self) -> datetime | None:
        self._purge_expired()
        if not self._blocks:
            return None
        if (glob := self._blocks.get("*")) is not None:
            return glob[1]
        return next(iter(self._blocks.values()))[1]

    # ------------------------------------------------------------------
    # Disjuntor
    # ------------------------------------------------------------------

    def block(
        self,
        reason: str,
        platform: str = "*",
        cooldown: timedelta = BLOCK_COOLDOWN,
    ) -> None:
        """Abre o disjuntor de UMA plataforma. Toda `session()` dela é recusada.

        O default `"*"` preserva o significado de `block(motivo)`: quem não
        sabe de que plataforma veio o problema está falando do navegador, e
        parar tudo é a resposta certa nesse caso.
        """
        ate = datetime.now() + cooldown
        self._blocks[platform] = (reason, ate)
        log.error("AUTOMAÇÃO BLOQUEADA (%s) até %s: %s", platform, ate, reason)

    def unblock(self, platform: str = "*") -> None:
        """Fecha o disjuntor. Só o Lucas chama isto, depois de resolver.

        `"*"` limpa TUDO, e é o que o botão "liberar" da UI sempre significou:
        "resolvi o que havia". Passar uma plataforma limpa só a dela — um
        bloqueio global, se existir, continua de pé, porque ele não era sobre
        a plataforma que o Lucas acabou de destravar.
        """
        self._purge_expired()
        if platform == "*":
            if self._blocks:
                log.info("automação liberada pelo usuário (estava: %s)", self._blocks)
            self._blocks.clear()
            return
        if (anterior := self._blocks.pop(platform, None)) is not None:
            log.info("automação da %s liberada (estava: %s)", platform, anterior[0])

    # ------------------------------------------------------------------
    # Janela — para quem precisa chamar o Lucas no meio de uma operação
    # ------------------------------------------------------------------

    def show_window(self) -> None:
        """Traz a janela de volta à tela, SEM devolver o navegador ao Lucas.

        Diferente de `begin_manual`: aquele pega o `_op_lock` e suspende a
        automação, o que só serve para quem está FORA de uma operação. Quem já
        está dentro de uma (o envio de proposta, diante de um captcha no
        formulário) travaria no próprio lock que já segura.

        Aqui a operação continua dona da sessão; a janela só deixa de estar
        escondida para o Lucas conseguir clicar no que precisa.
        """
        _restaurar_janelas_do_perfil()

    def rehide_window(self) -> None:
        """Reesconde, se era para estar escondida. No-op se não era."""
        if self._offscreen:
            _esconder_janelas_do_perfil()

    async def screenshot_evidence(self, name: str) -> str | None:
        """Guarda uma foto da tela no momento do bloqueio.

        Sem isto, "fomos bloqueados" é indepurável: você não sabe se era captcha,
        manutenção do site ou um seletor que mudou. A foto responde em 2 segundos.
        """
        if self._tab is None:
            return None
        pasta = config.LOG_DIR / "challenges"
        pasta.mkdir(parents=True, exist_ok=True)
        caminho = pasta / f"{datetime.now():%Y%m%d-%H%M%S}-{name}.png"
        try:
            await self._tab.screenshot(path=str(caminho), full_page=False)
        except Exception as exc:  # nunca deixar a evidência derrubar o tratamento
            log.warning("não consegui salvar a evidência do bloqueio: %s", exc)
            return None
        log.warning("evidência do bloqueio salva em %s", caminho)
        return str(caminho)

    # ------------------------------------------------------------------
    # Ciclo de vida
    # ------------------------------------------------------------------

    async def start(self, offscreen: bool = False) -> None:
        async with self._life_lock:
            if self._context is not None:
                return
            config.ensure_dirs()
            # Um órfão de uma execução anterior segura o lock do perfil e faz a
            # Workana pedir login mesmo com a sessão salva. Limpa antes de subir.
            _kill_leftover_browsers()
            # Só agora, com o navegador comprovadamente fechado, dá para mexer
            # nas preferências dele.
            _reparar_posicao_salva()
            self._playwright = await async_playwright().start()
            self._offscreen = offscreen
            self._context = await self._playwright.chromium.launch_persistent_context(
                **launch_kwargs()
            )
            self._tab = None
            # `self._offscreen`, não o argumento: o Chrome leva segundos para
            # subir, e o interruptor pode ter mudado nesse meio-tempo.
            if self._offscreen:
                await self._esconder()
            log.info("Chrome iniciado (escondido=%s)", self._offscreen)

    async def _esconder(self) -> None:
        """Esconde a janela, depois que ela existe.

        Precisa ser DEPOIS do launch (e não um argumento de linha de comando):
        a janela só pode ser escondida quando já tem um handle. A espera curta
        é porque o Chrome cria a janela alguns milissegundos após o processo
        responder — sem ela, o `EnumWindows` não acha nada para esconder.
        """
        for _ in range(10):
            if _esconder_janelas_do_perfil():
                return
            await asyncio.sleep(0.2)
        log.warning("não consegui esconder a janela do Chrome")

    async def stop(self) -> None:
        async with self._life_lock:
            self._tab = None
            self._manual_hold = False
            if self._context is not None:
                try:
                    await self._context.close()
                except Exception as exc:
                    log.warning("erro ao fechar o contexto: %s", exc)
                self._context = None
            if self._playwright is not None:
                await self._playwright.stop()
                self._playwright = None
            log.info("navegador encerrado")

    async def ensure_started(self, offscreen: bool | None = None) -> None:
        """Garante que o navegador está no ar; inicia se não estiver.

        Rede de segurança: o envio de proposta e o sync de anexos assumem o
        navegador iniciado, mas ele só sobe numa busca. Se você reabre o app com
        leads salvos e vai direto mandar a fila, sem isto o `_context` é None e o
        envio quebra com "navegador não iniciado".
        """
        if self._context is None:
            await self.start(
                offscreen=self._offscreen if offscreen is None else offscreen
            )

    async def set_offscreen(self, offscreen: bool) -> None:
        """Esconde a janela (transparente, não minimizada), ou traz de volta.

        Não derruba mais o navegador para alternar. A versão anterior dava
        `stop()` + `start()` porque a posição da janela era um argumento de
        linha de comando — e reiniciar o Chrome para mudar onde a janela fica é
        caro, mexe no lock do perfil e mata páginas em voo. Esconder é uma
        chamada ao Windows sobre uma janela que já existe.

        **Não pega o `_op_lock`, de propósito.** Isto não toca em aba nenhuma, só
        na janela, e o interruptor serve para depurar: é no meio de uma busca ou
        de um envio que se quer ver o navegador. Esperando o lock, o comando só
        valeria quando a operação que se queria olhar já tivesse acabado.
        """
        if self._offscreen == offscreen:
            return
        self._offscreen = offscreen
        if self._context is None:
            return  # vale na próxima vez que o navegador subir
        if not offscreen:
            _restaurar_janelas_do_perfil()
        elif not self._manual_hold:
            # Em uso manual a janela é do Lucas (login, conferência): quem
            # reesconde é o `end_manual`, quando ele terminar.
            await self._esconder()

    # ------------------------------------------------------------------
    # O único caminho de acesso
    # ------------------------------------------------------------------

    async def _ensure_tab(self) -> Page:
        """A aba principal. Reaproveita a que o contexto persistente já abriu."""
        if self._tab is not None and not self._tab.is_closed():
            return self._tab
        assert self._context is not None
        # `launch_persistent_context` já entrega uma aba (`about:blank`). Abrir
        # outra deixaria uma órfã aberta para sempre.
        abertas = [p for p in self._context.pages if not p.is_closed()]
        self._tab = abertas[0] if abertas else await self._context.new_page()
        return self._tab

    def _guard(self, platform: str = "*") -> None:
        """Recusa a sessão se esta plataforma está barrada, ou se o Lucas está logando.

        Com `"*"` a pergunta é "existe algum bloqueio" — o comportamento antigo,
        conservador, e o certo para quem chama sem declarar a plataforma.
        """
        if platform == "*":
            if self.blocked:
                raise BrowserBlocked(self.block_reason, self.blocked_until)
        elif self.blocked_for(platform):
            raise BrowserBlocked(
                self.block_reason_for(platform),
                self.blocked_until_for(platform),
                platform=platform,
            )
        if self._manual_hold:
            raise ManualHold()

    @asynccontextmanager
    async def try_session_pages(
        self, count: int, reason: str, *, platform: str = "*"
    ) -> AsyncIterator[list[Page]]:
        """Como `session_pages`, mas DESISTE se o lock já está tomado.

        A checagem é otimista: entre ver o lock livre e pegá-lo, outra operação
        pode entrar na frente. Tudo bem — o pior caso é o poller esperar uma
        vez, e não uma fila de polls empilhados atrás de um envio lento, que é o
        que este método existe para evitar.
        """
        if self._op_lock.locked():
            raise BusyElsewhere()
        async with self.session_pages(count, reason, platform=platform) as pages:
            yield pages

    @asynccontextmanager
    async def session(
        self, reason: str, *, platform: str = "*"
    ) -> AsyncIterator[Page]:
        """Empresta a aba principal para UMA operação.

        `reason` aparece no log: quando duas operações disputam a vez, saber quem
        estava segurando é a diferença entre depurar e adivinhar.

        A aba NÃO é fechada no fim — ela é reaproveitada, como a aba de uma
        pessoa que fica aberta o dia todo.
        """
        async with self.session_pages(1, reason, platform=platform) as pages:
            yield pages[0]

    @asynccontextmanager
    async def session_pages(
        self, count: int, reason: str, *, platform: str = "*"
    ) -> AsyncIterator[list[Page]]:
        """Empresta N abas para UMA operação. Todo acesso ao navegador passa aqui.

        `platform` é KEYWORD-ONLY e tem default: as chamadas posicionais que já
        existiam (`session_pages(3, "busca")`) continuam válidas e continuam
        significando o que significavam. Quem declara a plataforma ganha o
        disjuntor dela; quem não declara é barrado por qualquer bloqueio.

        O lock continua sendo por OPERAÇÃO, não por aba: a busca pode usar três
        abas ao mesmo tempo, mas enquanto ela roda nada mais toca o navegador —
        um envio de proposta não vai disputar a sessão no meio de uma varredura.
        É essa a separação que importa. Abrir três abas para ler três páginas de
        uma listagem é o que qualquer pessoa faz com Ctrl+clique; o que ninguém
        faz é preencher um formulário de proposta enquanto pagina a busca.

        A aba principal é reaproveitada e nunca fechada; as extras são
        temporárias e somem no fim, para não acumular aba órfã.
        """
        self._guard(platform)

        async with self._op_lock:
            # Rechecagem: o bloqueio pode ter sido aberto por quem estava na
            # frente na fila do lock — que é justamente o caso que importa.
            self._guard(platform)

            await self.ensure_started()
            assert self._context is not None
            log.debug("sessão de navegador (%d aba[s]): %s", count, reason)

            abertas_antes = len(self._context.pages)
            paginas = [await self._ensure_tab()]
            extras: list[Page] = []
            try:
                for _ in range(max(0, count - 1)):
                    extra = await self._context.new_page()
                    extras.append(extra)
                    paginas.append(extra)

                # ABRIR ABA DESMINIMIZA A JANELA. Medido em 04/08/2026: com o
                # navegador escondido, um único `new_page()` traz a janela de
                # volta para a tela (o `goto()` não traz — é a criação do alvo).
                # Como a busca padrão lê 3 páginas, toda varredura fazia a
                # janela pular na cara do Lucas, e nada a escondia de novo: o
                # `_esconder()` só rodava no `start()`. Reesconder aqui, e não
                # no `finally`, porque a janela precisa sumir ANTES da operação,
                # não depois — é durante que ela incomoda.
                #
                # Chamada direta em vez de `_esconder()`: aquele repete por 2s
                # esperando a janela EXISTIR, o que aqui já é certo.
                if self._offscreen and len(self._context.pages) > abertas_antes:
                    _esconder_janelas_do_perfil()

                yield paginas
            finally:
                for extra in extras:
                    try:
                        await extra.close()
                    except Exception as exc:  # nunca mascarar o erro original
                        log.debug("aba extra não fechou: %s", exc)

    # ------------------------------------------------------------------
    # Uso manual (login)
    # ------------------------------------------------------------------

    async def begin_manual(self, url: str) -> None:
        """Entrega o navegador ao Lucas e suspende a automação.

        Antes, `/browser/login` abria uma página nova direto no contexto,
        furando o semáforo: o login competia com a busca pela mesma sessão.
        """
        async with self._op_lock:
            await self.ensure_started()
            page = await self._ensure_tab()
            await page.goto(url, wait_until="domcontentloaded")
            await page.bring_to_front()
            # Se a janela estava minimizada, `bring_to_front` traz a ABA para a
            # frente mas não desminimiza a JANELA — o Lucas ficaria olhando para
            # nada, esperando um login que está escondido na barra de tarefas.
            _restaurar_janelas_do_perfil()
            self._manual_hold = True
        log.info("navegador em uso manual: %s", url)

    async def hold_current(self, reason: str) -> None:
        """Entrega o navegador ao Lucas SEM navegar — a aba fica como está.

        Diferente de `begin_manual`, que abre uma URL: aqui o valor está
        justamente no que já está na tela. É o que sustenta o "conferir no
        site": o app preenche o formulário inteiro e para, e o Lucas revisa e
        clica em enviar com os próprios olhos e o próprio dedo.

        Não pega o `_op_lock`: quem chama já está DENTRO de uma sessão, e pedir
        o lock aqui travaria contra si mesmo.
        """
        self._manual_hold = True
        try:
            page = await self._ensure_tab()
            await page.bring_to_front()
        except Exception:  # a aba pode ter morrido; o hold vale mesmo assim
            log.warning("não consegui trazer a aba para a frente", exc_info=True)
        _restaurar_janelas_do_perfil()
        log.info("navegador entregue para conferência: %s", reason)

    def end_manual(self) -> None:
        """Devolve o navegador à automação — e reesconde, se era para estar."""
        self._manual_hold = False
        if self._offscreen:
            _esconder_janelas_do_perfil()
        log.info("uso manual encerrado; automação liberada")

    async def is_logged_in(self, url: str, logged_out_marker: str) -> bool:
        """Heurística de login: procura um marcador que só aparece deslogado."""
        async with self.session("checagem de login") as page:
            await page.goto(url, wait_until="domcontentloaded")
            return await page.locator(logged_out_marker).count() == 0


#: Instância única usada pelo app.
browser = BrowserManager()
