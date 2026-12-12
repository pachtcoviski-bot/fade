"""Motor TTS da Fade: ElevenLabs Streaming PCM (eleven_flash_v2_5) + Fallback 100% Offline (Helena/Dii/Kokoro)."""

from __future__ import annotations

import asyncio
import io
import queue
import re
import socket
import threading
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import aiohttp
import av
import edge_tts
import httpx
import numpy as np
import sounddevice as sd
from kokoro_onnx import Kokoro
from piper import PiperVoice
from piper.config import SynthesisConfig

from fade_core.config import PROJECT_ROOT
from fade_core.secrets_store import get_secret

PIPER_HELENA_PATH = PROJECT_ROOT / "models" / "tts" / "piper-pt_BR-helena-medium" / "pt_BR-helena-medium.onnx"
PIPER_DII_PATH = PROJECT_ROOT / "models" / "tts" / "vits-piper-pt_BR-dii-high" / "pt_BR-dii-high.onnx"
KOKORO_MODEL_PATH = PROJECT_ROOT / "models" / "tts" / "kokoro-v1.0.onnx"
KOKORO_VOICES_PATH = PROJECT_ROOT / "models" / "tts" / "voices-v1.0.bin"

# Voz padrão feminina jovem e expressiva multilíngue no ElevenLabs (Jessica — jovem/conversacional; TK pode trocar por qualquer voz da biblioteca!)
DEFAULT_ELEVENLABS_VOICE_ID = "cgSgspJ2msm6clMCkdW9"
DEFAULT_ELEVENLABS_MODEL_ID = "eleven_flash_v2_5"

