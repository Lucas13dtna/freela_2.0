"""Tira do texto da IA as marcas que denunciam que ele foi escrito por IA.

Hoje é uma marca só: o **travessão entre espaços** (` — `). Modelos de
linguagem o usam num volume que ninguém usa escrevendo depressa uma proposta,
e um cliente que já leu dez propostas geradas reconhece o padrão antes de ler
o conteúdo. A troca por vírgula custa nada em sentido e apaga a assinatura.

Por que um filtro DEPOIS, e não uma instrução no prompt: instrução de estilo
vaza. Ela é obedecida nos primeiros parágrafos e afrouxa nos últimos, e a falha
é silenciosa — você só descobre relendo cada proposta. Uma substituição
determinística acontece sempre, e é conferível.

## O que ele NÃO toca, de propósito

* **Travessão colado** (`5—10`, `2024—2025`): é intervalo, não pausa. Virar
  "5, 10" mudaria o significado do número.
* **Travessão em começo de linha** (`— item`): é marcador de lista. Virar
  ", item" quebraria a lista.
* **O seu template.** O filtro roda sobre o que a IA gera, e você escreve como
  quiser. Um filtro global apagaria o seu estilo junto com o dela.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator

#: Travessão, meia-risca e barra horizontal. Os três aparecem: o modelo
#: alterna entre eles, e um filtro que pegasse só o primeiro deixaria passar
#: exatamente o mesmo padrão com outro código de caractere.
TRAVESSOES = "—–―"

#: Espaço-travessão-espaço, com texto dos dois lados.
#:
#: `[ \t]` e não `\s`: exigir espaço comum dos DOIS lados é o que separa a
#: pausa retórica do intervalo numérico e do marcador de lista, e deixar a
#: quebra de linha de fora preserva a estrutura do texto — um travessão no fim
#: da linha não pode grudar dois parágrafos.
_TRAVESSAO = re.compile(rf"(?<=\S)[ \t]+[{TRAVESSOES}]+[ \t]+(?=\S)")

#: Depois destes, a vírgula seria a segunda pontuação seguida ("algo, , mais").
_JA_PONTUADO = ",;:.!?"


def _troca(m: re.Match[str]) -> str:
    anterior = m.string[m.start() - 1]
    return " " if anterior in _JA_PONTUADO else ", "


def sem_travessoes(texto: str) -> str:
    """` — ` vira `, `. Idempotente: rodar duas vezes dá o mesmo resultado."""
    return _TRAVESSAO.sub(_troca, texto)


#: O que pode ainda virar um travessão quando chegar mais texto: um espaço, um
#: travessão, ou uma sequência deles no fim do que já temos.
_INACABADO = re.compile(rf"[ \t{TRAVESSOES}]*$")


def filtrar_stream(pedacos: Iterable[str]) -> Iterator[str]:
    """O mesmo filtro, sobre o texto que chega em pedaços.

    Existe porque a redação é streaming e os pedaços quebram em qualquer lugar:
    ` — ` chega com frequência como `" —"` e `" isso"`, em pedaços diferentes.
    Filtrar cada um isoladamente não veria padrão nenhum — o travessão passaria
    inteiro, e o filtro pareceria funcionar porque o teste de texto pronto
    passa.

    Então segura a cauda que ainda pode crescer (espaços e travessões do fim,
    mais o caractere anterior, que é quem decide entre `, ` e ` `) e solta o
    resto. O que fica retido são dois ou três caracteres: a UI não pisca.
    """
    retido = ""
    for pedaco in pedacos:
        limpo = sem_travessoes(retido + pedaco)
        # Um a menos para manter em mãos o caractere ANTERIOR à cauda.
        corte = max(0, _INACABADO.search(limpo).start() - 1)  # type: ignore[union-attr]
        if corte:
            yield limpo[:corte]
        retido = limpo[corte:]
    if retido:
        yield sem_travessoes(retido)
