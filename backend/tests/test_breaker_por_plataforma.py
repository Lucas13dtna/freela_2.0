"""O disjuntor é POR PLATAFORMA — um desafio na Upwork não para a Workana.

Antes, `_blocked_until`/`_block_reason` eram um par de campos soltos: qualquer
desafio, em qualquer lugar, recusava TODA sessão. Com uma plataforma só isso era
conservadorismo barato. Com duas passa a ser errado — a Upwork interpõe desafio
muito mais, e um captcha lá pararia a fila da Workana junto, sem que nada na
Workana tivesse acontecido.

O que estes testes travam, além do isolamento: a COMPATIBILIDADE. `block(motivo)`
sem plataforma tem que continuar significando "para tudo", e as chamadas
posicionais de `session_pages(3, "busca")` têm que continuar válidas — é o que
mantém `test_browser_serialization.py` intocado.

Como lá, não sobe navegador: falsifica o contexto e exercita a máquina de estados.
"""

from __future__ import annotations

from datetime import timedelta

import pytest

from freela.browser import BrowserBlocked, BrowserManager
from freela.platforms.base import ChallengeDetected, NotLoggedIn


class _PaginaFalsa:
    def is_closed(self) -> bool:
        return False

    async def close(self) -> None:
        pass


class _ContextoFalso:
    def __init__(self) -> None:
        self.pages: list[_PaginaFalsa] = [_PaginaFalsa()]

    async def new_page(self) -> _PaginaFalsa:
        p = _PaginaFalsa()
        self.pages.append(p)
        return p


@pytest.fixture
def manager() -> BrowserManager:
    m = BrowserManager()
    m._context = _ContextoFalso()  # type: ignore[assignment]
    return m


class TestIsolamentoEntrePlataformas:
    async def test_bloquear_uma_nao_barra_a_outra(self, manager):
        """O caso que motivou a mudança inteira."""
        manager.block("captcha", platform="upwork")

        assert manager.blocked_for("upwork")
        assert not manager.blocked_for("workana")

        # E a sessão da Workana continua abrindo.
        async with manager.session("busca", platform="workana") as page:
            assert page is not None

    async def test_a_plataforma_barrada_e_recusada(self, manager):
        manager.block("captcha", platform="upwork")
        with pytest.raises(BrowserBlocked):
            async with manager.session("busca", platform="upwork"):
                pass

    async def test_a_excecao_diz_qual_plataforma(self, manager):
        """'Automação parada' sem o nome manda conferir as duas."""
        manager.block("captcha", platform="upwork")
        with pytest.raises(BrowserBlocked) as exc:
            async with manager.session("busca", platform="upwork"):
                pass
        assert exc.value.platform == "upwork"
        assert "Upwork" in str(exc.value)

    async def test_bloqueio_global_barra_todas(self, manager):
        manager.block("navegador caiu")
        assert manager.blocked_for("upwork")
        assert manager.blocked_for("workana")

    async def test_motivos_independentes(self, manager):
        manager.block("captcha da Upwork", platform="upwork")
        manager.block("sessão caiu", platform="workana")
        assert manager.block_reason_for("upwork") == "captcha da Upwork"
        assert manager.block_reason_for("workana") == "sessão caiu"


class TestLiberacao:
    async def test_liberar_uma_nao_libera_a_outra(self, manager):
        manager.block("a", platform="upwork")
        manager.block("b", platform="workana")

        manager.unblock("upwork")

        assert not manager.blocked_for("upwork")
        assert manager.blocked_for("workana")

    async def test_liberar_sem_argumento_limpa_tudo(self, manager):
        """É o que o botão 'liberar' da UI sempre significou."""
        manager.block("a", platform="upwork")
        manager.block("b", platform="workana")
        manager.block("c")

        manager.unblock()

        assert not manager.blocked
        assert manager.active_blocks() == {}

    async def test_liberar_a_plataforma_nao_derruba_o_global(self, manager):
        """O bloqueio global não era sobre a plataforma que o Lucas destravou."""
        manager.block("navegador caiu")
        manager.unblock("upwork")
        assert manager.blocked_for("upwork"), "o bloqueio global sumiu"


class TestExpiracao:
    async def test_cada_cooldown_vence_sozinho(self, manager):
        manager.block("velho", platform="upwork", cooldown=timedelta(seconds=-1))
        manager.block("novo", platform="workana", cooldown=timedelta(hours=2))

        assert not manager.blocked_for("upwork"), "o cooldown vencido não saiu"
        assert manager.blocked_for("workana"), "levou o outro junto"

    async def test_vencido_some_de_active_blocks(self, manager):
        manager.block("velho", platform="upwork", cooldown=timedelta(seconds=-1))
        assert manager.active_blocks() == {}


class TestCompatibilidade:
    """O contrato antigo continua valendo — é o que salva a suíte existente."""

    async def test_block_sem_plataforma_para_tudo(self, manager):
        manager.block("desafio")
        assert manager.blocked
        with pytest.raises(BrowserBlocked):
            async with manager.session("qualquer coisa"):
                pass

    async def test_sessao_sem_plataforma_e_barrada_por_qualquer_bloqueio(self, manager):
        """Quem não declara a plataforma é barrado por conservadorismo."""
        manager.block("captcha", platform="upwork")
        with pytest.raises(BrowserBlocked):
            async with manager.session("chamada antiga"):
                pass

    async def test_chamada_posicional_continua_valida(self, manager):
        async with manager.session_pages(3, "busca") as pages:
            assert len(pages) == 3

    async def test_blocked_e_uma_pergunta_sobre_qualquer_um(self, manager):
        assert not manager.blocked
        manager.block("x", platform="upwork")
        assert manager.blocked

    async def test_block_reason_nomeia_a_plataforma(self, manager):
        """Sem o nome, a mesma frase serviria para os dois casos."""
        manager.block("captcha", platform="upwork")
        assert "upwork" in manager.block_reason

    async def test_block_reason_do_global_nao_ganha_prefixo(self, manager):
        manager.block("navegador caiu")
        assert manager.block_reason == "navegador caiu"


class TestChaveDaExcecao:
    """Rótulo ('Workana') e chave ('workana') são coisas diferentes."""

    def test_challenge_deriva_a_chave_do_rotulo(self):
        exc = ChallengeDetected("Workana", "captcha")
        assert exc.platform == "Workana"
        assert exc.key == "workana"

    def test_challenge_aceita_chave_explicita(self):
        """Bastaria um '99Freelas' para o .lower() deixar de bastar."""
        exc = ChallengeDetected("99Freelas", "captcha", key="noventa_e_nove")
        assert exc.key == "noventa_e_nove"

    def test_not_logged_in_tambem_tem_chave(self):
        exc = NotLoggedIn("Upwork", "https://upwork.com/login")
        assert exc.key == "upwork"
