"""Máquina de estados da Fade e barramento de eventos em tempo real (WebSocket)."""

from __future__ import annotations

import asyncio
from enum import Enum
from typing import Any, Dict, Set

from fastapi import WebSocket


class FadeState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    EXECUTING = "executing"
    CONFIRM_WAIT = "confirm_wait"
    ERROR = "error"
    PRIVATE = "private"


class EventHub:
    """Coordena estado visual (Borda LED RGB 5px + Avatar 3D + Dashboard) e cancelamentos."""

    def __init__(self) -> None:
        self._clients: Set[WebSocket] = set()
        self._state: FadeState = FadeState.IDLE
        self._emotion: str = "neutral"
        self._private_mode: bool = False
        self._dry_run: bool = False
        self._cancel_event: asyncio.Event = asyncio.Event()
        self._lock = asyncio.Lock()

    @property
    def state(self) -> FadeState:
        return self._state

    @property
    def emotion(self) -> str:
        return self._emotion

    @property
    def private_mode(self) -> bool:
        return self._private_mode

    @property
    def dry_run(self) -> bool:
        return self._dry_run

    @property
    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def clear_cancel(self) -> None:
        self._cancel_event.clear()

    async def connect(self, ws: WebSocket) -> None:
        await ws.accept()
        async with self._lock:
            self._clients.add(ws)
        await self._send_safe(ws, self.snapshot())

    async def disconnect(self, ws: WebSocket) -> None:
        async with self._lock:
            self._clients.discard(ws)

    def snapshot(self) -> Dict[str, Any]:
        return {
            "type": "state",
            "state": FadeState.PRIVATE.value if (self._private_mode and self._state == FadeState.IDLE) else self._state.value,
            "raw_state": self._state.value,
            "emotion": self._emotion,
            "private_mode": self._private_mode,
            "dry_run": self._dry_run,
        }

    async def set_state(self, state: FadeState, emotion: str | None = None, detail: str = "") -> None:
        self._state = state
        if emotion is not None:
            self._emotion = emotion
        payload = self.snapshot()
        if detail:
            payload["detail"] = detail
        await self.broadcast(payload)

    async def set_emotion(self, emotion: str) -> None:
        self._emotion = emotion
        await self.broadcast({"type": "emotion", "emotion": emotion})

    async def set_private_mode(self, enabled: bool) -> None:
        self._private_mode = enabled
        await self.broadcast(self.snapshot())

    async def set_dry_run(self, enabled: bool) -> None:
        self._dry_run = enabled
        await self.broadcast(self.snapshot())

    async def emergency_stop(self, reason: str = "Comando de emergência do TK") -> None:
        self._cancel_event.set()
        self._state = FadeState.IDLE
        self._emotion = "neutral"
        await self.broadcast({
            "type": "emergency_stop",
            "reason": reason,
            **self.snapshot(),
        })

    async def broadcast(self, message: Dict[str, Any]) -> None:
        async with self._lock:
            clients = list(self._clients)
        if not clients:
            return
        results = await asyncio.gather(
            *(self._send_safe(ws, message) for ws in clients),
            return_exceptions=True,
        )
        dead = [ws for ws, ok in zip(clients, results) if ok is False]
        if dead:
            async with self._lock:
                for ws in dead:
                    self._clients.discard(ws)

    @staticmethod
    async def _send_safe(ws: WebSocket, message: Dict[str, Any]) -> bool:
        try:
            await ws.send_json(message)
            return True
        except Exception:
            return False
