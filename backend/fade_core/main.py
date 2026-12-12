"""Servidor principal da Fade (FastAPI + WebSocket em tempo real)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel

from . import __version__
from .brain import FadeBrain
from .config import load_config
from .llm_manager import LocalLlmManager
from .memory import UnifiedMemory
from .state import EventHub

cfg = load_config()
memory = UnifiedMemory()
hub = EventHub()
llm = LocalLlmManager(cfg.llm.local)
brain = FadeBrain(cfg=cfg, memory=memory, llm=llm, hub=hub)


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await llm.ensure_started()
    try:
        yield
    finally:
        await llm.stop()


app = FastAPI(title="Fade Core API", version=__version__, lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class ChatRequest(BaseModel):
    message: str
    voice_mode: bool = True
    deep_think: bool = False


class MemoryCreate(BaseModel):
    content: str
    category: str = "geral"
    importance: int = 3


class MemoryUpdate(BaseModel):
    content: Optional[str] = None
    category: Optional[str] = None
    importance: Optional[int] = None


class ToggleRequest(BaseModel):
    enabled: bool


@app.get("/health")
async def health():
    return {
        "name": cfg.identity.name,
        "version": __version__,
        "llm_ready": await llm.is_healthy(),
        "llm_mode": cfg.llm.mode,
        "device": cfg.llm.local.device,
        "state": hub.snapshot(),
        "memory_stats": memory.stats(),
    }


@app.post("/chat")
async def chat(req: ChatRequest):
    return await brain.chat(
        req.message,
        voice_mode=req.voice_mode,
        deep_think=req.deep_think,
    )


@app.get("/memories")
async def list_memories(category: Optional[str] = None, limit: int = 100):
    return {"items": memory.list_memories(category=category, limit=limit)}


@app.post("/memories")
async def create_memory(req: MemoryCreate):
    return memory.add_memory(req.content, category=req.category, importance=req.importance)


@app.put("/memories/{memory_id}")
async def update_memory(memory_id: int, req: MemoryUpdate):
    updated = memory.update_memory(
        memory_id,
        content=req.content,
        category=req.category,
        importance=req.importance,
    )
    if not updated:
        raise HTTPException(status_code=404, detail="Memória não encontrada")
    return updated


@app.delete("/memories/{memory_id}")
async def delete_memory(memory_id: int):
    if not memory.delete_memory(memory_id):
        raise HTTPException(status_code=404, detail="Memória não encontrada")
    return {"deleted": True, "id": memory_id}


@app.get("/history")
async def get_history(limit: int = 50):
    return {"items": memory.get_recent_messages(limit=limit)}


@app.delete("/history")
async def clear_history():
    deleted = memory.clear_history()
    return {"cleared": True, "deleted_messages": deleted}


@app.post("/mode/private")
async def toggle_private(req: ToggleRequest):
    await hub.set_private_mode(req.enabled)
    return hub.snapshot()


@app.post("/mode/dry-run")
async def toggle_dry_run(req: ToggleRequest):
    await hub.set_dry_run(req.enabled)
    return hub.snapshot()


@app.post("/emergency-stop")
async def emergency_stop():
    await hub.emergency_stop("Acionado via API/Dashboard")
    return hub.snapshot()


@app.websocket("/ws")
async def websocket_endpoint(ws: WebSocket):
    await hub.connect(ws)
    try:
        while True:
            data = await ws.receive_json()
            msg_type = data.get("type")
            if msg_type == "chat":
                await brain.chat(
                    data.get("message", ""),
                    voice_mode=bool(data.get("voice_mode", True)),
                    deep_think=bool(data.get("deep_think", False)),
                )
            elif msg_type == "emergency_stop":
                await hub.emergency_stop("Acionado via WebSocket")
            elif msg_type == "set_private":
                await hub.set_private_mode(bool(data.get("enabled", False)))
            elif msg_type == "set_dry_run":
                await hub.set_dry_run(bool(data.get("enabled", False)))
    except WebSocketDisconnect:
        await hub.disconnect(ws)
    except Exception:
        await hub.disconnect(ws)
