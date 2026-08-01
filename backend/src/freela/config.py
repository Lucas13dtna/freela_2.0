"""Caminhos e configuração do Freela Copilot 2.0.

O diretório de dados do 2.0 é SEPARADO do v1 (`Freela_Copilot`). O v1 continua
funcionando e seus dados nunca são modificados — a migração apenas os lê.
"""

from __future__ import annotations

import os
from pathlib import Path

APP_DIR_NAME = "Freela_Copilot_2"
LEGACY_APP_DIR_NAME = "Freela_Copilot"


def _appdata_root() -> Path:
    """Raiz do AppData/Roaming no Windows, com fallback para ~/.local/share."""
    appdata = os.environ.get("APPDATA")
    if appdata:
        return Path(appdata)
    return Path.home() / ".local" / "share"


DATA_DIR = _appdata_root() / APP_DIR_NAME
BROWSER_PROFILE_DIR = DATA_DIR / "browser_profile"
DB_PATH = DATA_DIR / "freela.db"
LOG_DIR = DATA_DIR / "logs"

#: Diretório de dados do v1. Apenas leitura — nunca escrever aqui.
LEGACY_DATA_DIR = _appdata_root() / LEGACY_APP_DIR_NAME

#: Onde ficam os YAMLs de seletores, versionados junto com o código.
SELECTORS_DIR = Path(__file__).parent / "platforms" / "selectors"


def ensure_dirs() -> None:
    for d in (DATA_DIR, BROWSER_PROFILE_DIR, LOG_DIR):
        d.mkdir(parents=True, exist_ok=True)


def database_url() -> str:
    return f"sqlite:///{DB_PATH}"


# --------------------------------------------------------------------------
# Defaults de settings. Gravados no banco na primeira execução; a partir daí a
# UI é a fonte da verdade. O app precisa funcionar do zero, sem nenhum arquivo
# de configuração pré-existente — foi essa suposição que quebrava o v1.
# --------------------------------------------------------------------------

