"""Interação com cara de gente.

Não é teatro. O fingerprint do navegador responde "quem é você"; o comportamento
responde "você é uma pessoa?" — e a segunda pergunta é a que a Workana passou a
fazer. Um navegador perfeitamente disfarçado que carrega três páginas no mesmo
milissegundo, preenche um formulário sem tocar no teclado e envia propostas a
cada 30 segundos cravados continua sendo obviamente um robô.

Duas regras não óbvias moram aqui:

**Campo curto digita, texto longo cola.** O `fill()` do Playwright injeta o valor
via CDP: nenhum `keydown`, nenhum `input` caractere a caractere, o valor aparece
atômico. Num formulário Vue com telemetria, isso é gritante. Mas digitar uma
proposta de 1500 caracteres letra por letra também não é humano — ninguém faz
isso; as pessoas colam. Então: campos curtos (valor, prazo) são DIGITADOS com
cadência irregular, e o texto da proposta é COLADO com
`keyboard.insert_text`, que dispara `beforeinput`/`input` de verdade.

**Nada de intervalo constante.** Um relógio é mais denunciador que a pressa.
Todas as pausas daqui saem de `random.uniform`, nunca de uma constante.
"""

from __future__ import annotations

import asyncio
import logging
import random

from patchright.async_api import Locator, Page

log = logging.getLogger("freela.humanize")

#: Cadência de digitação, em milissegundos por tecla. A faixa é larga de
#: propósito: o desvio-padrão do intervalo entre teclas é, ele próprio, um
#: sinal — gente digita irregular, robô digita com métrica.
TYPING_DELAY_MS = (55, 165)

#: Acima disto, o texto é COLADO em vez de digitado.
#:
#: Não é só robustez: uma resposta canônica de 172 caracteres — sempre a mesma,
#: guardada num YAML — levaria de 10 a 28 segundos sendo digitada tecla a tecla.
#: Ninguém faz isso. Quem tem uma resposta pronta, cola.
TYPING_MAX_CHARS = 60


def _typing_timeout(text: str, delay_ms: int) -> float:
    """Quanto tempo dar para digitar `text`.

    Existe porque um timeout CONSTANTE numa operação cuja duração é
    proporcional ao tamanho do texto é uma corrida perdida — e foi um bug real:
    `press_sequentially` recebia 5000ms fixos, então qualquer campo acima de
    ~45 caracteres estourava. Pior, nas perguntas do formulário (onde a exceção
    era engolida) o efeito não era falhar: era **truncar a resposta** no meio e
    seguir em frente, mandando a proposta pela metade sem avisar ninguém.

    O timeout tem que sair da mesma conta que a duração.
    """
    return 3000 + len(text) * (delay_ms + 80)


def jitter(base: float, spread: float = 0.35) -> float:
    """Um valor perto de `base`, nunca igual duas vezes.

    `spread` é a fração de variação: 0.35 significa ±35%.
    """
    return base * random.uniform(1 - spread, 1 + spread)


async def pause(low: float, high: float) -> None:
    """Uma pausa sorteada, em segundos."""
    await asyncio.sleep(random.uniform(low, high))


async def dwell(page: Page, low: float = 1.2, high: float = 3.5) -> None:
    """Permanência: o tempo que uma pessoa leva olhando a página antes de agir.

    O código anterior ia de `goto` para `parse` em zero milissegundo, o que é
    fisicamente impossível para um leitor humano.
    """
    await asyncio.sleep(random.uniform(low, high))


async def human_scroll(page: Page, passos: int | None = None) -> None:
    """Rola a página como quem lê: alguns golpes de roda, de tamanhos diferentes.

    É disfarce, e só. A versão anterior deste texto afirmava que a listagem da
    Workana só materializa cards quando eles entram na viewport — MEDIDO em
    04/08/2026, é falso: os cards existem no DOM assim que o Vue renderiza, e o
    parser extrai a página inteira sem rolagem alguma. O único `lazy` da
    listagem é `loading="lazy"` em bandeiras e avatares.

    Consequência prática: o alcance daqui é curto (2 a 5 golpes cobrem 560 a
    3.600px de uma listagem de ~10.400px) e isso não custa lead nenhum. Não
    aumente estes números esperando achar mais projetos.
    """
    passos = passos if passos is not None else random.randint(2, 5)
    for _ in range(passos):
        try:
            await page.mouse.wheel(0, random.randint(280, 720))
        except Exception:  # a aba pode ter navegado no meio; não é fatal
            return
        await asyncio.sleep(random.uniform(0.25, 0.9))


