"""Utilidades de parsing compartilhadas entre plataformas.

Aqui moram as correções de bugs concretos do v1:

- `strip_suffix` existe porque o v1 usava `str.strip('... Ver mais detalhes')`,
  que NÃO remove esse sufixo — remove qualquer caractere daquele conjunto das
  duas pontas, corroendo o texto (uma descrição terminada em "vídeo
  institucional" perdia letras).
- `parse_money` / `parse_bids` / `parse_relative_date` transformam os textos
  crus em números e datas. O v1 guardava tudo como string e por isso não
  conseguia comparar orçamentos nem ordenar por frescor.
"""

from __future__ import annotations

import re
import unicodedata
from datetime import datetime, timedelta

#: Um "numero de dinheiro": digitos com separadores de milhar/decimal no meio,
#: terminando em digito. A virgula precisa estar na classe por causa do formato
#: americano: sem ela, "$3,000" casava so "3,00" (pelo grupo decimal opcional)
#: mais um "0" solto, e a faixa virava (0.0, 3.0) -- um projeto de tres mil
#: dolares lido como "de zero a tres".
_MONEY_RE = re.compile(r"(\d[\d.,\s]*\d|\d)")
_INT_RE = re.compile(r"\d+")

_UNIT_TO_DELTA = {
    "segundo": "seconds",
    "minuto": "minutes",
    "hora": "hours",
    "dia": "days",
    "semana": "weeks",
    "mes": "months",
    "mês": "months",
    "ano": "years",
    "second": "seconds",
    "minute": "minutes",
    "hour": "hours",
    "day": "days",
    "week": "weeks",
    "month": "months",
    "year": "years",
}


def clean(text: str | None) -> str:
    """Normaliza espaços em branco."""
    if not text:
        return ""
    return re.sub(r"\s+", " ", text).strip()


def fold(text: str | None) -> str:
    """Minúsculas e sem acento, para comparação de texto tolerante.

    Existe por causa da detecção de desafio: a mensagem de bloqueio vem em
    português, inglês ou espanhol, com ou sem acento, e casar "Verifique que você
    é humano" contra um literal acentuado falharia no primeiro "Verifique que
    voce e humano" que o site resolvesse mandar.
    """
    if not text:
        return ""
    sem_acento = unicodedata.normalize("NFKD", text)
    sem_acento = "".join(c for c in sem_acento if not unicodedata.combining(c))
    return clean(sem_acento).lower()


def strip_suffix(text: str, suffix: str) -> str:
    """Remove um sufixo de verdade.

    O v1 fazia `text.strip('... Ver mais detalhes')`, que trata o argumento como
    um CONJUNTO DE CARACTERES, não como sufixo. Esta função faz o que aquele
    código pretendia fazer.
    """
    text = text.strip()
    if suffix and text.endswith(suffix):
        return text[: -len(suffix)].strip()
    return text


def strip_prefix(text: str, prefix: str) -> str:
    """Remove um prefixo de verdade. Irmã de `strip_suffix`, e pelo mesmo motivo.

    `text.lstrip("Save job ")` trataria o argumento como CONJUNTO DE CARACTERES
    e comeria qualquer "S", "a", "v", "e", "j", "o", "b" ou espaço do começo —
    "Save job Video editor" viraria "ideo editor". Esta faz o que aquele código
    pretenderia fazer.
    """
    text = text.strip()
    if prefix and text.startswith(prefix):
        return text[len(prefix):].strip()
    return text


#: Milhar brasileiro SEM decimais: "2.500", "1.300", "10.000".
_BR_THOUSANDS_RE = re.compile(r"^\d{1,3}(\.\d{3})+$")

#: Simbolo -> codigo ISO. A ordem IMPORTA: "R$" contem "$", entao precisa ser
#: testado antes, senao todo valor da Workana viraria dolar.
_CURRENCY_SYMBOLS: tuple[tuple[str, str], ...] = (
    ("r$", "BRL"),
    ("brl", "BRL"),
    ("us$", "USD"),
    ("usd", "USD"),
    ("$", "USD"),
    ("eur", "EUR"),
    ("€", "EUR"),
)

#: Quando o texto nao diz a moeda. BRL porque a Workana veio primeiro e todo
#: dado ja gravado e dela -- mudar este default reinterpretaria o passado.
DEFAULT_CURRENCY = "BRL"


def parse_currency(text: str) -> str:
    """Descobre a moeda pelo simbolo. 'R$ 250' -> BRL, '$3,000' -> USD.

    Existe porque o mesmo texto "1,500" vale mil e quinhentos em dolar e um e
    meio em real: sem saber a moeda, nao da para converter numero nenhum.
    """
    baixo = clean(text).lower()
    for simbolo, codigo in _CURRENCY_SYMBOLS:
        if simbolo in baixo:
            return codigo
    return DEFAULT_CURRENCY


