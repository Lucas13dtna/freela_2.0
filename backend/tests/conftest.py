"""Isolamento comum a toda a suíte."""

from __future__ import annotations

import pytest

from freela.services import claude_plan


@pytest.fixture(autouse=True)
def _sem_plano_claude(monkeypatch):
    """Nenhum teste chama o plano Claude de verdade.

    Na máquina do Lucas o Claude Code está logado: sem isto, todo teste de IA
    que monta uma API falsa passava antes pelo plano — gastando a janela de 5h
    e testando o modelo real em vez do código. Quem quiser o plano o devolve
    com o próprio monkeypatch.
    """
    monkeypatch.setattr(claude_plan, "find_cli", lambda override="": None)
