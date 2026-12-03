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
    #: Teto de CONNECTS por dia. 0 = sem limite, e é o valor global de propósito:
    #: só existe onde a proposta custa. Na Workana a conexão é barata e sem teto,
    #: e `connects_spent` é gravado como 1 fixo — somá-la a qualquer coisa daria
    #: um número sem significado. A Upwork recebe um valor de verdade por
    #: `platform_settings`.
    #:
    #: Não é redundante com `queue_max_per_day`: o custo VARIA por vaga (9 na que
    #: medimos; a Upwork cobra de 2 a 16 conforme o orçamento do projeto), então
    #: um teto de propostas não é um teto de caixa. "2 propostas por dia" pode
    #: ser 8 ou 32 connects, e o saldo medido era 32.
    "connects_budget_per_day": 0,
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
    #: 15 min, e não 10, por causa de um achado do reconhecimento da Upwork
    #: (06/09/2026): a posição na lista do cliente é decidida por um LEILÃO de
    #: Connects, não pela ordem de chegada. Correr por segundos não compra nada
    #: e ainda entrega o padrão de "superhuman velocity" que a plataforma bane.
    "polling_interval_minutes": 15,
    #: Quantas páginas o POLL varre. Uma, e não as três da busca manual: poll é
    #: frescor, não cobertura — a página 1 por recência já traz tudo o que
    #: apareceu desde o ciclo anterior, e cada página a mais é tempo segurando
    #: o lock do navegador.
    "poll_pages": 1,
    #: Pausa noturna do POLL, em horas (0-23). `None` = varre o dia todo.
    #: Existe para a Upwork: "spending Connects at all hours without a break" é
    #: gatilho documentado de revisão manual. A fila de ENVIO segue sem janela —
    #: aquela saiu a seu pedido, e o motivo continua valendo.
    "poll_hour_start": None,
    "poll_hour_end": None,
    #: Quanto tempo um lead intocado sobrevive sem reaparecer numa varredura.
    #: Só vale no modo poll; a busca manual continua descartando na hora.
    "lead_ttl_hours": 6,
    "notify_min_score": 75,
    #: Aviso no CELULAR, pelo Telegram: o mesmo aviso de "projetos novos" da
    #: notificação do Windows, para quando você não está na frente do PC. Sai
    #: do backend, no mesmo ponto e com o mesmo critério (`notify_min_score`).
    #: O token é do bot que VOCÊ cria no @BotFather — segredo, como a chave da
    #: API. O chat_id é descoberto sozinho no "Conectar e testar" (você manda
    #: /start para o bot e o backend lê quem falou com ele).
    "telegram_enabled": False,
    "telegram_bot_token": "",
    "telegram_chat_id": "",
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
    # Agora é sempre o Chrome real; este ajuste só decide se a janela aparece ou
    # fica transparente, fora da barra de tarefas. O fingerprint é o mesmo nos
    # dois casos, e a troca vale na hora. Ver browser.launch_kwargs.
    # ------------------------------------------------------------------
    "browser_offscreen": False,
    # IA (opcional — sem chave, o app cai no template estático)
    "ai_enabled": False,
    "ai_model": "claude-sonnet-5-5",
    #: Sem efeito desde 02/12/2026: o plano do Claude é o único caminho da IA
    #: (não há mais fallback para a API paga). Ver services.ai.
    "ai_use_plan": True,
    #: Caminho do executável `claude`, se não estiver no PATH nem num dos
    #: lugares de sempre (extensão do VS Code, ~/.local/bin, npm). Vazio = achar.
    "ai_claude_cli": "",
    #: Sem uso desde 02/12/2026: a IA sai só pelo plano. Fica no catálogo para
    #: que uma chave já salva continue redigida nas respostas da API local.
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
    #: Tamanho MÁXIMO da proposta redigida pela IA, em caracteres (0 = sem
    #: limite). Um número, e não uma frase nas orientações: escrito no meio do
    #: texto livre, "no máximo 700 caracteres" era ignorado (medido em
    #: 02/10/2026: propostas de 750 a 1.150). Vai como a ÚLTIMA instrução do
    #: prompt, e o diálogo conta os caracteres contra ele.
    "ai_draft_max_chars": 700,
    #: O IDIOMA da proposta, por plataforma. Governa três coisas de uma vez: qual
    #: template é escolhido, em que língua sai a frase de `%service`, e a
    #: instrução de idioma que vai no prompt da IA.
    #:
    #: Um ajuste só, e não três, porque as três decisões são a MESMA decisão —
    #: separá-las permitiria um template em inglês com a frase de serviço em
    #: português, que é pior do que qualquer uma das duas escolhas puras.
    #:
    #: Global "pt" e override "en" na Upwork: um cliente americano recebendo uma
    #: proposta em português não lê a proposta.
    "proposal_language": "pt",
    #: As opções do "How long will this project take?" da Upwork.
    #:
    #: Isto é uma SEMENTE, não uma verdade: são as durações padrão da Upwork,
    #: escritas de memória, e este projeto já pagou caro por seletor escrito de
    #: memória (a primeira versão do `upwork.yaml` acertou 2 de 11). A diferença
    #: é que aqui o erro se corrige sozinho — o "Conferir no site" ABRE o
    #: dropdown, lê o que está lá e sobrescreve esta lista.
    #:
    #: Existe para o dropdown da tela não nascer vazio: um campo de texto livre
    #: exigia que você digitasse a string exata, e digitar errado deixava o
    #: campo em branco no formulário.
    #: O SEU perfil na Upwork — é de lá que os portfólios são lidos.
    #:
    #: A alternativa era abrir o formulário de proposta de um projeto qualquer,
    #: como se faz na Workana (onde os portfólios SÓ existem lá dentro). Não
    #: serve aqui por dois motivos, e o segundo foi medido em 09/09/2026: a
    #: Upwork RECUSA abrir o formulário quando o saldo não cobre a vaga e mostra
    #: um modal "Buy Connects" no lugar — então a sincronização dependia de ter
    #: connects para uma operação que não gasta nenhum.
    #:
    #: Não dá para descobrir sozinho: nenhuma listagem tem link para o próprio
    #: perfil (conferido nas três capturas), ele fica atrás do menu da conta.
    #: Este valor veio da captura do próprio Lucas; se a conta mudar, é editar.
    "upwork_profile_url": "https://www.upwork.com/freelancers/~01277716d0d4c4f9ca",
    #: As frequências do "Schedule a rate increase", das vagas por hora.
    #:
    #: Ninguém escolhe entre elas: desde 09/09/2026 o app sempre recusa o
    #: aumento programado, marcando "Never". Esta lista é DIAGNÓSTICO — o rótulo
    #: da recusa nunca apareceu em captura nenhuma (as opções são um componente
    #: Vue e só existem com o dropdown aberto), então `sri_never_texts` no
    #: `upwork.yaml` é uma lista de candidatos, e o dia em que nenhum casar esta
    #: aqui é o que diz qual é o rótulo certo, sem precisar capturar de novo.
    #:
    #: VAZIA de propósito, ao contrário das durações: inventar rótulos seria
    #: repetir o erro que o `upwork.yaml` já cometeu.
    "upwork_rate_increase_every_options": [],
    "upwork_duration_options": [
        "Less than 1 month",
        "1 to 3 months",
        "3 to 6 months",
        "More than 6 months",
    ],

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
        # Não é trabalho de vídeo (logo, site, UI, copy). Só existe nas
        # plataformas com o portão de vídeo ligado (`PLATFORMS_REQUIRE_VIDEO`):
        # o Contra lista de tudo, e isso vai para o FIM, abaixo até da edição.
        "nao_video:empresa": [0, 8],
        "nao_video:indefinido": [0, 8],
        "nao_video:pessoa": [0, 8],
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
        # Só no Contra, onde a candidatura nem leva valor.
        "nao_video": 600.0,
    },
    #: Usado quando o tier não tem valor configurado.
    "bid_default_amount": 600.0,
    # ------------------------------------------------------------------
    # VALOR POR HORA — por tier, para projetos cotados por hora.
    #
    # Antes, projeto por hora sempre caía em revisão manual: propor um valor
    # FECHADO num trabalho cobrado por hora é um erro categórico. Isso continua
    # certo; o que faltava era responder a pergunta CERTA ("quanto vale a minha
    # hora neste tipo de trabalho?") em vez de se recusar a responder a errada.
    #
    # Vazio para a Workana de propósito: sem taxa configurada, o comportamento
    # é o de sempre (revisão manual), então nada muda até o Lucas preencher.
    # A Upwork recebe a versão em USD via `platform_settings`.
    # ------------------------------------------------------------------
    "hourly_rates_by_tier": {},
    # Frescor: um lead perde metade do valor deste modificador a cada N horas.
    "score_freshness_halflife_hours": 6.0,
    # Concorrência: acima deste número de propostas, o modificador zera.
    "score_competition_saturation": 20,
    #: Pontos descontados do total quando a concorrência satura. ZERO no global
    #: (a Workana pontua como sempre); a Upwork recebe um valor de verdade, por
    #: `platform_settings`. É o único fator que atravessa a banda da classe —
    #: ver `ScoreConfig.competition_penalty`.
    "score_competition_penalty": 0.0,
    #: Pontos descontados do total quando a vaga envelhece: nada até
    #: `score_age_grace_days`, cheio a partir de `score_age_full_days`, linear
    #: entre os dois. ZERO no global; o Contra, que mostra vagas de semanas,
    #: recebe um valor por `platform_settings` — ver `ScoreConfig.age_penalty`.
    "score_age_penalty": 0.0,
    "score_age_grace_days": 3.0,
    "score_age_full_days": 21.0,
    # ------------------------------------------------------------------
    # Ajustes que valem DIFERENTE por plataforma: {"upwork": {"chave": v}}.
    #
    # UMA chave, e não um prefixo por ajuste (`upwork_queue_max_per_day`).
    # `PATCH /settings` valida contra este dicionário, então com prefixos cada
    # plataforma nova multiplicaria as chaves — e `bid_amounts_by_tier` sozinho
    # já tem seis. Aninhado, é uma chave nova para sempre.
    #
    # E a migração é ZERO: nada na tabela `settings` é tocado. Os globais que já
    # estão lá continuam sendo os valores efetivos da Workana, byte a byte,
    # porque ela simplesmente não tem override. O global não é "o valor da
    # Workana" — é o default de quem não sobrescreveu.
    "platform_settings": {},
}

