"""Motor TTS da Fade: Piper PT-BR Dii-High (~130ms 100% local) + Vozes Neurais + Kokoro + Lip-Sync."""

from __future__ import annotations

import asyncio
import io
import queue
import re
import threading
from pathlib import Path
from typing import Callable, Dict, Optional, Tuple

import av
import edge_tts
import numpy as np
import sounddevice as sd
from kokoro_onnx import Kokoro
from piper import PiperVoice
from piper.config import SynthesisConfig

from fade_core.config import PROJECT_ROOT

PIPER_DII_PATH = PROJECT_ROOT / "models" / "tts" / "vits-piper-pt_BR-dii-high" / "pt_BR-dii-high.onnx"
KOKORO_MODEL_PATH = PROJECT_ROOT / "models" / "tts" / "kokoro-v1.0.onnx"
KOKORO_VOICES_PATH = PROJECT_ROOT / "models" / "tts" / "voices-v1.0.bin"

# Perfis de voz disponíveis no Dashboard (todos R$ 0)
VOICE_PRESETS: Dict[str, Dict[str, str]] = {
    "dii_turbo": {
        "label": "Dii 23 Turbo (100% Local · ~130ms)",
        "engine": "piper",
        "voice": "pt_BR-dii-high",
        "length_scale": "0.92",
    },
    "dii_suave": {
        "label": "Dii Suave (100% Local · ~130ms)",
        "engine": "piper",
        "voice": "pt_BR-dii-high",
        "length_scale": "1.02",
    },
    "thalita_23": {
        "label": "Thalita 23 (Neural Nuvem · +lenta)",
        "engine": "edge",
        "voice": "pt-BR-ThalitaMultilingualNeural",
        "rate": "+8%",
        "pitch": "+3Hz",
    },
    "francisca_jovem": {
        "label": "Francisca Jovem (Neural Nuvem)",
        "engine": "edge",
        "voice": "pt-BR-FranciscaNeural",
        "rate": "+8%",
        "pitch": "+6Hz",
    },
    "kokoro_local": {
        "label": "Kokoro Multilíngue (100% Local)",
        "engine": "kokoro",
        "voice": "pf_dora",
    },
}

LANGUAGE_VOICE_MAP = {
    "pt": ("pf_dora", "pt-br"),
    "pt-br": ("pf_dora", "pt-br"),
    "en": ("af_heart", "en-us"),
    "fr": ("ff_siwis", "fr-fr"),
    "ja": ("jf_alpha", "ja"),
}

_SENTENCE_SPLIT_RE = re.compile(r"(?<=[.!?…\n])\s+")


def _decode_mp3_bytes(mp3_bytes: bytes) -> Tuple[np.ndarray, int]:
    """Decodifica MP3 em memória via PyAV (sem arquivo temporário) para float32 mono."""
    container = av.open(io.BytesIO(mp3_bytes), format="mp3")
    stream = container.streams.audio[0]
    sr = int(stream.rate or 24000)
    resampler = av.AudioResampler(format="flt", layout="mono", rate=sr)
    chunks = []
    for frame in container.decode(audio=0):
        for resampled in resampler.resample(frame):
            arr = resampled.to_ndarray()
            chunks.append(arr.reshape(-1))
    container.close()
    if not chunks:
        return np.zeros(0, dtype=np.float32), sr
    return np.concatenate(chunks).astype(np.float32), sr


class SentenceSplitter:
    """Fatia tokens em streaming para cláusulas curtas faláveis com latência mínima (~1s)."""

    def __init__(self, min_chars: int = 14) -> None:
        self._buf = ""
        self._min_chars = min_chars
        self._first_emitted = False

    def push(self, token: str) -> list[str]:
        self._buf += token
        ready: list[str] = []
        parts = _SENTENCE_SPLIT_RE.split(self._buf)
        if len(parts) > 1:
            for p in parts[:-1]:
                s = p.strip()
                if s:
                    ready.append(s)
                    self._first_emitted = True
            self._buf = parts[-1]
        else:
            # Para a PRIMEIRA frase, libera já na primeira vírgula/pausa acima de 20 chars para falar em ~1s!
            limit = 24 if not self._first_emitted else 85
            if len(self._buf) >= limit and any(sep in self._buf for sep in (", ", " — ", "; ", " - ")):
                for sep in (" — ", "; ", ", ", " - "):
                    idx = self._buf.rfind(sep)
                    if idx >= self._min_chars:
                        ready.append(self._buf[: idx + len(sep)].strip())
                        self._buf = self._buf[idx + len(sep) :].lstrip()
                        self._first_emitted = True
                        break
        return ready

    def flush(self) -> Optional[str]:
        rem = self._buf.strip()
        self._buf = ""
        return rem if rem else None


