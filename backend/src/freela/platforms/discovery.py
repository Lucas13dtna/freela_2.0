"""De onde os leads VÊM — ortogonal a como as propostas SAEM.

A separação existe por uma assimetria concreta da Upwork: a **coleta** tem API
oficial (`marketplaceJobPostingsSearch`, OAuth2, sem navegador), e o **envio**
não tem — não existe mutation de submissão de proposta. Amarrar as duas metades
no mesmo objeto obrigaria a via API a arrastar um navegador que ela não usa, e
faria trocar de fonte mexer no envio.

Daí o desenho: um `PlatformAdapter` (em `base.py`) continua sendo a plataforma
inteira, e ele delega a descoberta a um `LeadSource` escolhido por configuração.
Trocar scraping por API oficial vira trocar uma linha nos Ajustes; nada em
`services/leads.py`, `services/queue.py`, nas rotas ou no Flutter sabe que
existem duas fontes.

Os três atributos de metadado são o que torna isso útil em vez de decorativo:

* `uses_browser` — decide se o poller checa o disjuntor daquela plataforma e se
  disputa o lock do navegador. A via API não faz nem uma coisa nem outra.
* `min_poll_seconds` — o piso do intervalo. Scraping precisa ser conservador;
  uma API oficial, não.
* `source_name` vs `platform` — `"upwork:api"` e `"upwork:scraping"` são fontes
  diferentes da MESMA plataforma. O primeiro vai para o log e para a UI, o
  segundo indexa banco, disjuntor e ajustes. São campos separados porque um
  adapter já usa `name` para a chave da plataforma, e reaproveitá-lo aqui daria
  um atributo com dois significados conforme quem pergunta.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol, runtime_checkable

from freela.platforms.base import AccountInfo, LeadDetail, LeadRaw, SearchFilters


@dataclass(slots=True)
class SourceHealth:
    """O resultado de "esta fonte consegue funcionar agora?"."""

    ok: bool
    #: O que exatamente está errado, ou o que confirmou que está certo. Um
    #: healthcheck que devolve só `False` manda o Lucas adivinhar.
    detail: str = ""
    #: "scraping" | "api" — o que a UI mostra na aba da plataforma.
    mode: str = ""


@runtime_checkable
class LeadSource(Protocol):
    """O contrato de uma fonte de leads."""

    #: Identidade da FONTE: "workana:scraping", "upwork:api". Vai para o log e
    #: para a UI — é a resposta de "por qual caminho a busca foi?".
    source_name: str
    #: A plataforma: "workana", "upwork". Duas fontes da mesma têm o mesmo valor.
    platform: str
    #: True se `search`/`fetch_detail` passam pelo navegador.
    uses_browser: bool
    #: Piso do intervalo de poll, em segundos. O poller nunca desce disto.
    min_poll_seconds: int
    #: Teto de páginas por busca. As páginas são abertas EM PARALELO, uma aba
    #: cada — e três navegações simultâneas contra um site com Cloudflare na
    #: frente é, por si só, sinal de robô. Cada plataforma declara o que
    #: tolera, em vez de herdar um ajuste pensado para outra.
    max_search_pages: int

    async def search(self, filters: SearchFilters) -> list[LeadRaw]: ...

    async def fetch_detail(self, lead_url: str) -> LeadDetail: ...

    async def account_info(self) -> AccountInfo: ...

    async def healthcheck(self) -> SourceHealth: ...
