"""Valor da proposta, a partir da classe do trabalho.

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

O que MUDOU: este módulo tinha a própria lista de termos, uma tabela de regras
ordenada onde a primeira que casasse vencia. Eram duas classificações
independentes do mesmo texto — a do score e a do preço — e elas já divergiam:
`aplicativo` era termo forte no score e estava explicitamente fora do preço.
Agora existe uma classificação só (`taxonomy.classify_work`), e o preço é uma
consulta por tier.

Note que a ordem do PREÇO não é a ordem do RANKING: institucional custa mais que
animado, embora animado ranqueie acima de institucional. Não é inconsistência —
o ranking mede o quanto o Lucas quer o trabalho, o preço mede a âncora de
mercado daquele tipo de vídeo.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from freela.services.taxonomy import ServiceTier, WorkClass


@dataclass(slots=True)
class BidDecision:
    amount: float
    rule: str
    matched_terms: list[str] = field(default_factory=list)
    #: True quando o valor fica acima do teto anunciado pelo cliente. NÃO é um
    #: erro — é a estratégia. A UI mostra isso como informação, não como alerta.
    above_announced_range: bool = False
    announced_max: float | None = None
    #: Quando o app NÃO consegue decidir um valor sozinho. O envio automático é
    #: bloqueado e o lead vai para a sua revisão.
    needs_review: bool = False
    review_reason: str | None = None


def price_for_class(
    work_class: WorkClass,
    amounts_by_tier: dict[str, float],
    default_amount: float,
    announced_max: float | None = None,
    hourly: bool = False,
) -> BidDecision:
    """Decide o valor da proposta a partir da classe já detectada.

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

    valor = amounts_by_tier.get(work_class.tier.value)
    if valor is None:
        valor, rotulo = default_amount, "Padrão"
    else:
        valor, rotulo = float(valor), work_class.label

    return BidDecision(
        amount=valor,
        rule=rotulo,
        matched_terms=list(work_class.tier_terms),
        above_announced_range=(announced_max is not None and valor > announced_max),
        announced_max=announced_max,
    )


#: Frase de serviço por tier, para o `%service` do template. A mensagem diz "eu
#: sou produtor de %service", então precisa ser uma FRASE (substantivo no
#: plural), não um adjetivo solto nem o rótulo curto da UI.
SERVICE_PHRASES: dict[ServiceTier, str] = {
    ServiceTier.EXPLAINER: "vídeos explicativos e animados",
    ServiceTier.ANIMATED: "animações e motion graphics",
    ServiceTier.INSTITUTIONAL: "vídeos institucionais",
    ServiceTier.EDITING: "edição de vídeos",
    ServiceTier.PERSONAL: "produções audiovisuais",
    ServiceTier.UNKNOWN: "vídeos animados e explicativos",
}