class LocalTTS:
    """
    Motor TTS ultrarrápido da Fade:
    - Padrão ('dii_turbo'): Piper pt_BR-dii-high local (~130ms, 100% offline, voz feminina jovem PT-BR).
    - Para EN/FR/JA ou fallback: Kokoro-82M local ou Edge Neural se selecionado no Dashboard.
    - Envia RMS em 30fps para o lip-sync do avatar 3D + borda LED RGB e corta em <35ms no barge-in.
    """

    def __init__(
        self,
        model_path: Path | None = None,
        voices_path: Path | None = None,
        speed: float = 1.05,
        default_lang: str = "pt-br",
        voice_preset: str = "dii_turbo",
        on_audio_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.model_path = model_path or KOKORO_MODEL_PATH
        self.voices_path = voices_path or KOKORO_VOICES_PATH
        self.speed = speed
        self.default_lang = default_lang
        self.voice_preset = voice_preset if voice_preset in VOICE_PRESETS else "dii_turbo"
        self.on_audio_level = on_audio_level

        self._piper: Optional[PiperVoice] = None
        self._kokoro: Optional[Kokoro] = None
        self._stop_event = threading.Event()
        self._speaking = threading.Event()
        self._lock = threading.Lock()

        # Pré-carrega o Piper Dii-High na inicialização para zero atraso na primeira fala
        if self.voice_preset.startswith("dii_") and PIPER_DII_PATH.exists():
            self._ensure_piper()

    def _ensure_piper(self) -> PiperVoice:
        if self._piper is None:
            if not PIPER_DII_PATH.exists():
                raise FileNotFoundError(f"Modelo Piper PT-BR não encontrado: {PIPER_DII_PATH}")
            self._piper = PiperVoice.load(str(PIPER_DII_PATH))
            # Aquece sessão ONNX
            list(self._piper.synthesize("Ok."))
        return self._piper

    def _ensure_kokoro(self) -> Kokoro:
        if self._kokoro is None:
            if not self.model_path.exists() or not self.voices_path.exists():
                raise FileNotFoundError(
                    f"Arquivos do Kokoro TTS não encontrados em {self.model_path.parent}"
                )
            self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))
        return self._kokoro

    def set_voice_preset(self, preset_id: str) -> Dict[str, str]:
        if preset_id not in VOICE_PRESETS:
            raise ValueError(f"Preset de voz inválido: {preset_id}")
        self.voice_preset = preset_id
        if preset_id.startswith("dii_"):
            self._ensure_piper()
        return {"preset": preset_id, **VOICE_PRESETS[preset_id]}

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def _resolve_kokoro_voice(self, lang: str) -> Tuple[str, str]:
        key = (lang or self.default_lang).lower().strip()
        if key in LANGUAGE_VOICE_MAP:
            return LANGUAGE_VOICE_MAP[key]
        short = key.split("-")[0]
        return LANGUAGE_VOICE_MAP.get(short, ("pf_dora", "pt-br"))

    def _synthesize_piper(self, text: str, length_scale: float = 0.92) -> Tuple[np.ndarray, int]:
        voice = self._ensure_piper()
        syn_cfg = SynthesisConfig(length_scale=length_scale, noise_scale=0.667, noise_w_scale=0.8)
        chunks = list(voice.synthesize(text, syn_config=syn_cfg))
        if not chunks:
            return np.zeros(0, dtype=np.float32), 22050
        sr = int(chunks[0].sample_rate)
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        return audio, sr

    def _synthesize_edge(self, text: str, preset: Dict[str, str]) -> Tuple[np.ndarray, int]:
        async def _fetch() -> bytes:
            comm = edge_tts.Communicate(
                text,
                voice=preset["voice"],
                rate=preset.get("rate", "+8%"),
                pitch=preset.get("pitch", "+3Hz"),
            )
            buf = bytearray()
            async for chunk in comm.stream():
                if chunk.get("type") == "audio":
                    buf.extend(chunk["data"])
            return bytes(buf)

        loop = asyncio.new_event_loop()
        try:
            mp3_bytes = loop.run_until_complete(asyncio.wait_for(_fetch(), timeout=6.0))
        finally:
            loop.close()

        if not mp3_bytes:
            raise RuntimeError("Resposta de áudio vazia do Edge Neural TTS.")
        return _decode_mp3_bytes(mp3_bytes)

    def _synthesize_kokoro(self, text: str, lang: str = "pt-br") -> Tuple[np.ndarray, int]:
        kokoro = self._ensure_kokoro()
        voice, lang_code = self._resolve_kokoro_voice(lang)
        samples, sample_rate = kokoro.create(
            text,
            voice=voice,
            speed=self.speed,
            lang=lang_code,
        )
        return np.asarray(samples, dtype=np.float32), int(sample_rate)

    def synthesize(self, text: str, lang: str = "pt-br") -> Tuple[np.ndarray, int]:
        """Gera áudio float32 com foco em latência mínima (~130ms local)."""
        preset = VOICE_PRESETS.get(self.voice_preset, VOICE_PRESETS["dii_turbo"])
        short_lang = (lang or "pt").lower().split("-")[0]

        # Se o idioma for EN/FR/JA e o preset for Piper PT-BR, usa Kokoro multilíngue automaticamente
        if preset["engine"] == "piper":
            if short_lang == "pt" and PIPER_DII_PATH.exists():
                return self._synthesize_piper(text, length_scale=float(preset.get("length_scale", "0.92")))
            return self._synthesize_kokoro(text, lang=lang)

        if preset["engine"] == "edge":
            try:
                return self._synthesize_edge(text, preset)
            except Exception as exc:
                print(f"[TTS] Fallback local ativado ({exc})")
                if short_lang == "pt" and PIPER_DII_PATH.exists():
                    return self._synthesize_piper(text)
                return self._synthesize_kokoro(text, lang=lang)

        return self._synthesize_kokoro(text, lang=lang)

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
        """Sintetiza e toca em blocos de ~33ms para lip-sync e interrupção rápida."""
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

            if self._stop_event.is_set() or samples.size == 0:
                return False

            self._speaking.set()
            block_size = max(1, int(sr * 0.033))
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
                            level = min(1.0, rms * 5.2)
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
