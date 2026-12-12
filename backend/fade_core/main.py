"""Servidor principal da Fade (FastAPI + WebSocket em tempo real)."""

from __future__ import annotations

from contextlib import asynccontextmanager
import asyncio
import os
from typing import Optional

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from pathlib import Path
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
voice_pipeline = None
voice_task: Optional[asyncio.Task] = None


async def _start_voice_service() -> dict:
    global voice_pipeline, voice_task
    if voice_task and not voice_task.done():
        return {"running": True, "enrolled": voice_pipeline.speaker.is_enrolled if voice_pipeline else False}
    from fade_voice.pipeline import FadeVoicePipeline

    voice_pipeline = FadeVoicePipeline(cfg=cfg, brain=brain, hub=hub, require_wake_word=True)
    voice_task = asyncio.create_task(voice_pipeline.run_forever())
    return {"running": True, "enrolled": voice_pipeline.speaker.is_enrolled}


async def _stop_voice_service() -> dict:
    global voice_pipeline, voice_task
    if voice_pipeline:
        voice_pipeline.stop()
    if voice_task and not voice_task.done():
        voice_task.cancel()
        try:
            await voice_task
        except asyncio.CancelledError:
            pass
    voice_task = None
    return {"running": False}


@asynccontextmanager
async def lifespan(_app: FastAPI):
    await llm.ensure_started()
    # Aquece o KV Cache do prompt estático na RX 580 no boot para 1º token em ~250ms
    try:
        from .persona import build_system_prompt

        sys_p = build_system_prompt(cfg, memories=memory.recall_relevant("TK", limit=8), voice_mode=True)
        async for _ in llm.stream_chat(
            [{"role": "system", "content": sys_p}, {"role": "user", "content": "oi"}],
            max_tokens=4,
            deep_think=False,
        ):
            pass
    except Exception:
        pass
    if os.environ.get("FADE_ENABLE_VOICE", "0") == "1":
        await _start_voice_service()
    try:
        yield
    finally:
        await _stop_voice_service()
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


@app.get("/avatar.vrm")
async def get_avatar_vrm():
    vrm_path = Path(cfg.ui.avatar_vrm_path)
    if not vrm_path.exists():
        raise HTTPException(status_code=404, detail="Arquivo .vrm não encontrado")
    return FileResponse(str(vrm_path), media_type="model/gltf-binary", filename=vrm_path.name)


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
    if voice_pipeline:
        voice_pipeline.tts.stop_immediately()
    await hub.emergency_stop("Acionado via API/Dashboard")
    return hub.snapshot()


@app.get("/voice/status")
async def voice_status():
    from fade_voice.speaker_id import VOICEPRINT_PATH
    from fade_voice.tts import VOICE_PRESETS
    from .secrets_store import has_secret

    return {
        "running": bool(voice_task and not voice_task.done()),
        "speaker_enrolled": VOICEPRINT_PATH.exists(),
        "wake_phrase": cfg.voice.wake_phrase,
        "confirm_phrase": cfg.voice.confirm_phrase,
        "require_wake_word": voice_pipeline.require_wake_word if voice_pipeline else True,
        "voice_preset": voice_pipeline.tts.voice_preset if voice_pipeline else cfg.voice.tts.voice_preset,
        "elevenlabs_configured": has_secret("elevenlabs_api_key", env_fallback="ELEVENLABS_API_KEY"),
        "elevenlabs_voice_id": voice_pipeline.tts.elevenlabs_voice_id if voice_pipeline else cfg.voice.tts.elevenlabs_voice_id,
        "elevenlabs_model_id": voice_pipeline.tts.elevenlabs_model_id if voice_pipeline else cfg.voice.tts.elevenlabs_model_id,
        "presets": {k: v["label"] for k, v in VOICE_PRESETS.items()},
    }


class ElevenLabsConfigRequest(BaseModel):
    api_key: Optional[str] = None
    voice_id: Optional[str] = None
    model_id: Optional[str] = None


