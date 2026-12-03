"""Uma OPERAÇÃO por vez — não uma aba por vez.

A distinção é o ponto. Várias abas numa mesma operação são normais (a busca lê
três páginas da listagem em paralelo, como quem dá Ctrl+clique). O que não pode
acontecer é duas OPERAÇÕES se sobreporem: antes, o semáforo de 3 páginas era
global e cego, duas chamadas ainda o furavam abrindo páginas direto no contexto,
e um envio de proposta podia acontecer no meio de uma varredura, na mesma sessão.

Estes testes não sobem navegador: exercitam a máquina de estados do
`BrowserManager` com o contexto falsificado. O que está sendo verificado é a
INVARIANTE, não o Playwright.
"""

from __future__ import annotations

import asyncio

import pytest

from freela.browser import BrowserBlocked, BrowserManager, ManualHold


class _PaginaFalsa:
    def __init__(self) -> None:
        self.fechada = False

    def is_closed(self) -> bool:
        return self.fechada

    async def close(self) -> None:
        self.fechada = True


class _ContextoFalso:
    """O mínimo que o BrowserManager toca."""

    def __init__(self) -> None:
        self.pages: list[_PaginaFalsa] = [_PaginaFalsa()]
        self.paginas_criadas = 0

    async def new_page(self) -> _PaginaFalsa:
        self.paginas_criadas += 1
        p = _PaginaFalsa()
        self.pages.append(p)
        return p

    async def close(self) -> None:
        self.pages.clear()


@pytest.fixture
def manager() -> BrowserManager:
    """Um manager já "iniciado", com contexto falso — sem subir Chrome."""
    m = BrowserManager()
    m._context = _ContextoFalso()  # type: ignore[assignment]
    return m


class TestVariasAbasNumaOperacao:
    """Paralelismo DENTRO de uma operação — a busca depende disto."""

    async def test_empresta_o_numero_de_abas_pedido(self, manager):
        async with manager.session_pages(3, "busca") as pages:
            assert len(pages) == 3
            assert len({id(p) for p in pages}) == 3, "devolveu a mesma aba repetida"

    async def test_a_aba_principal_e_a_primeira_e_sobrevive(self, manager):
        async with manager.session_pages(3, "busca") as pages:
            principal = pages[0]
        assert not principal.is_closed(), "fechou a aba principal"

    async def test_as_abas_extras_sao_fechadas_no_fim(self, manager):
        async with manager.session_pages(3, "busca") as pages:
            extras = pages[1:]
        assert all(p.is_closed() for p in extras), "deixou aba órfã aberta"

    async def test_as_extras_fecham_mesmo_se_a_operacao_falhar(self, manager):
        """Uma busca que estoura no meio não pode acumular abas."""
        capturadas: list = []
        with pytest.raises(RuntimeError):
            async with manager.session_pages(3, "busca") as pages:
                capturadas = pages[1:]
                raise RuntimeError("a página 2 caiu")

        assert all(p.is_closed() for p in capturadas)

    async def test_operacao_de_uma_aba_nao_cria_nenhuma(self, manager):
        async with manager.session_pages(1, "detalhe") as pages:
            assert len(pages) == 1
        assert manager._context.paginas_criadas == 0


class TestUmaOperacaoPorVez:
    async def test_duas_sessoes_nunca_se_sobrepoem(self, manager):
        """A invariante central: OPERAÇÕES não se sobrepõem."""
        ativas = 0
        pico = 0
        ordem: list[str] = []

        async def operacao(nome: str) -> None:
            nonlocal ativas, pico
            # 3 abas de propósito: mesmo uma operação PARALELA continua sendo
            # uma operação só, e não pode rodar junto de outra.
            async with manager.session_pages(3, nome):
                ativas += 1
                pico = max(pico, ativas)
                ordem.append(f"entra {nome}")
                await asyncio.sleep(0.02)  # janela farta para a sobreposição
                ordem.append(f"sai {nome}")
                ativas -= 1

        await asyncio.gather(*(operacao(f"op{i}") for i in range(5)))

        assert pico == 1, f"{pico} operações simultâneas — o lock não segurou"
        # Cada "entra" é imediatamente seguido do "sai" correspondente.
        for i in range(0, len(ordem), 2):
            assert ordem[i].replace("entra", "sai") == ordem[i + 1]

    async def test_a_aba_e_reaproveitada(self, manager):
        """Um humano não abre uma aba nova a cada ação."""
        vistas = []
        for i in range(4):
            async with manager.session(f"op{i}") as page:
                vistas.append(id(page))

        assert len(set(vistas)) == 1, "abriu abas diferentes entre operações"
        # E não criou nenhuma: reaproveitou a que o contexto persistente já traz.
        assert manager._context.paginas_criadas == 0

    async def test_a_aba_e_recriada_se_alguem_a_fechar(self, manager):
        async with manager.session("primeira") as page:
            primeira = page
        primeira.fechada = True

        async with manager.session("segunda") as page:
            assert page is not primeira
            assert not page.is_closed()