VOICE_PRESETS: Dict[str, Dict[str, str]] = {
    "elevenlabs": {
        "label": "ElevenLabs Flash v2.5 (Voz Humana · Streaming)",
        "engine": "elevenlabs",
        "voice": DEFAULT_ELEVENLABS_VOICE_ID,
        "model_id": DEFAULT_ELEVENLABS_MODEL_ID,
    },
    "helena_23": {
        "label": "Helena 23 (100% Offline · ~160ms)",
        "engine": "piper_helena",
        "voice": "pt_BR-helena-medium",
        "length_scale": "0.94",
    },
    "thalita_23": {
        "label": "Thalita 23 (Edge Neural · IPv4)",
        "engine": "edge",
        "voice": "pt-BR-ThalitaMultilingualNeural",
        "rate": "+8%",
        "pitch": "+2Hz",
    },
    "dii_turbo": {
        "label": "Dii 23 Turbo (100% Offline · ~130ms)",
        "engine": "piper_dii",
        "voice": "pt_BR-dii-high",
        "length_scale": "0.92",
    },
    "kokoro_local": {
        "label": "Kokoro Multilíngue (100% Offline)",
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
    """Fatia tokens em streaming para cláusulas curtas faláveis com latência mínima."""

    def __init__(self, min_chars: int = 16) -> None:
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
            limit = 34 if not self._first_emitted else 90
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
    Motor de Voz da Fade:
    - Base principal: ElevenLabs Streaming PCM 24kHz (eleven_flash_v2_5) — voz 100% humana em streaming real (~300ms).
    - Fallback automático 100% offline: Piper Helena 23 (~160ms) / Kokoro Multilíngue caso esteja sem chave ou sem internet.
    - Envia RMS em 30fps para o lip-sync do avatar 3D e corta em <35ms no barge-in.
    """

    def __init__(
        self,
        model_path: Path | None = None,
        voices_path: Path | None = None,
        speed: float = 1.05,
        default_lang: str = "pt-br",
        voice_preset: str = "elevenlabs",
        elevenlabs_voice_id: Optional[str] = None,
        elevenlabs_model_id: str = DEFAULT_ELEVENLABS_MODEL_ID,
        on_audio_level: Optional[Callable[[float], None]] = None,
    ) -> None:
        self.model_path = model_path or KOKORO_MODEL_PATH
        self.voices_path = voices_path or KOKORO_VOICES_PATH
        self.speed = speed
        self.default_lang = default_lang
        self.voice_preset = voice_preset if voice_preset in VOICE_PRESETS else "elevenlabs"
        self.elevenlabs_voice_id = elevenlabs_voice_id or DEFAULT_ELEVENLABS_VOICE_ID
        self.elevenlabs_model_id = elevenlabs_model_id or DEFAULT_ELEVENLABS_MODEL_ID
        self.on_audio_level = on_audio_level

        self._piper_voices: Dict[str, PiperVoice] = {}
        self._kokoro: Optional[Kokoro] = None
        self._stop_event = threading.Event()
        self._speaking = threading.Event()
        self._lock = threading.Lock()

        # Cliente HTTP persistente (keep-alive) forçando IPv4 (evita timeout IPv6 no Windows!)
        self._http_transport = httpx.HTTPTransport(local_address="0.0.0.0", retries=1)
        self._http = httpx.Client(
            transport=self._http_transport,
            timeout=httpx.Timeout(20.0, connect=5.0),
        )

        # Pré-carrega fallback offline Helena para transição instantânea se ficar sem rede
        if PIPER_HELENA_PATH.exists():
            try:
                self._ensure_piper("helena", PIPER_HELENA_PATH)
            except Exception:
                pass

    def _get_elevenlabs_key(self) -> Optional[str]:
        return get_secret("elevenlabs_api_key", env_fallback="ELEVENLABS_API_KEY")

    def list_elevenlabs_voices(self) -> List[Dict[str, str]]:
        """Lista as vozes disponíveis na conta ElevenLabs do TK."""
        api_key = self._get_elevenlabs_key()
        if not api_key:
            return []
        resp = self._http.get(
            "https://api.elevenlabs.io/v1/voices",
            headers={"xi-api-key": api_key},
            timeout=10.0,
        )
        resp.raise_for_status()
        data = resp.json()
        out = []
        for v in data.get("voices", []):
            labels = v.get("labels") or {}
            desc_parts = [labels.get("gender"), labels.get("age"), labels.get("accent"), labels.get("description")]
            desc = " · ".join(p for p in desc_parts if p)
            out.append({
                "voice_id": v["voice_id"],
                "name": v["name"],
                "category": v.get("category", ""),
                "description": desc,
            })
        return out

    def _ensure_piper(self, key: str, path: Path) -> PiperVoice:
        if key not in self._piper_voices:
            if not path.exists():
                raise FileNotFoundError(f"Modelo Piper não encontrado: {path}")
            v = PiperVoice.load(str(path))
            list(v.synthesize("Ok."))
            self._piper_voices[key] = v
        return self._piper_voices[key]

    def _ensure_kokoro(self) -> Kokoro:
        if self._kokoro is None:
            self._kokoro = Kokoro(str(self.model_path), str(self.voices_path))
        return self._kokoro

    def set_voice_preset(self, preset_id: str) -> Dict[str, str]:
        if preset_id not in VOICE_PRESETS:
            raise ValueError(f"Preset de voz inválido: {preset_id}")
        self.voice_preset = preset_id
        if preset_id == "helena_23" and PIPER_HELENA_PATH.exists():
            self._ensure_piper("helena", PIPER_HELENA_PATH)
        elif preset_id == "dii_turbo" and PIPER_DII_PATH.exists():
            self._ensure_piper("dii", PIPER_DII_PATH)
        return {"preset": preset_id, **VOICE_PRESETS[preset_id]}

    def set_elevenlabs_voice(self, voice_id: str, model_id: Optional[str] = None) -> None:
        if voice_id:
            self.elevenlabs_voice_id = voice_id.strip()
        if model_id:
            self.elevenlabs_model_id = model_id.strip()

    @property
    def is_speaking(self) -> bool:
        return self._speaking.is_set()

    def _resolve_kokoro_voice(self, lang: str) -> Tuple[str, str]:
        key = (lang or self.default_lang).lower().strip()
        if key in LANGUAGE_VOICE_MAP:
            return LANGUAGE_VOICE_MAP[key]
        short = key.split("-")[0]
        return LANGUAGE_VOICE_MAP.get(short, ("pf_dora", "pt-br"))

    def _synthesize_piper(self, key: str, path: Path, text: str, length_scale: float = 0.94) -> Tuple[np.ndarray, int]:
        voice = self._ensure_piper(key, path)
        syn_cfg = SynthesisConfig(length_scale=length_scale, noise_scale=0.667, noise_w_scale=0.8)
        chunks = list(voice.synthesize(text, syn_config=syn_cfg))
        if not chunks:
            return np.zeros(0, dtype=np.float32), 22050
        sr = int(chunks[0].sample_rate)
        audio = np.concatenate([c.audio_float_array for c in chunks]).astype(np.float32)
        return audio, sr

    def _synthesize_edge(self, text: str, preset: Dict[str, str]) -> Tuple[np.ndarray, int]:
        async def _fetch() -> bytes:
            connector = aiohttp.TCPConnector(family=socket.AF_INET)
            try:
                comm = edge_tts.Communicate(
                    text,
                    voice=preset["voice"],
                    rate=preset.get("rate", "+8%"),
                    pitch=preset.get("pitch", "+2Hz"),
                    connector=connector,
                )
                buf = bytearray()
                async for chunk in comm.stream():
                    if chunk.get("type") == "audio":
                        buf.extend(chunk["data"])
                return bytes(buf)
            finally:
                await connector.close()

        loop = asyncio.new_event_loop()
        try:
            mp3_bytes = loop.run_until_complete(asyncio.wait_for(_fetch(), timeout=7.0))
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

    def _speak_elevenlabs_streaming(self, text: str, lang: str = "pt-br") -> Optional[bool]:
        """
        Streaming PCM 24kHz direto do ElevenLabs para os alto-falantes com latência ultrabaixa (~300ms),
        lip-sync RMS em 30fps e interrupção imediata (barge-in).
        Retorna None se não houver chave ou ocorrer erro de rede (aciona fallback offline).
        """
        api_key = self._get_elevenlabs_key()
        if not api_key:
            return None

        sr = 24000
        url = (
            f"https://api.elevenlabs.io/v1/text-to-speech/{self.elevenlabs_voice_id}/stream"
            f"?output_format=pcm_24000&optimize_streaming_latency=4"
        )
        short_lang = (lang or "pt").lower().split("-")[0]
        payload = {
            "text": text,
            "model_id": self.elevenlabs_model_id,
            "language_code": short_lang if short_lang in {"pt", "en", "fr", "ja"} else "pt",
            "voice_settings": {
                "stability": 0.45,
                "similarity_boost": 0.78,
                "style": 0.35,
                "use_speaker_boost": True,
                "speed": 1.04,
            },
        }
        headers = {
            "xi-api-key": api_key,
            "Content-Type": "application/json",
            "Accept": "audio/pcm",
        }

        block_samples = max(1, int(sr * 0.033))  # 792 samples (~33ms)
        block_bytes = block_samples * 2  # int16 = 2 bytes/sample
        pcm_buf = bytearray()
        interrupted = False

        try:
            with self._http.stream("POST", url, headers=headers, json=payload) as resp:
                if resp.status_code != 200:
                    err_body = resp.read().decode("utf-8", errors="ignore")[:220]
                    print(f"[ELEVENLABS HTTP {resp.status_code}] {err_body} — usando fallback offline.")
                    return None

                self._speaking.set()
                try:
                    with sd.OutputStream(samplerate=sr, channels=1, dtype="float32") as stream:
                        for raw_chunk in resp.iter_bytes(chunk_size=1584):
                            if self._stop_event.is_set():
                                interrupted = True
                                break
                            if not raw_chunk:
                                continue
                            pcm_buf.extend(raw_chunk)
                            while len(pcm_buf) >= block_bytes:
                                if self._stop_event.is_set():
                                    interrupted = True
                                    break
                                raw_frame = bytes(pcm_buf[:block_bytes])
                                del pcm_buf[:block_bytes]
                                f32 = np.frombuffer(raw_frame, dtype="<i2").astype(np.float32) / 32768.0
                                if self.on_audio_level:
                                    rms = float(np.sqrt(np.mean(f32 * f32)))
                                    self.on_audio_level(min(1.0, rms * 5.2))
                                stream.write(f32.reshape(-1, 1))
                            if interrupted:
                                break

                        # Toca eventual sobra alinhada em 2 bytes
                        if not interrupted and len(pcm_buf) >= 2:
                            usable = len(pcm_buf) - (len(pcm_buf) % 2)
                            f32 = np.frombuffer(bytes(pcm_buf[:usable]), dtype="<i2").astype(np.float32) / 32768.0
                            stream.write(f32.reshape(-1, 1))
                finally:
                    self._speaking.clear()
                    if self.on_audio_level:
                        self.on_audio_level(0.0)
            return not interrupted
        except Exception as exc:
            print(f"[ELEVENLABS FALHA] {exc} — usando fallback 100% offline.")
            self._speaking.clear()
            if self.on_audio_level:
                self.on_audio_level(0.0)
            return None

    def synthesize(self, text: str, lang: str = "pt-br") -> Tuple[np.ndarray, int]:
        preset = VOICE_PRESETS.get(self.voice_preset, VOICE_PRESETS["helena_23"])
        short_lang = (lang or "pt").lower().split("-")[0]

        if preset["engine"] == "piper_helena":
            if short_lang == "pt" and PIPER_HELENA_PATH.exists():
                return self._synthesize_piper("helena", PIPER_HELENA_PATH, text, float(preset.get("length_scale", "0.94")))
            return self._synthesize_kokoro(text, lang=lang)

        if preset["engine"] == "piper_dii":
            if short_lang == "pt" and PIPER_DII_PATH.exists():
                return self._synthesize_piper("dii", PIPER_DII_PATH, text, float(preset.get("length_scale", "0.92")))
            return self._synthesize_kokoro(text, lang=lang)

        if preset["engine"] == "edge":
            try:
                return self._synthesize_edge(text, preset)
            except Exception as exc:
                print(f"[TTS] Fallback local ativado ({exc})")
                if short_lang == "pt" and PIPER_HELENA_PATH.exists():
                    return self._synthesize_piper("helena", PIPER_HELENA_PATH, text)
                return self._synthesize_kokoro(text, lang=lang)

        # Fallback offline padrão quando ElevenLabs não está disponível
        if short_lang == "pt" and PIPER_HELENA_PATH.exists():
            return self._synthesize_piper("helena", PIPER_HELENA_PATH, text)
        return self._synthesize_kokoro(text, lang=lang)

    def stop_immediately(self) -> None:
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
        clean = text.strip()
        if not clean:
            return True

        with self._lock:
            self._stop_event.clear()

            # Caminho principal: ElevenLabs Streaming PCM direto (sem esperar baixar tudo!)
            if self.voice_preset == "elevenlabs":
                res = self._speak_elevenlabs_streaming(clean, lang=lang)
                if res is not None:
                    return res
                # Se não houver API key ou sem rede, cai suavemente para o fallback local abaixo!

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
