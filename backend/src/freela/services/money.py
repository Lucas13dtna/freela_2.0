"""Formatação e leitura de dinheiro, por moeda.

Existe porque o app deixou de ter uma moeda só. Enquanto era tudo Workana, um
`f"R$ {valor:,.0f}"` espalhado pelo código estava certo; com a Upwork cobrando em
dólar, cada um desses lugares vira uma mentira silenciosa — um valor em USD
escrito com "R$" na frente não quebra nada, só engana quem lê.

O separador de milhar segue a MOEDA, não a locale da máquina. Isso importa mais
do que parece: "US$ 1.200" lê-se "mil e duzentos" para o Lucas e "um vírgula
dois" para o cliente americano que recebe a proposta.
"""

from __future__ import annotations

from freela.platforms.parsing import DEFAULT_CURRENCY, parse_currency, parse_money

#: Símbolo por moeda. Uma moeda desconhecida cai no próprio código ("JPY 500"),
#: que é feio mas honesto — melhor do que assumir um símbolo errado.
SYMBOLS: dict[str, str] = {
    "BRL": "R$",
    "USD": "US$",
    "EUR": "€",
}

#: Separadores por moeda: (milhar, decimal).
_SEPARATORS: dict[str, tuple[str, str]] = {
    "BRL": (".", ","),
    "EUR": (".", ","),
    "USD": (",", "."),
}


def symbol(currency: str) -> str:
    return SYMBOLS.get(currency, currency)


def format_amount(
    value: float, currency: str = DEFAULT_CURRENCY, decimals: int = 0
) -> str:
    """`format_amount(2500, "BRL")` -> "R$ 2.500". `(1200, "USD")` -> "US$ 1,200"."""
    milhar, decimal = _SEPARATORS.get(currency, (",", "."))
    # Formata no padrão anglo e troca os separadores depois, num passo só. Fazer
    # em dois `replace` encadeados trocaria o que o primeiro acabou de escrever.
    texto = f"{value:,.{decimals}f}"
    tabela = {",": milhar, ".": decimal}
    corpo = "".join(tabela.get(c, c) for c in texto)
    return f"{symbol(currency)} {corpo}"


def parse_amount(raw: str, currency: str | None = None) -> float | None:
    """Um valor único a partir de texto. `None` quando não há número.

    Delega em `parse_money` de propósito, em vez de ter a sua própria conversão:
    duas implementações do formato brasileiro foi exatamente o tipo de coisa que
    fez "R$ 2.500" virar 2.5 no v1.
    """
    minimo, maximo = parse_money(raw, currency)
    return minimo if minimo is not None else maximo


__all__ = [
    "DEFAULT_CURRENCY",
    "SYMBOLS",
    "format_amount",
    "parse_amount",
    "parse_currency",
    "symbol",
]
