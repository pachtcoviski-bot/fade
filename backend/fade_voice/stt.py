"""Reconhecimento de fala 100% local (faster-whisper int8 CPU) + detecção de wake word e comandos."""

from __future__ import annotations

import re
import unicodedata
from pathlib import Path
from typing import Tuple

import numpy as np
from faster_whisper import WhisperModel

from fade_core.config import SttConfig, VoiceConfig


def _normalize(text: str) -> str:
    nfkd = unicodedata.normalize("NFKD", text.lower())
    no_accents = "".join(ch for ch in nfkd if not unicodedata.combining(ch))
    cleaned = re.sub(r"[^a-z0-9\s]", " ", no_accents)
    return re.sub(r"\s+", " ", cleaned).strip()


# Variações fonéticas comuns que o Whisper transcreve para "fala tu fade" em PT-BR
_WAKE_PATTERNS = [
    r"\bfala\s+tu\s+(?:fade|feide|feid|feed|feite|feit|fede|fadi|feidi|fei|fe)\b",
    r"\bfala\s+tudo\s+(?:fade|feide|feid|feed)\b",
    r"\bfalatu\s+(?:fade|feide|feid|feed)\b",
]
_WAKE_RE = re.compile("|".join(_WAKE_PATTERNS), re.IGNORECASE)

_CONFIRM_RE = re.compile(r"\bfe\s+fe\b|\bfefe\b", re.IGNORECASE)
_SLEEP_RE = re.compile(
    r"\b(valeu fade|obrigado fade|pode descansar|tchau fade|ate mais fade|silencio fade)\b",
    re.IGNORECASE,
)


def match_wake_phrase(text: str, custom_wake: str = "fala tu fade") -> Tuple[bool, str]:
    """
    Verifica se o texto contém a frase de ativação 'fala tu fade' (ou variação fonética).
    Retorna (ativou, comando_restante_sem_wake_word).
    """
    norm = _normalize(text)
    if not norm:
        return False, ""

    m = _WAKE_RE.search(norm)
    if not m:
        custom_norm = _normalize(custom_wake)
        idx = norm.find(custom_norm)
        if idx == -1:
            return False, ""
        remainder = (norm[:idx] + " " + norm[idx + len(custom_norm) :]).strip()
        return True, remainder

    # Preserva texto original após o match aproximado quando possível
    end_words = len(norm[: m.end()].split())
    orig_words = text.strip().split()
    remainder = " ".join(orig_words[end_words:]).lstrip(" ,.:;!?-").strip()
    return True, remainder


def is_confirm_phrase(text: str, custom_confirm: str = "fé fé") -> bool:
    norm = _normalize(text)
    return bool(_CONFIRM_RE.search(norm) or (_normalize(custom_confirm) in norm))


def is_sleep_phrase(text: str) -> bool:
    return bool(_SLEEP_RE.search(_normalize(text)))


def is_emergency_stop(text: str, phrases: list[str]) -> bool:
    norm = _normalize(text)
    return any(_normalize(p) in norm for p in phrases)


class LocalSTT:
    """Wrapper offline-first do faster-whisper otimizado para CPU (int8)."""

    def __init__(self, cfg: SttConfig, voice_cfg: VoiceConfig) -> None:
        self.cfg = cfg
        self.voice_cfg = voice_cfg
        Path(cfg.models_dir).mkdir(parents=True, exist_ok=True)
        self._model = WhisperModel(
            cfg.model,
            device=cfg.device,
            compute_type=cfg.compute_type,
            cpu_threads=10,
            download_root=cfg.models_dir,
        )
        self.default_language: str | None = "pt"
        self._initial_prompt = (
            f"{voice_cfg.wake_phrase}, {voice_cfg.confirm_phrase}, TK, Fade, FL Studio 24, Waves, Python, Git."
        )

    def transcribe(self, audio_16k: np.ndarray, language: str | None = None) -> Tuple[str, str]:
        """
        Transcreve áudio float32 16 kHz mono.
        Retorna: (texto, codigo_idioma_detectado).
        """
        if audio_16k.size < 1600:  # < 0.1s
            return "", "pt"

        audio = np.asarray(audio_16k, dtype=np.float32)
        lang_hint = language if language is not None else self.default_language
        segments, info = self._model.transcribe(
            audio,
            language=lang_hint,
            beam_size=2,
            best_of=1,
            vad_filter=False,  # Já filtramos via Silero VAD em tempo real
            condition_on_previous_text=False,
            initial_prompt=self._initial_prompt,
        )
        text = " ".join(seg.text.strip() for seg in segments).strip()
        lang = getattr(info, "language", None) or "pt"
        return text, lang