def _to_float(raw: str, currency: str = DEFAULT_CURRENCY) -> float | None:
    """Converte texto de dinheiro em float, respeitando o formato da MOEDA.

    Os dois formatos são espelhos um do outro, e é isso que torna o erro
    silencioso: em real o ponto é milhar e a vírgula é decimal; em dólar é o
    contrário. O mesmo "1,500" vale mil e quinhentos numa moeda e um e meio na
    outra, e as duas leituras são números plausíveis.

    O caso brasileiro que morde: a Workana escreve faixas SEM centavos —
    "R$ 2.500 - 5.000". Um `float("2.500")` ingênuo devolve 2.5, e a faixa
    "R$ 500 - 1.300" vira (1.3, 500.0), com mínimo e máximo TROCADOS.

    O caso americano é o mesmo erro invertido, e foi medido na Upwork em
    06/09/2026: "$3,000" devolvia a faixa (0.0, 3.0) — um projeto de três mil
    dólares lido como "de zero a três", com PISO ZERADO, o que além do valor
    errado envenena `expected_floor` e `score_budget`.
    """
    raw = raw.strip().replace(" ", "")
    if not raw:
        return None

    if currency == "BRL":
        if "," in raw:
            # "1.500,00" -> ponto é milhar, vírgula é decimal.
            raw = raw.replace(".", "").replace(",", ".")
        elif _BR_THOUSANDS_RE.match(raw):
            # "2.500" -> dois mil e quinhentos, não dois e meio.
            raw = raw.replace(".", "")
    else:
        # Formato anglo: vírgula é SEMPRE milhar, ponto é decimal.
        # "3,000" -> 3000 ; "1,500.50" -> 1500.5
        raw = raw.replace(",", "")

    try:
        return float(raw)
    except ValueError:
        return None


#: A Workana também publica projetos com valor POR HORA ("Menos de R$ 80 / hora").
#: Tratar isso como orçamento de projeto é um erro grave: uma proposta de valor
#: fechado num trabalho cobrado por hora não faz sentido nenhum.
_HOURLY_RE = re.compile(r"(/\s*h(ora|our|r)\b|por\s+hora|per\s+hour)", re.I)


def is_hourly(text: str) -> bool:
    return bool(_HOURLY_RE.search(clean(text)))


def parse_money(
    text: str, currency: str | None = None
) -> tuple[float | None, float | None]:
    """Extrai (mínimo, máximo) de um texto de orçamento.

    Workana:
        "R$ 250,00 - R$ 500,00"  -> (250.0, 500.0)
        "Menos de R$ 250,00"     -> (None, 250.0)
        "Mais de R$ 5.000,00"    -> (5000.0, None)
        "R$ 800,00"              -> (800.0, 800.0)
    Upwork:
        "$3,000"                 -> (3000.0, 3000.0)
        "$10"                    -> (10.0, 10.0)

    `currency=None` DETECTA pelo símbolo, e é por isso que nenhuma das dezenas
    de chamadas existentes precisou mudar: um texto da Workana traz "R$" e
    continua sendo lido como antes, byte a byte.
    """
    text = clean(text)
    if not text:
        return None, None

    currency = currency or parse_currency(text)
    values = [
        v for v in (_to_float(m, currency) for m in _MONEY_RE.findall(text))
        if v is not None
    ]
    if not values:
        return None, None

    lowered = text.lower()
    if len(values) >= 2:
        return min(values[:2]), max(values[:2])
    single = values[0]
    if "menos de" in lowered or "less than" in lowered or "até" in lowered:
        return None, single
    if "mais de" in lowered or "more than" in lowered or "acima" in lowered:
        return single, None
    return single, single


def parse_bids(text: str) -> int | None:
    """'3 propostas' -> 3. Quantos concorrentes já se candidataram."""
    text = clean(text)
    match = _INT_RE.search(text)
    return int(match.group()) if match else None


def parse_bids_range(text: str) -> int | None:
    """Concorrência quando a plataforma publica uma FAIXA, não um número.

    A Upwork nunca diz "7 propostas". Diz uma de três coisas, todas medidas na
    listagem real em 06/09/2026:

        "Fewer than 5"  -> 5
        "5 to 10"       -> 10
        "50+"           -> 50

    Devolve o TETO, e é aí que está a decisão. `parse_bids` pega o primeiro
    inteiro e daria 5 para "5 to 10" — subestimando a concorrência pela metade.
    E subestimar é o erro caro: `score_competition` PREMIA pouca concorrência,
    então todo lead da Upwork ganharia pontos de graça e um projeto saturado
    subiria na lista. Errar para mais rebaixa um lead bom; errar para menos faz
    gastar 9 connects num projeto com cinquenta propostas na frente.
    """
    numeros = [int(n) for n in _INT_RE.findall(clean(text))]
    return max(numeros) if numeros else None


#: "$50K+ spent", "$1.2M spent". Sufixo -> multiplicador.
_MAGNITUDES = {"k": 1_000, "m": 1_000_000, "b": 1_000_000_000}


