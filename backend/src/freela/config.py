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
    # PERDA AUTOMÁTICA.
    #
    # O desfecho era 100% manual, e ninguém volta para marcar "Perdi" numa
    # proposta de dois meses atrás. O resultado é que elas ficavam em
    # `outcome = None` para sempre, e como a taxa de vitória é
    # `ganhas / (ganhas + perdidas)`, o denominador nunca crescia — a taxa
    # ficava otimista por omissão, não por mérito.
    #
    # Dois prazos porque são duas situações diferentes. Silêncio total é morte
    # anunciada; uma conversa em andamento merece prazo maior, e enterrá-la
    # junto com as ignoradas distorceria a taxa para o outro lado.
    # ------------------------------------------------------------------
    "auto_lost_enabled": True,
    #: O cliente nunca respondeu. Conta a partir do envio.
    "auto_lost_after_days": 21,
    #: Houve resposta. Conta a partir da ÚLTIMA resposta, não do envio.
    "auto_lost_after_days_replied": 45,
    # ==================================================================
    # CLASSIFICAÇÃO E RANKING
    #
    # O ranking anterior era uma soma ponderada em que o TIPO DE TRABALHO valia
    # 35 e as circunstâncias (orçamento, concorrência, frescor, cliente) valiam
    # 65 somadas. Um casamento recém-publicado, sem concorrência e com cliente
    # 5★ passava na frente de um explicativo de SaaS de 8 horas atrás. A
    # penalidade de commodity existia, mas mexia só nos 35 da afinidade.
    #
    # Agora a CLASSE do trabalho escolhe uma BANDA (piso e teto de score), e as
    # circunstâncias só decidem a posição dentro dela. Ver `services/scoring.py`.
    # ==================================================================

    # ------------------------------------------------------------------
    # Léxico da taxonomia: que TIPO de vídeo é.
    #
    # A hierarquia é a do Lucas: explicativo > animado > institucional > edição,
    # e "pessoal" no fundo. A detecção percorre nessa ordem e para na primeira
    # classe que casar — um "vídeo institucional animado" é um animado.
    #
    # Termos podados após checar contra leads reais, e a poda continua valendo:
    # "plataforma" casava em "plataformas de redes sociais" e "demo" dentro de
    # "demonstração de gameplay". Termo ambíguo gera falso positivo silencioso —
    # o pior tipo, porque sobe um lead ruim sem que ninguém perceba.
    # ------------------------------------------------------------------
    "taxonomy_terms": {
        # O trabalho ideal: explicar um produto de software para quem vai
        # vendê-lo. É o que paga melhor e o que ele quer fazer.
        "explicativo": [
            "saas",
            "b2b",
            "explicativo",
            "explainer",
            "demonstrativo",
            "demonstração do produto",
            "software",
            "sistema de gestão",
            # "aplicativo"/"app" ficam DE FORA, e a lição é antiga: casavam em
            # qualquer briefing que mencionasse um app de passagem, e uma
            # animação de 6 segundos virava um explicativo de R$ 1.500.
            "crm",
            "erp",
            "startup",
            "fintech",
            "onboarding",
            "whiteboard",
            "tutorial do produto",
            "como funciona",
        ],
        # Animação sem contexto de produto. Vale mais que institucional porque é
        # o ofício dele; a Workana etiqueta muita coisa assim, então estes
        # termos NÃO decidem sozinhos quando aparecem só nas skills.
        "animado": [
            "animação",
            "animado",
            "animation",
            "animated",
            "motion graphics",
            "motion design",
            "motion",
            "2d",
            "3d",
            "after effects",
            "personagem animado",
            "ilustração animada",
        ],
        "institucional": [
            "institucional",
            "corporativo",
            "vsl",
            "infográfico",
            "apresentação da empresa",
            "vídeo de vendas",
            "treinamento",
        ],
        # O que ele faz quando precisa de volume. Não é o trabalho premium.
        "edicao": [
            "edição",
            "editar",
            "reels",
            "tiktok",
            "shorts",
            "corte",
            "cortes",
            "legenda",
            "legendas",
            "captação",
            "videografia",
            "head talking",
            "narração",
            "locução",
            "podcast",
        ],
        # O fundo do ranking. Estes vetam tudo o mais, a menos que haja
        # evidência LEXICAL de empresa no mesmo texto — "vídeo para o evento da
        # nossa empresa" não pode afundar por causa da palavra "evento".
        #
        # "evento" ficou DE FORA de propósito: sozinho é ambíguo demais
        # (evento corporativo é institucional), e o eixo de público já resolve.
        "pessoal": [
            "casamento",
            "noivos",
            "noiva",
            "aniversário",
            "formatura",
            "festa",
            "convite animado",
            "anime",
            "animes",
            "mangá",
            "otaku",
            "tcc",
            "trabalho de faculdade",
            "monografia",
            "gameplay",
            "vlog",
            "homenagem",
            "memorial",
            "presente surpresa",
            "projeto pessoal",
        ],
    },
    # ------------------------------------------------------------------
    # Léxico do público: EMPRESA ou PESSOA FÍSICA.
    #
    # A Workana não expõe esse campo em lugar nenhum — nem na listagem, nem no
    # dossiê do cliente. É inferido do briefing. O lado com mais sinais vence;
    # sem sinal nenhum o resultado é "indefinido" e o lead cai numa banda
    # neutra. NÃO chutar aqui: a descrição da listagem vem truncada pela
    # Workana, então ausência de sinal quase sempre quer dizer "não li o
    # briefing inteiro", não "é pessoa física".
    # ------------------------------------------------------------------
    "taxonomy_business_terms": [
        "nossa empresa",
        "nosso produto",
        "nossa startup",
        "nossa plataforma",
        "nossa marca",
        "nossa agência",
        "nosso aplicativo",
        "nosso app",
        "nosso sistema",
        "nosso software",
        "nosso saas",
        "nosso serviço",
        "nossos serviços",
        "nossos clientes",
        "nosso time",
        "nossa equipe",
        "somos uma",
        "somos um",
        "nossa loja",
        "nossa clínica",
        "nossa escola",
        "ltda",
        "cnpj",
        "e-commerce",
        "ecommerce",
        "franquia",
        "escritório",
        "consultoria",
        "empresa",
    ],
    "taxonomy_person_terms": [
        "meu casamento",
        "nosso casamento",
        "meu aniversário",
        "minha formatura",
        "meu tcc",
        "meu canal",
        "meu perfil",
        "minha noiva",
        "meu noivo",
        "para mim",
        "projeto pessoal",
        "uso pessoal",
        "presente",
        "surpresa",
        "minha família",
        "meu amigo",
        "minha amiga",
    ],
    # O cenário ideal do Lucas: empresa lançando ou apresentando um produto.
    # Não muda a banda — empurra o lead para o topo DA banda dele.
    "taxonomy_launch_terms": [
        "lançamento",
        "lançar",
        "lançando",
        "novo produto",
        "apresentar o produto",
        "apresentar nosso",
        "estamos lançando",
        "vamos lançar",
        "captação de investimento",
        "investidores",
        "pitch",
    ],
    # ------------------------------------------------------------------
    # BANDAS DE SCORE: "tier:publico" -> [piso, teto].
    #
    # A classe do trabalho define o piso e o teto; frescor, concorrência,
    # cliente e orçamento só decidem a posição DENTRO da banda. É isso que faz
    # a hierarquia valer "independente das outras métricas".
    #
    # DUAS garantias são ABSOLUTAS, e é por elas que a tabela existe:
    #
    #   1. `explicativo:empresa` começa em 82, acima do TETO de todas as outras
    #      (o maior é 80). O trabalho ideal — explicativo animado para uma
    #      empresa lançando um SaaS — fica no topo mesmo velho, concorrido e mal
    #      pago. Foi o pedido literal: "a melhor métrica, independente das
    #      outras".
    #   2. `pessoal` termina em 18, abaixo do PISO de todas as outras (o menor é
    #      20). Casamento, anime e TCC não sobem por estarem fresquinhos.
    #
    # No MEIO da tabela as bandas se sobrepõem de propósito. "Empresa > pessoa"
    # e "animado > edição" não podem ser as duas absolutas ao mesmo tempo: um
    # ordenamento total das duas regras esmagaria as bandas do meio até elas
    # ficarem estreitas demais para as circunstâncias importarem. A regra que
    # vale: o TIPO domina dentro do mesmo público, o PÚBLICO domina dentro do
    # mesmo tipo, e nos cruzamentos as circunstâncias desempatam.
    # ------------------------------------------------------------------
    "score_bands": {
        "explicativo:empresa": [82, 100],
        "explicativo:indefinido": [66, 80],
        "explicativo:pessoa": [48, 62],
        "animado:empresa": [58, 74],
        "animado:indefinido": [46, 60],
        "animado:pessoa": [32, 44],
        "institucional:empresa": [50, 64],
        "institucional:indefinido": [38, 50],
        "institucional:pessoa": [26, 38],
        "edicao:empresa": [28, 42],
        "edicao:indefinido": [22, 34],
        "edicao:pessoa": [20, 26],
        "indefinido:empresa": [36, 48],
        "indefinido:indefinido": [26, 40],
        "indefinido:pessoa": [20, 30],
        # Casamento, anime, TCC, aniversário. O público não importa: o teto é o
        # mesmo, e é baixo. Continuam VISÍVEIS na lista — o score prioriza, não
        # barra —, só que no fundo e com selo no card.
        "pessoal:empresa": [0, 18],
        "pessoal:indefinido": [0, 18],
        "pessoal:pessoa": [0, 18],
    },
    # ------------------------------------------------------------------
    # Peso RELATIVO dos modificadores, dentro da banda.
    #
    # O orçamento é o menor de propósito: os clientes publicam o valor que a
    # plataforma sugere e não se prendem a ele. Numa banda de ~25 pontos, ele
    # vale ~2 pontos — entra, mas não reordena a lista.
    # ------------------------------------------------------------------
    "score_modifier_weights": {
        "frescor": 35,
        "concorrencia": 30,
        "cliente": 20,
        "orcamento": 15,
    },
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
    # VALOR DA PROPOSTA — por tier da taxonomia.
    #
    # O valor NÃO é um orçamento: é renegociado e reproposto antes de fechar
    # (o template do Lucas já avisa isso ao cliente). E NÃO é travado na faixa
    # anunciada: para explicativo animado ele propõe deliberadamente acima do
    # que o cliente publicou, porque clientes pedem barato demais nesse trabalho
    # e ele não compete por preço ali. Quem não pode pagar se auto-elimina.
    #
    # A ordem do PREÇO não é a do RANKING: institucional custa mais que animado,
    # embora animado ranqueie acima. O ranking mede o quanto ele quer o
    # trabalho; o preço mede a âncora de mercado daquele tipo de vídeo.
    #
    # ⚠️ OS VALORES ABAIXO SÃO UM PONTO DE PARTIDA, derivados do histórico
    #    (mediana R$ 300, p90 R$ 1.200). O Lucas precisa ajustá-los nos Ajustes
    #    com os números reais dele.
    # ------------------------------------------------------------------
    "bid_amounts_by_tier": {
        "explicativo": 1500.0,
        "institucional": 1200.0,
        "animado": 900.0,
        "edicao": 400.0,
        "pessoal": 400.0,
        "indefinido": 600.0,
    },
    #: Usado quando o tier não tem valor configurado.
    "bid_default_amount": 600.0,
    # Frescor: um lead perde metade do valor deste modificador a cada N horas.
    "score_freshness_halflife_hours": 6.0,
    # Concorrência: acima deste número de propostas, o modificador zera.
    "score_competition_saturation": 20,
}
