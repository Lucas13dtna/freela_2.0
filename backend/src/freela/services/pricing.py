"""Valor da proposta: classificação por tipo de serviço.

Contexto que o Lucas deu, e que define este módulo:

- O valor da proposta **não é um orçamento**. Ele é renegociado e reproposto
  antes de fechar. O template dele já avisa isso ao cliente, literalmente:
  *"(O valor da proposta não é o valor final)"*.

- Trabalhos diferentes têm âncoras diferentes. Um explicativo animado não vale
  o mesmo que editar reels, e propor o mesmo valor para os dois é errar os dois.

- **O valor NÃO é travado na faixa anunciada.** Para explicativo animado, o
  Lucas propõe deliberadamente acima do que o cliente publicou — clientes pedem
  barato demais nesse tipo de trabalho, e ele não compete por preço ali. O valor
  vira um filtro: quem não pode pagar se auto-elimina. Travar na faixa
  destruiria esse posicionamento.

A classificação usa a mesma máquina de termos do scoring (fronteira de palavra,
sem acento), e a PRIMEIRA regra que casar vence — por isso a ordem importa:
as regras premium vêm antes das de commodity.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from freela.services.scoring import _normalize, _term_hits


@dataclass(slots=True)
class BidRule:
    name: str
    #: Casa se QUALQUER um destes termos aparecer no título ou na descrição.
    match_any: list[str]
    amount: float

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> BidRule:
        return cls(
            name=str(d.get("name", "")),
            match_any=[str(t) for t in (d.get("match_any") or [])],
            amount=float(d.get("amount", 0)),
        )


@dataclass(slots=True)
class BidDecision:
    amount: float
    rule: str
    matched_terms: list[str]
    #: True quando o valor fica acima do teto anunciado pelo cliente. NÃO é um
    #: erro — é a estratégia. A UI mostra isso como informação, não como alerta.
    above_announced_range: bool = False
    announced_max: float | None = None
    #: Quando o app NÃO consegue decidir um valor sozinho. O envio automático é
    #: bloqueado e o lead vai para a sua revisão.
    needs_review: bool = False
    review_reason: str | None = None


def classify_and_price(
    title: str,
    description: str,
    rules: list[BidRule],
    default_amount: float,
    announced_max: float | None = None,
    hourly: bool = False,
) -> BidDecision:
    """Decide o valor da proposta a partir do tipo de serviço.

    Não há trava na faixa anunciada: se o valor sai acima, sai acima — é o
    posicionamento, não um bug.

    A única exceção é o trabalho POR HORA: a Workana também publica projetos
    cotados por hora ("Menos de R$ 80 / hora"), e propor um valor fechado ali é
    um erro categórico. Nesses casos o app se recusa a decidir e manda para
    revisão, em vez de chutar.
    """
    if hourly:
        return BidDecision(
            amount=0.0,
            rule="Por hora",
            matched_terms=[],
            announced_max=announced_max,
            needs_review=True,
            review_reason=(
                "O cliente cotou este projeto POR HORA. Um valor fechado não se "
                "aplica — decida o valor manualmente."
            ),
        )

    haystack = _normalize(f"{title} {description}")

    for rule in rules:
        hits = _term_hits(haystack, rule.match_any)
        if hits:
            return BidDecision(
                amount=rule.amount,
                rule=rule.name,
                matched_terms=hits,
                above_announced_range=(
                    announced_max is not None and rule.amount > announced_max
                ),
                announced_max=announced_max,
            )

    return BidDecision(
        amount=default_amount,
        rule="Padrão",
        matched_terms=[],
        above_announced_range=(
            announced_max is not None and default_amount > announced_max
        ),
        announced_max=announced_max,
    )