def parse_compact_amount(text: str) -> float | None:
    """'$50K+ spent' -> 50000. '$1.2M' -> 1200000. '$800' -> 800.

    O quanto o cliente já gastou na plataforma é o sinal de reputação mais
    forte que a Upwork dá — o análogo da taxa de pagamento da Workana. Sem
    entender o sufixo, "$50K+" viraria 50 e um cliente excelente pareceria
    irrelevante.
    """
    limpo = clean(text).lower()
    match = re.search(r"(\d[\d.,]*)\s*([kmb])?", limpo)
    if not match:
        return None
    valor = _to_float(match.group(1), "USD")
    if valor is None:
        return None
    return valor * _MAGNITUDES.get(match.group(2) or "", 1)


#: A Workana escreve números por extenso: "Há quase uma hora", "há meia hora".
_WORD_NUMBERS = {
    "um": 1.0,
    "uma": 1.0,
    "dois": 2.0,
    "duas": 2.0,
    "tres": 3.0,
    "três": 3.0,
    "meia": 0.5,
    "meio": 0.5,
}


def parse_relative_date(text: str, now: datetime | None = None) -> datetime | None:
    """Converte 'há 2 horas' / 'Há quase uma hora' / 'Agora mesmo' em datetime.

    Frescor é a alavanca nº1 do negócio (chegar cedo na proposta), então esta
    função alimenta diretamente o componente de scoring — e por isso precisa
    aguentar os textos reais da Workana, que nem sempre trazem um dígito.
    Um valor irreconhecível retorna None em vez de mentir uma data.
    """
    now = now or datetime.now()
    text = clean(text).lower()
    if not text:
        return None

    if "agora" in text or "just now" in text or "instante" in text:
        return now

    # A Upwork escreve "yesterday" sem número, e o regex de dígito abaixo não
    # casa — o projeto voltaria com data None e perderia todo o modificador de
    # frescor. Medido na listagem real em 06/09/2026.
    if "yesterday" in text or "ontem" in text:
        return now - timedelta(days=1)

    # Primeiro tenta o formato com dígito ("há 2 horas").
    match = re.search(r"(\d+)\s*([a-zç]+)", text)
    if match:
        amount: float = float(match.group(1))
        unit_word = match.group(2).rstrip("s")
    else:
        # Depois o formato por extenso ("Há quase uma hora", "há meia hora").
        match = re.search(r"\b(um|uma|dois|duas|tr[eê]s|meia|meio)\s+([a-zç]+)", text)
        if not match:
            return None
        amount = _WORD_NUMBERS[match.group(1)]
        unit_word = match.group(2).rstrip("s")

    unit = _UNIT_TO_DELTA.get(unit_word)
    if unit is None:
        return None

    if unit == "months":
        return now - timedelta(days=30 * amount)
    if unit == "years":
        return now - timedelta(days=365 * amount)
    return now - timedelta(**{unit: amount})


def parse_client_dossier(raw_html: str) -> dict[str, float | int | str | None]:
    """Extrai o dossiê do cliente do popover da Workana.

    O card carrega, escondido em `data-content`, um bloco com a reputação real
    do cliente:

        Classificação 0.00 de 5
        Projetos: Publicados: 1 / Pagamentos: 0 (0%)
        Registrado desde: Julho 2026
        Localização: Brasil

    A **taxa de pagamento** é o sinal mais forte que a plataforma oferece: um
    cliente que publicou 12 projetos e pagou 11 é confiável; um que publicou 3 e
    nunca pagou ninguém é red flag. O v1 ignorava isso completamente.
    """
    import html as html_lib

    # O atributo vem com HTML escapado. Depois de desescapar ainda sobram TAGS
    # entre o rótulo e o número ("Publicados: <span ...>1</span>"), então é
    # preciso removê-las para o texto ficar contínuo.
    unescaped = html_lib.unescape(raw_html or "")
    text = clean(re.sub(r"<[^>]+>", " ", unescaped))

    out: dict[str, float | int | str | None] = {
        "rating": None,
        "projects_posted": None,
        "projects_paid": None,
        "paid_percent": None,
        "country": None,
    }
    if not text:
        return out

    rating = re.search(r"Classifica[çc][ãa]o\s+([\d.,]+)\s+de\s+5", text, re.I)
    if rating:
        out["rating"] = _to_float(rating.group(1))

    projects = re.search(
        r"Publicados:\s*(\d+)\s*/\s*Pagamentos:\s*(\d+)\s*\(\s*(\d+)\s*%\s*\)", text, re.I
    )
    if projects:
        out["projects_posted"] = int(projects.group(1))
        out["projects_paid"] = int(projects.group(2))
        out["paid_percent"] = float(projects.group(3))

    country = re.search(r"Localiza[çc][ãa]o:\s*([A-Za-zÀ-ÿ\s]+?)(?:\s{2,}|$)", text)
    if country:
        out["country"] = country.group(1).strip()

    return out


def external_id_from_url(url: str) -> str:
    """Extrai um identificador estável da URL do projeto.

    O v1 identificava projetos pelo TÍTULO, então dois projetos homônimos se
    confundiam e um projeto renomeado reaparecia como novo. O slug da URL é
    estável.
    """
    url = url.split("?")[0].rstrip("/")
    return url.rsplit("/", 1)[-1] if "/" in url else url
