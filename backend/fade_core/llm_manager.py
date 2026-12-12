"""Gerenciador do servidor local llama.cpp (Vulkan na RX 580) e streaming de respostas."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from pathlib import Path
from typing import AsyncGenerator, Dict, List, Optional

import httpx

from .config import LocalLlmConfig
from .state import EventHub


class LocalLlmManager:
    """Controla o ciclo de vida do llama-server.exe (Vulkan) e faz streaming OpenAI-compatível."""

    def __init__(self, cfg: LocalLlmConfig) -> None:
        self.cfg = cfg
        self.base_url = f"http://{cfg.host}:{cfg.port}"
        self._proc: Optional[subprocess.Popen] = None
        self._owned_process: bool = False
        self._client = httpx.AsyncClient(timeout=httpx.Timeout(120.0, connect=10.0))

    async def is_healthy(self) -> bool:
        try:
            r = await self._client.get(f"{self.base_url}/health", timeout=2.0)
            return r.status_code == 200
        except Exception:
            return False

    async def ensure_started(self, startup_timeout_sec: float = 90.0) -> Dict[str, object]:
        """Garante que o llama-server Vulkan esteja de pé e pronto para inferência."""
        if await self.is_healthy():
            return {"status": "ready", "reused": True, "url": self.base_url}

        server_bin = Path(self.cfg.server_bin)
        model_path = Path(self.cfg.model_path)
        if not server_bin.exists():
            raise FileNotFoundError(f"llama-server.exe não encontrado em: {server_bin}")
        if not model_path.exists():
            raise FileNotFoundError(f"Modelo GGUF não encontrado em: {model_path}")

        cmd = [
            str(server_bin),
            "--model", str(model_path),
            "--host", self.cfg.host,
            "--port", str(self.cfg.port),
            "--device", self.cfg.device,
            "-ngl", str(self.cfg.gpu_layers),
            "-c", str(self.cfg.ctx_size),
            "-ctk", self.cfg.cache_type_k,
            "-ctv", self.cfg.cache_type_v,
            "-fa", "on",
            "-t", str(self.cfg.threads),
            "--parallel", "1",
        ]

        log_dir = model_path.parents[2] / "data" / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        self._log_file = open(log_dir / "llama_server.log", "w", encoding="utf-8")

        creationflags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        self._proc = subprocess.Popen(
            cmd,
            stdout=self._log_file,
            stderr=subprocess.STDOUT,
            creationflags=creationflags,
        )
        self._owned_process = True

        deadline = time.monotonic() + startup_timeout_sec
        while time.monotonic() < deadline:
            if self._proc.poll() is not None:
                raise RuntimeError(
                    f"llama-server encerrou inesperadamente (código {self._proc.returncode}). "
                    f"Verifique {log_dir / 'llama_server.log'}"
                )
            if await self.is_healthy():
                return {"status": "ready", "reused": False, "url": self.base_url, "pid": self._proc.pid}
            await asyncio.sleep(0.5)

        raise TimeoutError(f"llama-server não ficou pronto em {startup_timeout_sec}s.")

    async def stop(self) -> None:
        if self._owned_process and self._proc is not None and self._proc.poll() is None:
            self._proc.terminate()
            try:
                await asyncio.to_thread(self._proc.wait, 5)
            except subprocess.TimeoutExpired:
                self._proc.kill()
            self._proc = None
            self._owned_process = False
        if hasattr(self, "_log_file") and self._log_file and not self._log_file.closed:
            self._log_file.close()
        await self._client.aclose()

    async def stream_chat(
        self,
        messages: List[Dict[str, str]],
        hub: Optional[EventHub] = None,
        deep_think: bool = False,
        temperature: float = 0.7,
        max_tokens: int = 512,
    ) -> AsyncGenerator[str, None]:
        """Faz streaming de tokens do Qwen3-8B local com suporte a cancelamento instantâneo."""
        payload = {
            "model": "qwen3-8b-local",
            "messages": messages,
            "stream": True,
            "cache_prompt": True,
            "temperature": 0.65 if not deep_think else 0.55,
            "top_p": 0.88,
            "repeat_penalty": 1.15,
            "presence_penalty": 0.55,
            "max_tokens": max_tokens if not deep_think else max(max_tokens, 1024),
            "chat_template_kwargs": {
                "enable_thinking": bool(deep_think),
            },
        }

        async with self._client.stream(
            "POST",
            f"{self.base_url}/v1/chat/completions",
            json=payload,
        ) as resp:
            resp.raise_for_status()
            async for line in resp.aiter_lines():
                if hub is not None and hub.is_cancelled:
                    break
                if not line or not line.startswith("data:"):
                    continue
                data_str = line[5:].strip()
                if data_str == "[DONE]":
                    break
                try:
                    chunk = json.loads(data_str)
                except json.JSONDecodeError:
                    continue
                choices = chunk.get("choices") or []
                if not choices:
                    continue
                delta = choices[0].get("delta") or {}
                token = delta.get("content")
                if token:
                    yield token