#: As chaves que aceitam override por plataforma. Fora desta lista o valor é
#: global, e é de propósito: não faz sentido ter uma chave da API da Anthropic
#: por plataforma.
#:
#: Só entram aqui chaves que EXISTEM em DEFAULT_SETTINGS — `test_platform_settings`
#: trava isso. Uma chave sobrescrevível que não existe teria fallback para
#: `None` e ninguém perceberia até o valor faltar em produção.
def _com_ingles() -> None:
    """Funde o léxico EN nos defaults, uma vez, no import.

    Feito em código e não à mão nas listas porque as duas metades têm origens
    diferentes: a portuguesa veio do histórico do Lucas na Workana, a inglesa da
    Upwork. Mantê-las separadas na fonte deixa claro o que é de onde — e a
    migração do banco reaproveita exatamente as mesmas listas, em vez de repetir
    os termos num segundo lugar que vai divergir.
    """
    termos = DEFAULT_SETTINGS["taxonomy_terms"]
    for tier, extras in TAXONOMY_TERMS_EN.items():
        existentes = termos.setdefault(tier, [])
        existentes.extend(t for t in extras if t not in existentes)

    for chave, extras in (
        ("taxonomy_business_terms", TAXONOMY_BUSINESS_TERMS_EN),
        ("taxonomy_person_terms", TAXONOMY_PERSON_TERMS_EN),
        ("taxonomy_launch_terms", TAXONOMY_LAUNCH_TERMS_EN),
    ):
        atual = DEFAULT_SETTINGS[chave]
        atual.extend(t for t in extras if t not in atual)


