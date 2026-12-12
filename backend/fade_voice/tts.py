"""Motor TTS 100% local (Kokoro-82M ONNX) com streaming frase-a-frase, lip-sync e interrupção imediata."""

from __future__ import annotations

import asyncio
import queue
import re
import threading
from pathlib import Path
from typing import Callable, Optional, Tuple

import numpy as np
import sounddevice as sd
from kokoro_onnx import Kokoro

from fade_core.config import PROJECT_ROOT

KOKORO_MODEL_PATH = PROJECT_ROOT / "models" / "tts" / "kokoro-v1.0.onnx"
KOKORO_VOICES_PATH = PROJECT_ROOT / "models" / "tts" / "voices-v1.0.bin"

# Mapeia idioma detectado para voz feminina + código de idioma do Kokoro
LANGUAGE_VOICE_MAP = {
    "pt": ("pf_dora", "pt-br"),
    "pt-br": ("pf_dora", "pt-br"),
    "en": ("af_heart", "en-us"),
    "fr": ("ff_siwis", "fr-fr"),
    "ja": ("jf_alpha", "ja"),
}

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…\n])\s+")


class SentenceSplitter:
    """Fatia tokens em streaming para frases curtas faláveis com latência mínima."""

    def __init__(self, min_chars: int = 18) -> None:
        self._buf = ""
        self._min_chars = min_chars

    def push(self, token: str) -> list[str]:
        self._buf += token
        ready: list[str] = []
        parts = _SENTENCE_SPLIT_RE.split(self._buf)
        if len(parts) > 1:
            for p in parts[:-1]:
                s = p.strip()
                if s:
                    ready.append(s)
            self._buf = parts[-1]
        elif len(self._buf) >= 95 and any(sep in self._buf for sep in (", ", "; ", " — ", " - ")):
            # Corta em pausa natural se a frase ficar comprida para reduzir tempo até a 1ª fala
            for sep in (" — ", "; ", ", ", " - "):
                idx = self._buf.rfind(sep)
                if idx >= self._min_chars:
                    ready.append(self._buf[: idx + len(sep)].strip())
                    self._buf = self._buf[idx + len(sep) :].lstrip()
                    break
        return ready

    def flush(self) -> Optional[str]:
        rem = self._buf.strip()
        self._buf = ""
        return rem if rem else None


class LocalTTS:
    """Sintetiza e reproduz voz local com nível de áudio (lip-sync) e corte instantâneo (barge-in)."""

    def __init__(
        self,
        model_path: Path | None = None,
        voices_path: Path | None = None,
        speed: float = 1.05,
        default_lang: str = "pt-br",
        on_audio_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.model_path = model_path or KOKORO_MODEL_PATH
        self.voices_path = voices_path or KOKORO_VOICES_PATH
        self.speed = speed
        self.default_lang = default_lang
        self.on_audio_level = on_audio_level

        if not self.model_path.exists() or not self.voices_path.exists():
            raise FileNotFoundError(
                f"Arquivos do Kokoro TTS não encontrados em {self.model_path.parent}"
            )

        self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))
        self._stop_event = threading.Event()
        self._speaking = threading.Event()
        self._lock = threading.Lock()

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def _resolve_voice(self, lang: str) -> Tuple[str, str]:
        key = (lang or self.default_lang).lower().strip()
        if key in LANGUAGE_VOICE_MAP:
            return LANGUAGE_VOICE_MAP[key]
        short = key.split("-")[0]
        return LANGUAGE_VOICE_MAP.get(short, ("pf_dora", "pt-br"))

    def synthesize(self, text: str, lang: str = "pt-br") -> Tuple[np.ndarray, int]:
        """Gera áudio float32 em memória sem reproduzir."""
        voice, lang_code = self._resolve_voice(lang)
        samples, sample_rate = self._kokoro.create(
            text,
            voice=voice,
            speed=self.speed,
            lang=lang_code,
        )
        return np.asarray(samples, dtype=np.float32), int(sample_rate)

    def stop_immediately(self) -> None:
        """Corta a fala da Fade na hora (barge-in / emergência)."""
        self._stop_event.set()
        try:
            sd.stop()
        except Exception:
            pass
        if self.on_audio_level:
            try:
                self.on_audio_level(0.0)
            except Exception:
                pass

    def speak_blocking(self, text: str, lang: str = "pt-br") -> bool:
        """Sintetiza e toca com chunks de ~33ms para lip-sync e interrupção rápida."""
        clean = text.strip()
        if not clean:
            return True

        with self._lock:
            self._stop_event.clear()
            try:
                samples, sr = self.synthesize(clean, lang=lang)
            except Exception as exc:
                print(f"[TTS ERRO] {exc}")
                return False

            if self._stop_event.is_set():
                return False

            self._speaking.set()
            block_size = max(1, int(sr * 0.033))  # ~30 updates/seg para o avatar 3D
            interrupted = False
            try:
                with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as stream:
                    for i in range(0, len(samples), block_size):
                        if self._stop_event.is_set():
                            interrupted = True
                            break
                        chunk = samples[i : i + block_size]
                        if self.on_audio_level:
                            rms = float(np.sqrt(np.mean(chunk * chunk)))
                            # Normaliza para 0.0..1.0 suave para abertura de boca VRM
                            level = min(1.0, rms * 4.5)
                            self.on_audio_level(level)
                        stream.write(chunk.reshape(-1, 1))
            finally:
                self._speaking.clear()
                if self.on_audio_level:
                    self.on_audio_level(0.0)
            return not interrupted

    async def speak_async(self, text: str, lang: str = "pt-br") -> bool:
        return await asyncio.to_thread(self.speak_blocking, text, lang)


class StreamingSpeechQueue:
    """Fila assíncrona que sintetiza e toca frases enquanto o LLM ainda gera o restante."""

    def __init__(self, tts: LocalTTS) -> None:
        self.tts = tts
        self._q: "queue.Queue[Optional[Tuple[str, str]]]" = queue.Queue()
        self._cancel = threading.Event()
        self._worker: Optional[threading.Thread] = None

    def start(self) -> None:
        self._cancel.clear()
        self._worker = threading.Thread(target=self._run, daemon=True)
        self._worker.start()

    def enqueue(self, sentence: str, lang: str = "pt-br") -> None:
        if not self._cancel.is_set() and sentence.strip():
            self._q.put((sentence.strip(), lang))

    def finish(self) -> None:
        self._q.put(None)
        if self._worker:
            self._worker.join(timeout=60.0)

    def cancel(self) -> None:
        self._cancel.set()
        self.tts.stop_immediately()
        while not self._q.empty():
            try:
                self._q.get_nowait()
            except queue.Empty:
                break
        self._q.put(None)

    def _run(self) -> None:
        while True:
            item = self._q.get()
            if item is None or self._cancel.is_set():
                break
            text, lang = item
            ok = self.tts.speak_blocking(text, lang=lang)
            if not ok:
                break
