"""Carregamento tipado das configurações do projeto Fade."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Dict, List

from pydantic import BaseModel, Field

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "fade.config.json"


class IdentityConfig(BaseModel):
    name: str = "Fade"
    user_name: str = "TK"
    persona: str = ""
    primary_language: str = "pt-BR"
    secondary_languages: List[str] = Field(default_factory=lambda: ["en", "fr", "ja"])
    proactive_and_reactive: bool = True
    focus_domains: List[str] = Field(default_factory=list)


class SttConfig(BaseModel):
    engine: str = "faster-whisper"
    model: str = "small"
    device: str = "cpu"
    compute_type: str = "int8"
    models_dir: str = str(PROJECT_ROOT / "models" / "stt")


class TtsConfig(BaseModel):
    engine: str = "elevenlabs"
    voice_preset: str = "elevenlabs"
    elevenlabs_voice_id: str = "cgSgspJ2msm6clMCkdW9"
    elevenlabs_model_id: str = "eleven_flash_v2_5"
    fallback_engine: str = "piper_helena"
    models_dir: str = str(PROJECT_ROOT / "models" / "tts")


class VoiceConfig(BaseModel):
    wake_phrase: str = "fala tu fade"
    confirm_phrase: str = "fé fé"
    emergency_stop_phrases: List[str] = Field(
        default_factory=lambda: ["fade pare tudo", "pare tudo agora", "para tudo fade"]
    )
    barge_in_enabled: bool = True
    speaker_verification_required: bool = True
    speaker_similarity_threshold: float = 0.72
    target_latency_sec: float = 2.5
    stt: SttConfig = Field(default_factory=SttConfig)
    tts: TtsConfig = Field(default_factory=TtsConfig)


class LocalLlmConfig(BaseModel):
    server_bin: str = str(PROJECT_ROOT / "tools" / "llama-cpp" / "llama-server.exe")
    model_path: str = str(PROJECT_ROOT / "models" / "llm" / "Qwen3-8B-Q4_K_M.gguf")
    host: str = "127.0.0.1"
    port: int = 8081
    gpu_layers: int = 99
    ctx_size: int = 8192
    cache_type_k: str = "q8_0"
    cache_type_v: str = "q8_0"
    threads: int = 6
    device: str = "Vulkan0"


class LlmConfig(BaseModel):
    mode: str = "local"
    hybrid_cloud_enabled: bool = False
    local: LocalLlmConfig = Field(default_factory=LocalLlmConfig)


class RgbBorderConfig(BaseModel):
    enabled: bool = True
    thickness_px: int = 5
    states: Dict[str, str] = Field(default_factory=dict)


class UiConfig(BaseModel):
    avatar_vrm_path: str = str(PROJECT_ROOT / "models" / "avatar" / "fade_base.vrm")
    rgb_border: RgbBorderConfig = Field(default_factory=RgbBorderConfig)
    dashboard_port: int = 8080
    global_hotkeys_enabled: bool = False
    autostart_windows: bool = True


class SecurityConfig(BaseModel):
    require_confirm_actions: List[str] = Field(
        default_factory=lambda: ["delete_file", "send_message", "send_email", "purchase"]
    )
    dry_run_default: bool = False
    action_logging_enabled: bool = False
    on_automation_hang: str = "notify_and_shutdown"
    secrets_backend: str = "windows_credential_manager"


class MusicConfig(BaseModel):
    primary_daw: str = "FL Studio 24"
    avoid_asio_conflict: bool = True


class FadeConfig(BaseModel):
    identity: IdentityConfig = Field(default_factory=IdentityConfig)
    voice: VoiceConfig = Field(default_factory=VoiceConfig)
    llm: LlmConfig = Field(default_factory=LlmConfig)
    ui: UiConfig = Field(default_factory=UiConfig)
    security: SecurityConfig = Field(default_factory=SecurityConfig)
    music: MusicConfig = Field(default_factory=MusicConfig)


def load_config(path: Path | None = None) -> FadeConfig:
    cfg_path = path or DEFAULT_CONFIG_PATH
    if not cfg_path.exists():
        return FadeConfig()
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    return FadeConfig.model_validate(data)