#: Termos em INGLÊS, para a Upwork. Entram nas MESMAS listas do português.
#:
#: Um sistema paralelo seria pior: `classify_work` percorre `TIER_ORDER` e para
#: no primeiro tier que casa, então dois léxicos independentes dariam duas
#: classificações do mesmo texto — que é exatamente o problema que a taxonomia
#: unificada veio resolver (ver o cabeçalho de `services/pricing.py`).
#:
#: A regra de poda vale igual, e é o que separa isto de uma lista de palavras:
#: termo que casa em qualquer briefing não entra. Fora ficaram `video` (casa
#: tudo), `app` e `demo` (a lição do "aplicativo" no v1: uma animação de 6
#: segundos virava explicativo de R$ 1.500), `walkthrough` sozinho (casa
#: gameplay), `clips` e `anniversary` sozinho (casa aniversário de empresa, que
#: é institucional, não pessoal).
TAXONOMY_TERMS_EN: dict[str, list[str]] = {
    "explicativo": [
        "product demo",
        "product walkthrough",
        "platform demo",
        "how it works",
        "screencast",
        "tech explainer",
        "animated explainer",
        "live action explainer",
        "product tour",
    ],
    "animado": [
        "2d animation",
        "3d animation",
        "character animation",
        "kinetic typography",
        "lottie",
        "rigging",
        "storyboard",
        "motion comic",
    ],
    "institucional": [
        "corporate",
        "company profile",
        "sales video",
        "brand video",
        "testimonial",
        "training",
        "infographic",
    ],
    "edicao": [
        "editing",
        "editor",
        "short form",
        "short-form",
        "subtitles",
        "captions",
        "color grading",
        "b-roll",
        "footage",
        "talking head",
        "voice over",
        "voiceover",
        "youtube",
        "ad creative",
        "paid social",
        "ugc",
    ],
    "pessoal": [
        "wedding",
        "birthday",
        "graduation",
        "save the date",
        "tribute",
        "baby shower",
        "manga",
        "fan edit",
        "personal project",
    ],
}