DEFAULT_SETTINGS: dict[str, object] = {
    # ------------------------------------------------------------------
    # MoveSet Metrics — o app irmão que cuida de contrato fechado em diante.
    # A conversa é de mão única e OPCIONAL: sem estes dois valores, o app
    # funciona igual e os eventos só ficam esperando na fila do outbox.
    # ------------------------------------------------------------------
    "metrics_base_url": "http://127.0.0.1:8766",
    #: Gerada na Metrics (Ajustes → Integração). Segredo: nunca volta pela API.
    "metrics_api_key": "",

    # ------------------------------------------------------------------
    # A FILA. Um mecanismo só: VOCÊ enche, VOCÊ manda escoar.
    #
    # Já houve aqui um preenchimento automático por regra (`queue_autofill`) e um
    # escoamento automático (`queue_autodrain`), desligados por padrão. Saíram
    # inteiros: o Lucas decidiu congelar o app neste desenho, e código desligado
    # que finge estar vivo mente sobre o que o app faz.
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # RITMO DE ESCOAMENTO.
    #
    # A versão anterior mandava uma proposta a cada 30 segundos CRAVADOS, sem
    # teto e a qualquer hora — e a premissa escrita aqui era que "a Workana tem
    # pouquíssimo anti-bot". A plataforma passou a pedir captcha; a premissa
    # morreu.
    #
    # O intervalo agora é SORTEADO a cada envio. Isso importa mais que o valor
    # médio: uma periodicidade perfeita é assinatura de relógio, e nenhum
    # disfarce de navegador sobrevive a um evento a cada 30,00 segundos.
    # ------------------------------------------------------------------
    "queue_interval_min_seconds": 180,
    "queue_interval_max_seconds": 480,
    #: Teto diário de envios. 0 = SEM LIMITE — mas volume é sinal por si só,
    #: independente de qualquer disfarce; deixar sem teto foi parte do problema.
    "queue_max_per_day": 15,
    #: A cada N envios, uma pausa longa (15-40 min). É o café, o almoço, a
    #: reunião — o buraco que toda agenda real tem e nenhuma agenda de robô tem.
    "queue_long_pause_every": 5,
    #
    # Houve aqui uma janela de horário ("só envia entre 8h e 20h"). Saiu: o que
    # entra na fila é para ser enviado, e um freio que segura a fila até o dia
    # seguinte contraria a única promessa dela. Os freios que ficam são o
    # intervalo sorteado, a pausa longa e o teto diário.
    # As páginas da listagem são varridas EM PARALELO, uma aba por página — é o
    # que qualquer pessoa faz com Ctrl+clique, e não foi o que nos custou caro
    # (isso foi o `Sec-CH-UA: "HeadlessChrome"`, resolvido no navegador).
    #
    # O escalonamento é só para as abas não dispararem no mesmo milissegundo:
    # décimos de segundo, o tempo de um dedo entre um clique e o próximo. Custa
    # quase nada e evita a rajada perfeitamente simultânea.
    "search_stagger_min_seconds": 0.4,
    "search_stagger_max_seconds": 1.6,
    # Polling
    "polling_enabled": False,
    "polling_interval_minutes": 10,
    "notify_min_score": 75,
    # Busca: quantas páginas da listagem varrer por vez. Três páginas ≈ 60
    # projetos. Varridas EM PARALELO, uma aba por página (ver o escalonamento
    # acima).
    "search_pages": 3,
    # ------------------------------------------------------------------
    # Navegador.
    #
    # Não existe mais interruptor de headless. Medimos: em headless o Chrome
    # anunciava `Sec-CH-UA: "HeadlessChrome";v="149"` em toda requisição — o
    # disfarce entregava, a cada requisição, exatamente o que tentava esconder.
    # Agora é sempre o Chrome real e visível; este ajuste só decide se a janela
    # fica na sua frente ou num canto fora da tela. O fingerprint é o mesmo nos
    # dois casos. Ver browser.launch_kwargs.
    # ------------------------------------------------------------------
    "browser_offscreen": False,
    # IA (opcional — sem chave, o app cai no template estático)
    "ai_enabled": False,
    "ai_model": "claude-opus-4-8",
    "ai_monthly_budget_usd": 10.0,
    #: Chave da API da Anthropic. Também pode vir de ANTHROPIC_API_KEY no
    #: ambiente; a variável de ambiente tem prioridade. É um app local de um
    #: usuário só, então a chave vive no banco local — nunca sai da máquina.
    "ai_api_key": "",
    #: Contexto ESTÁVEL do Lucas — vai no prefixo cacheável do system prompt
    #: (prompt caching). Nada de datas ou dados voláteis aqui, senão o cache
    #: invalida a cada chamada. Editável nos Ajustes.
    "ai_profile": (
        "Você escreve propostas para o Lucas, um motion designer brasileiro "
        "especializado em VÍDEOS EXPLICATIVOS ANIMADOS para empresas de "
        "tecnologia (SaaS, B2B, startups, fintechs). Ele tem 4,9★ e 150+ "
        "projetos na Workana. Também faz vídeos institucionais, animação 2D/"
        "motion graphics e, quando precisa de volume, edição simples.\n"
        "Tom: profissional, direto e humano — nada de linguagem robótica ou "
        "genérica de template. Escreve na primeira pessoa, como o Lucas. "
        "Sempre em português do Brasil (para a Workana). Menciona que o valor "
        "é um ponto de partida e é ajustado conforme o escopo antes de fechar. "
        "Objetivo: uma proposta curta, específica ao briefing, que mostre que "
        "ele LEU o projeto — não um texto que qualquer um reconhece como colado."
    ),
    #: Orientações de ESCRITA para a redação da proposta — editáveis nos Ajustes.
    #: Separadas do perfil: aqui é COMO escrever a mensagem, caso a caso.
    "ai_draft_guidance": (
        "- O texto deve ser muito curto e objetivo, sempre orientado aos "
        "resultados que o vídeo vai gerar para o potencial cliente.\n"
        "- É válido mencionar que a proposta está acima da faixa anunciada, "
        "deixando claro que sou um freelancer de ticket médio/alto que entrega "
        "vídeos que geram resultados reais e mensuráveis."
    ),
    # Impostos: o Lucas não paga imposto — só a comissão da plataforma
    # (`platforms.fee_percent`). Fica em 0; é configurável caso um dia mude.
    "tax_percent": 0.0,
    # ------------------------------------------------------------------
    # Meta de receita: o controle que adapta a seletividade do app.
    #
    # A capacidade do Lucas não se mede em número de projetos — depende do TIPO
    # de trabalho. Vídeo explicativo animado de valor alto permite ser seletivo;
    # edição simples obriga a volume. Então o app olha quanto falta para a meta
    # do mês e decide sozinho o quanto abrir a rede.
    # ------------------------------------------------------------------
    # ------------------------------------------------------------------
    # Pesos do lead scoring (somam 100).
    #
    # Afinidade pesa mais que orçamento porque, na Workana, a FAIXA DE VALOR É
    # MAJORITARIAMENTE FICÇÃO — clientes anunciam "R$ 2.500-5.000" e querem pagar
    # R$ 100. O tipo de trabalho é sinal confiável; o valor anunciado não é.
    # ------------------------------------------------------------------
    "score_weight_affinity": 35,
    "score_weight_budget": 20,
    "score_weight_competition": 20,
    "score_weight_freshness": 15,
    "score_weight_client": 10,
    # ------------------------------------------------------------------
    # Afinidade: termos FORTES vs FRACOS.
    #
    # A lição dos dados reais: a Workana etiqueta quase todo projeto de vídeo com
    # "Animação / Motion Graphics / After Effects" — inclusive edição de gameplay.
    # Esses termos são FRACOS: aparecem em tudo e não discriminam.
    #
    # O que realmente separa o trabalho premium do Lucas são termos de NEGÓCIO —
    # SaaS, B2B, plataforma, CRM — e de FORMATO — explicativo, demonstrativo.
    # Estes valem muito, e valem tanto no título quanto na descrição.
    # ------------------------------------------------------------------
    # Podados após checar contra os leads reais: "plataforma" casava em
    # "plataformas de redes sociais" e "demo" dentro de "demonstração de
    # gameplay". Termos ambíguos geram falso positivo silencioso — o pior tipo,
    # porque sobem um lead ruim sem que ninguém perceba.
    "score_strong_terms": [
        "saas",
        "b2b",
        "explicativo",
        "explainer",
        "demonstrativo",
        "institucional",
        "software",
        "sistema",
        "aplicativo",
        "crm",
        "erp",
        "startup",
        "fintech",
        "onboarding",
        "vsl",
        "whiteboard",
        "infográfico",
        "motion graphics",
    ],
    "score_weak_terms": [
        "animação",
        "animado",
        "animation",
        "motion",
        "2d",
        "3d",
        "after effects",
        "vídeo animado",
    ],
    # O que ele faz quando precisa de volume, mas não é o trabalho premium.
    "score_commodity_terms": [
        "reels",
        "tiktok",
        "shorts",
        "corte",
        "cortes",
        "legenda",
        "gameplay",
        "captação",
        "videografia",
        "head talking",
        "narração",
        "locução",
        "casamento",
        "evento",
    ],
    # ------------------------------------------------------------------
    # Orçamento: só o PISO importa.
    #
    # O teto anunciado é inflado e não significa nada. O único sinal confiável é
    # que o projeto renderá, na prática, um pouco mais que METADE DO PISO da
    # faixa. "R$ 500 - 1.300" promete, de verdade, algo perto de R$ 275.
    # ------------------------------------------------------------------
    "budget_floor_ratio": 0.55,
    #: Abaixo disso, o trabalho não compensa.
    "min_acceptable_price": 250.0,
    # ------------------------------------------------------------------
    # VALOR DA PROPOSTA — tabela por tipo de serviço.
    #
    # O valor NÃO é um orçamento: é renegociado e reproposto antes de fechar
    # (o template do Lucas já avisa isso ao cliente). E NÃO é travado na faixa
    # anunciada: para explicativo animado ele propõe deliberadamente acima do
    # que o cliente publicou, porque clientes pedem barato demais nesse trabalho
    # e ele não compete por preço ali. Quem não pode pagar se auto-elimina.
    #
    # A PRIMEIRA regra que casar vence — por isso as premium vêm primeiro.
    #
    # ⚠️ OS VALORES ABAIXO SÃO UM PONTO DE PARTIDA, derivados do histórico
    #    (mediana R$ 300, p90 R$ 1.200). O Lucas precisa ajustá-los nos Ajustes
    #    com os números reais dele.
    # ------------------------------------------------------------------
    "bid_rules": [
        {
            "name": "Explicativo / SaaS / B2B",
            # "aplicativo" foi REMOVIDO: casava em qualquer briefing que
            # mencionasse um app de passagem, e uma animação de 6 segundos
            # virava um explicativo de R$ 1.500.
            "match_any": [
                "saas",
                "b2b",
                "explicativo",
                "explainer",
                "demonstrativo",
                "software",
                "sistema de gestão",
                "crm",
                "erp",
                "startup",
                "fintech",
                "onboarding",
                "whiteboard",
            ],
            "amount": 1500.0,
        },
        {
            "name": "Institucional / VSL",
            "match_any": ["institucional", "vsl", "infográfico"],
            "amount": 1200.0,
        },
        {
            "name": "Animação 2D / 3D / Motion",
            "match_any": [
                "animação",
                "animado",
                "motion graphics",
                "motion",
                "2d",
                "3d",
                "after effects",
            ],
            "amount": 900.0,
        },
        {
            "name": "Edição simples / Reels / Cortes",
            "match_any": [
                "reels",
                "tiktok",
                "shorts",
                "corte",
                "cortes",
                "legenda",
                "gameplay",
                "captação",
                "videografia",
                "head talking",
                "edição",
            ],
            "amount": 400.0,
        },
    ],
    #: Usado quando nenhuma regra casa.
    "bid_default_amount": 600.0,
    # Frescor: um lead perde metade do valor deste componente a cada N horas.
    "score_freshness_halflife_hours": 6.0,
    # Concorrência: acima deste número de propostas, o componente zera.
    "score_competition_saturation": 20,
}
