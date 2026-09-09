"""Barramento de eventos: backend → Flutter, via WebSocket.

Substitui os `print()` do v1, que só existiam no terminal. Aqui cada coisa que
o app faz vira um evento que a UI mostra no painel de atividade — e é por onde
a notificação de lead quente chega.
"""

from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

log = logging.getLogger("freela.events")


class EventBus:
    def __init__(self) -> None:
        self._clients: set[WebSocket] = set()
        self._lock = asyncio.Lock()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)
        log.info("cliente conectado (%d ativos)", len(self._clients))

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    async def emit(self, event: str, **data: Any) -> None:
        """Empurra um evento para todos os clientes conectados."""
        payload = {"event": event, **data}
        async with self._lock:
            clients = list(self._clients)
        for ws in clients:
            try:
                await ws.send_json(payload)
            except Exception:
                await self.disconnect(ws)

    # Atalhos para os eventos que a UI conhece.

    async def log(self, message: str, level: str = "info") -> None:
        await self.emit("log", message=message, level=level)

    async def search_progress(self, platform: str, stage: str, **extra: Any) -> None:
        await self.emit("search_progress", platform=platform, stage=stage, **extra)

    async def hot_leads(
        self, platform: str, count: int, best_title: str, best_score: int
    ) -> None:
        """UMA notificação por plataforma por ciclo, com o resumo do que apareceu.

        Antes era uma por lead, com teto de cinco. Cinco notificações seguidas
        não são cinco avisos: são um aviso e quatro interrupções — e a reação a
        isso é desligar a notificação inteira, que custa justamente os leads que
        ela existia para não deixar passar.

        O melhor lead vai no texto porque é o que decide se você larga o que
        está fazendo. "3 projetos novos" não decide nada; "3 novos, o melhor com
        88" decide.

        `platform` acompanha porque com duas plataformas "lead quente: X" não
        diz em qual aba procurar.
        """
        await self.emit(
            "hot_leads",
            platform=platform,
            count=count,
            best_title=best_title,
            best_score=best_score,
        )

    async def leads_changed(self) -> None:
        """A lista de leads mudou sozinha — o poller achou coisa nova."""
        await self.emit("leads_changed")

    async def status_changed(self) -> None:
        """Pede à UI que recarregue a barra de status."""
        await self.emit("status_changed")


bus = EventBus()
