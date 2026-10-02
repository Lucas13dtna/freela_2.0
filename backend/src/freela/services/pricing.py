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
    #: A moeda de `amount`. Sem isto, "1200" é ambíguo entre R$ e US$ na hora de
    #: mostrar na tela e de escrever a proposta.
    currency: str = "BRL"
    #: True quando `amount` é um valor POR HORA, não o preço fechado do projeto.
    #: Muda o rótulo na UI e o texto que a IA escreve — propor "US$ 90" num
    #: projeto por hora e num de valor fechado são duas propostas diferentes.
    is_hourly: bool = False


def price_for_class(
    work_class: WorkClass,
    amounts_by_tier: dict[str, float],
    default_amount: float,
    announced_max: float | None = None,
    hourly: bool = False,
    hourly_rates_by_tier: dict[str, float] | None = None,
    currency: str = "BRL",
) -> BidDecision:
    """Decide o valor da proposta a partir da classe já detectada.

    Não há trava na faixa anunciada: se o valor sai acima, sai acima — é o
    posicionamento, não um bug.

    **Trabalho POR HORA.** Antes, este caso sempre caía em revisão manual: propor
    um valor FECHADO num projeto cotado por hora é um erro categórico, e o app
    preferia não chutar. Isso continua certo, mas a conclusão estava errada — o
    que faltava não era cautela, era uma tabela de valor/hora. Com ela, o app
    responde a pergunta certa ("quanto vale a minha hora neste tipo de
    trabalho?") em vez de se recusar a responder a errada.

    Sem taxa configurada para o tier, volta ao comportamento antigo: revisão
    manual. É a diferença entre "não sei" e "não se aplica".
    """
    if hourly:
        taxa = (hourly_rates_by_tier or {}).get(work_class.tier.value)
        if taxa is None:
            return BidDecision(
                amount=0.0,
                rule="Por hora",
                matched_terms=[],
                announced_max=announced_max,
                needs_review=True,
                currency=currency,
                is_hourly=True,
                review_reason=(
                    "O cliente cotou este projeto POR HORA e não há valor/hora "
                    f"configurado para '{work_class.label}'. Configure nos "
                    "Ajustes ou decida o valor manualmente."
                ),
            )
        return BidDecision(
            amount=float(taxa),
            rule=f"Por hora — {work_class.label}",
            matched_terms=list(work_class.tier_terms),
            # `announced_max` de um projeto por hora é uma TAXA anunciada, e
            # comparar valor/hora com valor/hora é legítimo — diferente de
            # comparar um preço fechado com uma taxa, que não significa nada.
            above_announced_range=(
                announced_max is not None and float(taxa) > announced_max
            ),
            announced_max=announced_max,
            currency=currency,
            is_hourly=True,
        )

    valor = amounts_by_tier.get(work_class.tier.value)
    if valor is None:
        valor, rotulo = default_amount, "Padrão"
    else:
        valor, rotulo = float(valor), work_class.label

    # Sem tabela para esta plataforma, o app NÃO CHUTA.
    #
    # É a mesma distinção do trabalho por hora: "não sei" e "não se aplica" são
    # coisas diferentes. Uma tabela em reais herdada por uma plataforma que
    # cobra em dólar não é um valor aproximado — é um número cinco vezes maior,
    # com o símbolo errado. Medido em 08/09/2026: um projeto anunciado a
    # US$ 100 recebia "US$ 1.500" de sugestão, que era o R$ 1.500 do explicativo.
    if valor <= 0:
        return BidDecision(
            amount=0.0,
            rule="Sem tabela",
            matched_terms=[],
            announced_max=announced_max,
            currency=currency,
            needs_review=True,
            review_reason=(
                f"Não há tabela de preços em {currency} configurada para "
                f"'{work_class.label}'. Configure nos Ajustes ou decida o valor "
                "manualmente — herdar a tabela de outra moeda daria um número "
                "com o símbolo trocado."
            ),
        )

    return BidDecision(
        amount=valor,
        rule=rotulo,
        matched_terms=list(work_class.tier_terms),
        above_announced_range=(announced_max is not None and valor > announced_max),
        announced_max=announced_max,
        currency=currency,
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
    # Vaga que não é de vídeo (só no Contra): o que o Lucas oferece ali.
    ServiceTier.NON_VIDEO: "motion design e vídeo",
}

#: As mesmas frases em inglês, para as plataformas com `proposal_language="en"`.
#:
#: Traduzidas para o vocabulário que o mercado americano usa, não ao pé da
#: letra: "explainer video" é o termo de busca real na Upwork, e "motion
#: graphics" é como o serviço se anuncia lá.
SERVICE_PHRASES_EN: dict[ServiceTier, str] = {
    ServiceTier.EXPLAINER: "animated explainer videos",
    ServiceTier.ANIMATED: "animation and motion graphics",
    ServiceTier.INSTITUTIONAL: "corporate and brand videos",
    ServiceTier.EDITING: "video editing",
    ServiceTier.PERSONAL: "video production",
    ServiceTier.UNKNOWN: "animated explainer videos",
    ServiceTier.NON_VIDEO: "motion design and video",
}