@app.post("/voice/elevenlabs/config")
async def configure_elevenlabs(req: ElevenLabsConfigRequest):
    import json
    from .config import DEFAULT_CONFIG_PATH
    from .secrets_store import has_secret, set_secret

    if req.api_key is not None and req.api_key.strip():
        set_secret("elevenlabs_api_key", req.api_key.strip())
    if req.voice_id and req.voice_id.strip():
        cfg.voice.tts.elevenlabs_voice_id = req.voice_id.strip()
    if req.model_id and req.model_id.strip():
        cfg.voice.tts.elevenlabs_model_id = req.model_id.strip()

    cfg.voice.tts.voice_preset = "elevenlabs"
    if voice_pipeline:
        voice_pipeline.tts.set_elevenlabs_voice(
            cfg.voice.tts.elevenlabs_voice_id,
            cfg.voice.tts.elevenlabs_model_id,
        )
        voice_pipeline.tts.set_voice_preset("elevenlabs")

    if DEFAULT_CONFIG_PATH.exists():
        raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        tts_raw = raw.setdefault("voice", {}).setdefault("tts", {})
        tts_raw["voice_preset"] = "elevenlabs"
        tts_raw["elevenlabs_voice_id"] = cfg.voice.tts.elevenlabs_voice_id
        tts_raw["elevenlabs_model_id"] = cfg.voice.tts.elevenlabs_model_id
        DEFAULT_CONFIG_PATH.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "configured": has_secret("elevenlabs_api_key", env_fallback="ELEVENLABS_API_KEY"),
        "voice_id": cfg.voice.tts.elevenlabs_voice_id,
        "model_id": cfg.voice.tts.elevenlabs_model_id,
    }


@app.get("/voice/elevenlabs/voices")
async def list_elevenlabs_voices():
    from fade_voice.tts import LocalTTS

    tts_obj = voice_pipeline.tts if voice_pipeline else LocalTTS(voice_preset="elevenlabs")
    try:
        voices = await asyncio.to_thread(tts_obj.list_elevenlabs_voices)
        return {"voices": voices}
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"Erro ao buscar vozes no ElevenLabs: {exc}")


class VoicePresetRequest(BaseModel):
    preset: str


@app.post("/voice/preset")
async def set_voice_preset(req: VoicePresetRequest):
    from fade_voice.tts import VOICE_PRESETS
    import json
    from .config import DEFAULT_CONFIG_PATH

    if req.preset not in VOICE_PRESETS:
        raise HTTPException(status_code=400, detail=f"Preset inválido: {req.preset}")
    cfg.voice.tts.voice_preset = req.preset
    if voice_pipeline:
        voice_pipeline.tts.set_voice_preset(req.preset)
    # Persiste no fade.config.json
    if DEFAULT_CONFIG_PATH.exists():
        raw = json.loads(DEFAULT_CONFIG_PATH.read_text(encoding="utf-8"))
        raw.setdefault("voice", {}).setdefault("tts", {})["voice_preset"] = req.preset
        DEFAULT_CONFIG_PATH.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return {"preset": req.preset, "label": VOICE_PRESETS[req.preset]["label"]}


@app.post("/voice/start")
async def voice_start():
    return await _start_voice_service()


@app.post("/voice/stop")
async def voice_stop():
    return await _stop_voice_service()


@app.post("/voice/wake-mode")
async def set_wake_mode(req: ToggleRequest):
    """enabled=True exige 'fala tu fade'; enabled=False libera conversa contínua (só voz do TK)."""
    if voice_pipeline:
        voice_pipeline.require_wake_word = req.enabled
    return {"require_wake_word": voice_pipeline.require_wake_word if voice_pipeline else req.enabled}


class SpeakRequest(BaseModel):
    text: str
    lang: str = "pt-br"


@app.post("/voice/speak")
async def voice_speak(req: SpeakRequest):
    from .state import FadeState

    await hub.set_state(FadeState.SPEAKING, emotion="happy")
    try:
        if voice_pipeline:
            ok = await voice_pipeline.tts.speak_async(req.text, lang=req.lang)
            return {"spoken": ok}
        from fade_voice.tts import LocalTTS

        tts = LocalTTS(
            voice_preset=cfg.voice.tts.voice_preset,
            elevenlabs_voice_id=cfg.voice.tts.elevenlabs_voice_id,
            elevenlabs_model_id=cfg.voice.tts.elevenlabs_model_id,
        )
        ok = await tts.speak_async(req.text, lang=req.lang)
        return {"spoken": ok}
    finally:
        await hub.set_state(FadeState.IDLE, emotion="neutral")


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