class TestDisjuntor:
    async def test_bloqueado_recusa_a_sessao(self, manager):
        manager.block("captcha de teste")

        with pytest.raises(BrowserBlocked) as exc:
            async with manager.session("qualquer"):
                pytest.fail("não deveria ter entrado")

        assert "captcha de teste" in str(exc.value)

    async def test_liberar_devolve_o_acesso(self, manager):
        manager.block("captcha de teste")
        manager.unblock()

        async with manager.session("depois de liberar") as page:
            assert page is not None

    async def test_o_bloqueio_expira_sozinho_depois_do_cooldown(self, manager):
        from datetime import timedelta

        manager.block("captcha de teste", cooldown=timedelta(seconds=-1))
        # Cooldown vencido: deixa de recusar. Não é confiança — é só não travar
        # o app para sempre se o Lucas nunca clicar em "já resolvi". O próximo
        # desafio trava de novo na hora.
        assert manager.blocked is False

    async def test_quem_ja_esta_na_fila_do_lock_tambem_e_barrado(self, manager):
        """O caso que importa: o bloqueio nasce DE DENTRO de uma operação.

        A segunda operação já está esperando o lock quando a primeira descobre o
        captcha. Sem a rechecagem depois de adquirir o lock, ela entraria e
        bateria na mesma parede — que é justamente como se escala um bloqueio.
        """
        entrou_a_segunda = False

        async def primeira() -> None:
            async with manager.session("primeira"):
                await asyncio.sleep(0.03)
                manager.block("desafio descoberto aqui dentro")

        async def segunda() -> None:
            nonlocal entrou_a_segunda
            await asyncio.sleep(0.01)  # garante que entra na fila do lock
            async with manager.session("segunda"):
                entrou_a_segunda = True

        resultados = await asyncio.gather(
            primeira(), segunda(), return_exceptions=True
        )

        assert entrou_a_segunda is False
        assert isinstance(resultados[1], BrowserBlocked)


class TestUsoManual:
    async def test_login_aberto_suspende_a_automacao(self, manager):
        manager._manual_hold = True

        with pytest.raises(ManualHold):
            async with manager.session("busca"):
                pytest.fail("a automação não deveria disputar o navegador")

    async def test_encerrar_o_uso_manual_libera(self, manager):
        manager._manual_hold = True
        manager.end_manual()

        async with manager.session("busca") as page:
            assert page is not None


class TestJanelaEscondida:
    """Abrir aba DESMINIMIZA a janela — e nada a escondia de novo.

    Medido em 04/08/2026 contra o Chrome real: com o navegador escondido, um
    único `new_page()` traz a janela de volta para a tela (`IsIconic` vira
    falso); o `goto()` não traz. Como `_esconder()` só rodava no `start()`, toda
    busca — que abre uma aba por página da listagem — devolvia a janela à tela
    do Lucas e ela ficava lá para sempre. Era o "esconder não funciona".
    """

    @pytest.fixture
    def minimizacoes(self, monkeypatch) -> list[int]:
        from freela import browser as b

        chamadas: list[int] = []
        monkeypatch.setattr(
            b, "_esconder_janelas_do_perfil", lambda: chamadas.append(1) or 1
        )
        return chamadas

    async def test_abrir_abas_extras_reesconde_a_janela(self, manager, minimizacoes):
        manager._offscreen = True

        async with manager.session_pages(3, "busca"):
            # DENTRO da operação: é durante que a janela incomoda, não depois.
            assert minimizacoes, "a janela ficou na tela durante a busca"

    async def test_operacao_sem_aba_nova_nao_mexe_na_janela(self, manager, minimizacoes):
        """Uma aba só reaproveita a principal — nada desminimiza, nada a fazer."""
        manager._offscreen = True

        async with manager.session(" detalhe"):
            pass

        assert minimizacoes == []

    async def test_janela_visivel_nunca_e_minimizada_sozinha(self, manager, minimizacoes):
        """Quem escolheu ver o navegador não pode perdê-lo no meio da busca."""
        manager._offscreen = False

        async with manager.session_pages(3, "busca"):
            pass

        assert minimizacoes == []