#: Público EMPRESA, em inglês.
TAXONOMY_BUSINESS_TERMS_EN: list[str] = [
    "our company", "our product", "our brand", "our platform", "our startup",
    "our team", "our clients", "our agency", "our software", "our saas",
    "our service", "our services", "our business", "our store",
    "we are a", "we are an", "we're a", "we're an",
    "inc", "llc", "ltd",
]

#: Público PESSOA, em inglês.
TAXONOMY_PERSON_TERMS_EN: list[str] = [
    "my wedding", "our wedding", "my birthday", "my graduation", "my channel",
    "my profile", "for me", "personal use", "personal project", "my family",
    "my friend", "a gift for", "surprise for",
]

#: Sinal de LANÇAMENTO, em inglês.
TAXONOMY_LAUNCH_TERMS_EN: list[str] = [
    "launch", "launching", "product launch", "new product",
    "we are launching", "we're launching", "go to market", "go-to-market",
    "investors", "fundraising", "seed round",
]


_com_ingles()


# ---------------------------------------------------------------------------
# Os textos EM INGLÊS da Upwork.
#
# Não são tradução dos de português, e a diferença é de mercado, não de idioma:
# "150+ projetos na Workana" não significa nada para um cliente americano, e a
# Upwork já mostra o perfil dele lá — repetir o número seria redundante.
#
# São SEMENTES, não ajustes: `_migrate_textos_em_ingles` os copia para
# `platform_settings["upwork"]`, e a partir daí quem manda é o banco, editável
# na mesma tela que os de português. Fora de `DEFAULT_SETTINGS` de propósito —
# lá dentro virariam duas chaves globais que ninguém lê.
# ---------------------------------------------------------------------------

UPWORK_AI_PROFILE_EN = (
    "You write proposals for Lucas, a Brazilian motion designer who "
    "specializes in ANIMATED EXPLAINER VIDEOS for technology companies "
    "(SaaS, B2B, startups, fintech). He also does corporate/brand videos, "
    "2D animation and motion graphics, and straightforward editing when the "
    "job is about volume.\n"
    "Tone: professional, direct and human — never robotic or template-like. "
    "Write in the first person, as Lucas. Always in natural American English. "
    "Mention that the quoted price is a starting point and gets adjusted with "
    "the final scope. Goal: a short proposal, specific to this brief, that "
    "shows he actually READ the project — not something anyone would recognize "
    "as pasted."
)