async def human_click(locator: Locator, timeout: float = 5000) -> None:
    """Clica passando o mouse por cima antes, e num ponto ALEATÓRIO do elemento.

    O clique padrão do Playwright acerta sempre o centro geométrico exato. Uma
    sequência de cliques todos no pixel central de cada botão é um padrão que
    nenhum mouse humano produz.
    """
    try:
        await locator.scroll_into_view_if_needed(timeout=timeout)
    except Exception:
        pass

    caixa = None
    try:
        caixa = await locator.bounding_box()
    except Exception:
        pass

    if caixa and caixa["width"] > 4 and caixa["height"] > 4:
        page = locator.page
        # Uma margem de 20% em cada borda: gente acerta o miolo do botão, não a
        # quina — mas também não o centro matemático.
        x = caixa["x"] + caixa["width"] * random.uniform(0.25, 0.75)
        y = caixa["y"] + caixa["height"] * random.uniform(0.3, 0.7)
        try:
            await page.mouse.move(x, y, steps=random.randint(6, 14))
            await asyncio.sleep(random.uniform(0.06, 0.22))
            await page.mouse.click(x, y, delay=random.randint(40, 120))
            return
        except Exception as exc:
            log.debug("clique por mouse falhou (%s); caindo no clique direto", exc)

    # Fallback: o elemento não tem caixa utilizável (fora da tela, display:none
    # animado, etc.). Melhor um clique comum do que operação nenhuma.
    await locator.click(timeout=timeout)


async def _confirmar(locator: Locator, esperado: str) -> None:
    """Confere que o campo ficou com o texto INTEIRO, e conserta se não ficou.

    Mesma disciplina que já usamos em portfólios e anexos: agir e VERIFICAR, em
    vez de agir e torcer. Aqui ela vale ainda mais, porque a falha silenciosa é
    pior que a barulhenta — um campo truncado não parece erro nenhum, só uma
    proposta mal escrita chegando no cliente.
    """
    try:
        atual = await locator.input_value(timeout=2000)
    except Exception:
        return  # não é input/textarea (contenteditable, etc.): nada a conferir
    if atual == esperado:
        return
    log.warning(
        "campo ficou incompleto (%d de %d caracteres) — corrigindo",
        len(atual),
        len(esperado),
    )
    await locator.fill(esperado)


async def human_type(locator: Locator, text: str, timeout: float = 5000) -> None:
    """Campo CURTO: clica, limpa e digita com cadência irregular.

    Acima de `TYPING_MAX_CHARS` o texto é COLADO — ver `paste_text`. O `timeout`
    aqui vale para achar e clicar no elemento; o da digitação sai de
    `_typing_timeout`, porque depende do tamanho do texto.
    """
    if len(text) > TYPING_MAX_CHARS:
        await paste_text(locator, text, timeout=timeout)
        return

    await human_click(locator, timeout=timeout)
    await asyncio.sleep(random.uniform(0.1, 0.3))
    try:
        await locator.fill("")  # limpar é um gesto só (Ctrl+A, Del)
    except Exception:
        pass

    delay = random.randint(*TYPING_DELAY_MS)
    await locator.press_sequentially(
        text, delay=delay, timeout=_typing_timeout(text, delay)
    )
    await _confirmar(locator, text)
    await asyncio.sleep(random.uniform(0.15, 0.5))


async def paste_text(locator: Locator, text: str, timeout: float = 5000) -> None:
    """Texto LONGO: foca o campo e cola.

    `insert_text` emite `beforeinput`/`input` reais — que é o que o Vue observa —
    sem fingir 1500 teclas. É o gesto que uma pessoa de fato faz com um texto
    pronto: Ctrl+V.
    """
    await human_click(locator, timeout=timeout)
    await asyncio.sleep(random.uniform(0.2, 0.6))
    try:
        await locator.fill("")
    except Exception:
        pass
    await locator.page.keyboard.insert_text(text)
    await _confirmar(locator, text)
    # A releitura antes de seguir: uma pessoa olha o que colou.
    await asyncio.sleep(random.uniform(0.6, 1.8))
