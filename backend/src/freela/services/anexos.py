"""Anexos da Workana agrupados pelo SUFIXO do nome do arquivo.

Os arquivos seguem a convenção `<Cliente>_<SUFIXO>.mp4`, e o sufixo é o TIPO de
trabalho: `NVS_SAAS.mp4`, `Agenda360_SAAS_CAPTURAS.mp4`, `Dra_Juliana_REELS.mp4`.
Escolher por grupo ("todos os SAAS_CAPTURAS") é como o Lucas pensa a proposta,
e é também o que a IA escolhe (24/09/2026).

A regra mora AQUI e só aqui: a tela recebe o sufixo pronto da rota, e a IA usa
a mesma função. Uma segunda implementação em Dart divergiria no primeiro nome
estranho.
"""

from __future__ import annotations

from pathlib import PurePath


def suffix_of(nome: str) -> str:
    """O sufixo do nome: a sequência FINAL de tokens todos em maiúsculas.

    Nunca inclui o PRIMEIRO token, que é sempre o cliente: `NVS_SAAS` precisa
    dar `SAAS`, e não `NVS_SAAS` — "NVS" também é maiúsculo. O cliente pode ter
    `_` no nome (`Dra_Juliana_REELS`, `comunidade_milhas_VIDEO`), e é por isso
    que a regra é "a sequência final em maiúsculas", e não "o último token":
    `Agenda360_SAAS_CAPTURAS` dá `SAAS_CAPTURAS`.

    `str.isupper()` aceita acento (`ANIMAÇÂO`) e recusa token sem letra
    (`123`). Sem sufixo, devolve "".
    """
    tokens = PurePath(nome.strip()).stem.split("_")
    fim = len(tokens)
    inicio = fim
    while inicio > 1 and tokens[inicio - 1].isupper():
        inicio -= 1
    return "_".join(tokens[inicio:fim])


def group_by_suffix(nomes: list[str]) -> dict[str, list[str]]:
    """Sufixo -> nomes, na ordem em que os nomes chegaram."""
    grupos: dict[str, list[str]] = {}
    for nome in nomes:
        grupos.setdefault(suffix_of(nome), []).append(nome)
    return grupos