UPWORK_AI_DRAFT_GUIDANCE_EN = (
    "- Keep it very short and concrete, always framed around the results the "
    "video will produce for the client.\n"
    "- It is fine to note that the quote sits above the posted range, making "
    "clear he is a mid/high-ticket freelancer who delivers video that drives "
    "measurable results.\n"
    "- Open with something specific from THIS brief. Never open with \"I am the "
    "perfect fit\" or any variation of it: on Upwork the client sees the first "
    "two lines in a list of proposals, and a generic opening is where most of "
    "them stop reading."
)

#: O corpo do template em inglês da Upwork. Mesmos marcadores do de português
#: (`%client`, `%service`) — é o mesmo mecanismo, só que na outra língua.
UPWORK_TEMPLATE_EN = (
    "Hi %client,\n\n"
    "I read your brief and this is exactly the kind of project I work on — I "
    "produce %service for tech companies.\n\n"
    "Happy to walk you through how I'd approach it. The price below is a "
    "starting point and we can adjust it once the scope is settled.\n\n"
    "Lucas"
)


# ---------------------------------------------------------------------------
# Contra — sementes, pelo mesmo mecanismo da Upwork (`_migrate_contra`).
#
# A diferença que manda: a candidatura do Contra NÃO TEM VALOR. É só a
# mensagem (até 1500 caracteres), o link de calendário e até 3 projetos —
# capturado em 24/09/2026. Um texto que diga "o preço abaixo é um ponto de
# partida" aponta para um preço que o cliente nunca vê.
# ---------------------------------------------------------------------------

#: Plataformas cuja candidatura não leva valor. A IA não fala de preço nelas.
PLATFORMS_WITHOUT_BID_AMOUNT: frozenset[str] = frozenset({"contra"})

#: Plataformas cujas vagas PRECISAM provar que são de vídeo antes de entrar no
#: ranking por tipo.
#:
#: A Workana e a Upwork chegam já filtradas por categoria/busca de vídeo, e o
#: léxico de tipos foi escrito sob essa premissa: lá "saas" e "b2b" significam
#: "vídeo para uma SaaS". O Contra lista de TUDO — logo, site, UI, copy —, e a
#: mesma premissa punha "Brand Identity Designer for SaaS" a 74 e um redator
#: de artigo B2B a 93, acima de qualquer editor de vídeo (medido nas 147 vagas
#: reais em 01/10/2026). Ordem pedida pelo Lucas: explicativo animado de
#: produto, depois vídeo em geral, e o que não é vídeo por último.
PLATFORMS_REQUIRE_VIDEO: frozenset[str] = frozenset({"contra"})

#: Termos que provam vídeo no TÍTULO. Sem `editor`/`edit` soltos: "Content
#: Editor" é texto. A edição de vídeo entra pelo papel ou por "video editor".
VIDEO_TITLE_TERMS: tuple[str, ...] = (
    "video", "videos", "vídeo", "vídeos", "video editor", "video editing",
    "animation", "animated", "animator", "animação", "animado", "animada",
    "motion", "explainer", "explicativo", "reel", "reels", "tiktok", "youtube",
    "videographer", "after effects", "premiere", "ugc", "short-form",
    "short form", "film", "trailer", "sizzle", "lottie",
)

#: O PAPEL PRINCIPAL da vaga (o primeiro que o Contra lista) que prova vídeo.
#: Só o primeiro: o Contra enche a lista de papéis acessórios, e um "Brand
#: Designer" com "Motion Designer" em segundo lugar é trabalho de marca.
VIDEO_ROLE_TERMS: tuple[str, ...] = (
    "video editor", "video producer", "videographer", "motion designer",
    "motion graphics", "animator", "video", "explainer",
)

#: Limite do editor de mensagem, por plataforma. O Contra corta no limite, e
#: uma candidatura truncada no meio de uma frase é pior que uma curta.
PROPOSAL_MAX_CHARS: dict[str, int] = {"contra": 1500}