class TestInterruptorDaJanela:
    """O interruptor dos Ajustes: esconder e mostrar valem NA HORA."""

    @pytest.fixture
    def janela(self, monkeypatch) -> list[str]:
        from freela import browser as b

        chamadas: list[str] = []
        monkeypatch.setattr(
            b, "_esconder_janelas_do_perfil", lambda: chamadas.append("esconder") or 1
        )
        monkeypatch.setattr(
            b, "_restaurar_janelas_do_perfil", lambda: chamadas.append("mostrar") or 1
        )
        return chamadas

    async def test_mostrar_nao_espera_a_operacao_em_andamento(self, manager, janela):
        """É no meio da busca ou do envio que se quer ver o navegador.

        Se isto voltar a pegar o `_op_lock`, o `wait_for` estoura: a operação só
        termina depois do comando, e o comando ficaria esperando a operação.
        """
        manager._offscreen = True

        async with manager.session("busca longa"):
            await asyncio.wait_for(manager.set_offscreen(False), timeout=1)
            assert janela == ["mostrar"]

    async def test_esconder_durante_uso_manual_fica_para_o_fim(self, manager, janela):
        """A janela do login não pode sumir enquanto o Lucas digita a senha."""
        manager._manual_hold = True

        await manager.set_offscreen(True)
        assert janela == []

        manager.end_manual()
        assert janela == ["esconder"]

    async def test_sem_navegador_aberto_so_guarda_para_quando_subir(self, janela):
        manager = BrowserManager()

        await manager.set_offscreen(True)

        assert manager.offscreen is True
        assert janela == []

    async def test_repetir_o_mesmo_valor_nao_mexe_na_janela(self, manager, janela):
        """Salvar de novo não pode roubar o foco trazendo a janela à frente."""
        await manager.set_offscreen(False)

        assert janela == []


class TestPosicaoDaJanela:
    """O Chrome PERSISTE onde a janela estava e restaura ali na próxima vez.

    Isso transformou uma tentativa ruim de "esconder a janela"
    (`--window-position=-32000,-32000`) num problema permanente: o Windows
    grampeou a janela em `left=-1318, right=32`, o Chrome gravou essa posição no
    perfil, e ela voltava a cada início MESMO depois de a flag sair do código.
    Tirar a causa não desfaz o efeito — daí o reparo.
    """

    def _perfil(self, tmp_path, lugar):
        """Escreve um Preferences de mentira. Quem aponta o config para cá é o
        `monkeypatch` de cada teste — um helper que mexe no config global sem
        restaurar contamina a suíte inteira."""
        import json

        prefs = tmp_path / "Default" / "Preferences"
        prefs.parent.mkdir(parents=True)
        prefs.write_text(json.dumps({"browser": {"window_placement": lugar}}))
        return prefs

    def test_posicao_fora_da_tela_e_descartada(self, tmp_path, monkeypatch):
        import json

        from freela import browser as b

        monkeypatch.setattr(b.config, "BROWSER_PROFILE_DIR", tmp_path)
        # O caso REAL, copiado do perfil do Lucas: 32px visíveis de 1536.
        prefs = self._perfil(
            tmp_path,
            {"left": -1318, "right": 32, "top": 0, "bottom": 726,
             "work_area_left": 0, "work_area_right": 1536,
             "work_area_top": 0, "work_area_bottom": 816},
        )

        assert b._reparar_posicao_salva() is True
        assert "window_placement" not in json.loads(prefs.read_text())["browser"]

    def test_posicao_normal_e_preservada(self, tmp_path, monkeypatch):
        import json

        from freela import browser as b

        monkeypatch.setattr(b.config, "BROWSER_PROFILE_DIR", tmp_path)
        lugar = {"left": 10, "right": 1060, "top": 0, "bottom": 726,
                 "work_area_left": 0, "work_area_right": 1536,
                 "work_area_top": 0, "work_area_bottom": 816}
        prefs = self._perfil(tmp_path, lugar)

        assert b._reparar_posicao_salva() is False, "mexeu numa janela que estava boa"
        assert json.loads(prefs.read_text())["browser"]["window_placement"] == lugar

    def test_perfil_sem_preferencias_nao_quebra(self, tmp_path, monkeypatch):
        from freela import browser as b

        monkeypatch.setattr(b.config, "BROWSER_PROFILE_DIR", tmp_path)
        assert b._reparar_posicao_salva() is False

    def test_preferencias_corrompidas_nao_quebram(self, tmp_path, monkeypatch):
        from freela import browser as b

        monkeypatch.setattr(b.config, "BROWSER_PROFILE_DIR", tmp_path)
        prefs = tmp_path / "Default" / "Preferences"
        prefs.parent.mkdir(parents=True)
        prefs.write_text("{isto não é json")
        assert b._reparar_posicao_salva() is False
