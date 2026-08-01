"""Carregador de seletores com cadeia de fallback.

O v1 tinha seletores CSS espalhados pelo código, alguns deles hashes de
styled-components que mudam a cada deploy do site (o Contra é o caso extremo:
`p[class='bYPztT fanexX fEVEmD jrIcfy dzzxQt']`). Quando o site mudava, o app
silenciosamente parava de achar projetos e era preciso recompilar.

Aqui os seletores vivem em YAML, cada campo é uma LISTA tentada em ordem, e o
parser registra qual funcionou. Consertar uma quebra vira editar um arquivo de
texto.
"""

from __future__ import annotations

import logging
from functools import lru_cache
from typing import Any

import yaml

from freela import config

log = logging.getLogger("freela.selectors")


class SelectorSet:
    """Os seletores de uma plataforma, carregados do YAML."""

    def __init__(self, name: str, data: dict[str, Any]) -> None:
        self.name = name
        self._data = data

    _MISSING = object()

    def get(self, *path: str, default: Any = _MISSING) -> Any:
        """Navega o YAML por caminho: get('listing', 'title').

        Com `default`, devolve o default em vez de levantar quando o caminho não
        existe — útil para seletores opcionais (ex.: entrega de portfólio, que
        está sendo redefinida).
        """
        node: Any = self._data
        for key in path:
            if not isinstance(node, dict) or key not in node:
                if default is not self._MISSING:
                    return default
                raise KeyError(f"[{self.name}] seletor ausente: {'.'.join(path)}")
            node = node[key]
        return node

    def chain(self, *path: str) -> list[str]:
        """Retorna a lista de seletores candidatos para um campo."""
        value = self.get(*path)
        if isinstance(value, str):
            return [value]
        if isinstance(value, list):
            return [str(v) for v in value]
        raise TypeError(f"[{self.name}] {'.'.join(path)} deveria ser lista ou string")


@lru_cache(maxsize=8)
def load(platform: str) -> SelectorSet:
    path = config.SELECTORS_DIR / f"{platform}.yaml"
    if not path.exists():
        raise FileNotFoundError(f"seletores não encontrados para {platform!r}: {path}")
    with path.open("r", encoding="utf-8") as f:
        data = yaml.safe_load(f)
    return SelectorSet(platform, data)


def reload() -> None:
    """Recarrega os YAMLs sem reiniciar o backend — útil ao consertar um seletor."""
    load.cache_clear()