CONTRA_AI_PROFILE_EN = (
    "You write job applications for Lucas, a Brazilian motion designer who "
    "specializes in ANIMATED EXPLAINER VIDEOS for technology companies "
    "(SaaS, B2B, startups, fintech). He also does corporate/brand videos, "
    "2D animation and motion graphics, and straightforward editing when the "
    "job is about volume.\n"
    "Tone: professional, direct and human — never robotic or template-like. "
    "Write in the first person, as Lucas. Always in natural American English. "
    "Goal: a short application, specific to this brief, that shows he actually "
    "READ the project — not something anyone would recognize as pasted."
)

CONTRA_AI_DRAFT_GUIDANCE_EN = (
    "- Keep it short and concrete, framed around the results the video will "
    "produce for the client.\n"
    "- Do NOT mention price, rates or budget: a Contra application carries no "
    "price, and the conversation about value happens after the client replies.\n"
    "- Open with something specific from THIS brief. Never open with \"I am the "
    "perfect fit\" or any variation of it."
)

#: Sem a frase do preço, que o template da Upwork tem: aqui não há preço.
CONTRA_TEMPLATE_EN = (
    "Hi %client,\n\n"
    "I read your brief and this is exactly the kind of project I work on — I "
    "produce %service for tech companies.\n\n"
    "Happy to walk you through how I'd approach it — I've linked a few "
    "projects close to what you described.\n\n"
    "Lucas"
)


PLATFORM_OVERRIDABLE: frozenset[str] = frozenset(
    {
        # Ritmo da fila: a Upwork precisa ser mais lenta e ter teto menor.
        "queue_interval_min_seconds",
        "queue_interval_max_seconds",
        "queue_max_per_day",
        "queue_long_pause_every",
        "connects_budget_per_day",
        # Preço: moedas diferentes, âncoras de mercado diferentes.
        "bid_amounts_by_tier",
        "bid_default_amount",
        "hourly_rates_by_tier",
        "min_acceptable_price",
        # Busca e polling.
        "search_pages",
        "polling_enabled",
        "polling_interval_minutes",
        "poll_pages",
        "poll_hour_start",
        "poll_hour_end",
        "lead_ttl_hours",
        "notify_min_score",
        # A IA escreve em português na Workana e em inglês na Upwork — são
        # textos diferentes, não traduções um do outro.
        "ai_profile",
        "ai_draft_guidance",
        "ai_draft_max_chars",
        "proposal_language",
        # Concorrência: onde a proposta CUSTA, o número de candidatos pesa
        # muito mais. Na Workana a conexão é barata; na Upwork são 9 connects.
        "score_modifier_weights",
        "score_competition_saturation",
        "score_competition_penalty",
        "score_age_penalty",
        "score_age_grace_days",
        "score_age_full_days",
    }
)


#: Chaves que NÃO herdam o global: ausência de override significa desligado.
#:
#: Hoje é uma só — o interruptor que faz o app agir sozinho. Para ele, herdar é
#: sempre errado, e o motivo é que "o padrão de todas as plataformas" não é uma
#: ideia que exista aqui: ligar a busca automática é uma decisão sobre um site
#: específico — o ritmo dele, o risco de banimento dele, o custo de errar nele.
#:
#: Medido em 08/09/2026: ligar a busca automática na aba da Workana gravava na
#: chave GLOBAL, e ela passava a valer também na Upwork, que não tinha override
#: e portanto herdava — abrindo uma janela do Chrome que ninguém pediu.
#:
#: Continua sendo um conjunto, e não um `if` num lugar só, porque o segundo
#: interruptor é questão de tempo e o erro que ele causaria é silencioso.
#:
#: A regra vale só para o interruptor. Os portões numéricos ao redor dele
#: (`polling_interval_minutes`, `notify_min_score`) continuam herdando, porque
#: só são lidos depois que ele já está ligado — herdar um intervalo não faz o
#: app agir, só descreve como ele agiria.
PLATFORM_EXCLUSIVE: frozenset[str] = frozenset(
    {
        "polling_enabled",
    }
)
