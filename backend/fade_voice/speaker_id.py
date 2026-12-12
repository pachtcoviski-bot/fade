"""Biometria vocal 100% local via sherpa-onnx (WeSpeaker ResNet34) — somente a voz do TK."""

from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path
from typing import List, Optional, Tuple

import numpy as np
import sherpa_onnx

from fade_core.config import PROJECT_ROOT

SPEAKER_MODEL_PATH = PROJECT_ROOT / "models" / "speaker" / "wespeaker_en_voxceleb_resnet34.onnx"
VOICEPRINT_PATH = PROJECT_ROOT / "data" / "memory" / "tk_voiceprint.npy"
VOICEPRINT_META_PATH = PROJECT_ROOT / "data" / "memory" / "tk_voiceprint.json"


class SpeakerVerifier:
    """Extrai embeddings vocais e garante que apenas a voz do TK comande a Fade."""

    def __init__(
        self,
        model_path: Path | None = None,
        voiceprint_path: Path | None = None,
        threshold: float = 0.50,
        short_threshold: float = 0.42,
        num_threads: int = 2,
    ) -> None:
        self.model_path = model_path or SPEAKER_MODEL_PATH
        self.voiceprint_path = voiceprint_path or VOICEPRINT_PATH
        self.threshold = threshold
        self.short_threshold = short_threshold

        if not self.model_path.exists():
            raise FileNotFoundError(f"Modelo de biometria vocal não encontrado: {self.model_path}")

        cfg = sherpa_onnx.SpeakerEmbeddingExtractorConfig(
            model=str(self.model_path),
            num_threads=num_threads,
            debug=False,
            provider="cpu",
        )
        self._extractor = sherpa_onnx.SpeakerEmbeddingExtractor(cfg)
        self._reference: Optional[np.ndarray] = self._load_voiceprint()

    @property
    def is_enrolled(self) -> bool:
        return self._reference is not None

    def _load_voiceprint(self) -> Optional[np.ndarray]:
        if not self.voiceprint_path.exists():
            return None
        vec = np.load(str(self.voiceprint_path)).astype(np.float32)
        norm = np.linalg.norm(vec)
        return (vec / norm) if norm > 1e-8 else None

    def reload(self) -> bool:
        self._reference = self._load_voiceprint()
        return self.is_enrolled

    def extract_embedding(self, audio_16k: np.ndarray, sample_rate: int = 16000) -> np.ndarray:
        """Calcula o vetor normalizado L2 da voz presente no áudio (16 kHz mono float32)."""
        samples = np.asarray(audio_16k, dtype=np.float32).flatten()
        stream = self._extractor.create_stream()
        stream.accept_waveform(sample_rate=sample_rate, waveform=samples)
        stream.input_finished()
        if not self._extractor.is_ready(stream):
            raise ValueError("Áudio curto demais para extrair biometria vocal.")
        emb = np.array(self._extractor.compute(stream), dtype=np.float32)
        norm = np.linalg.norm(emb)
        if norm < 1e-8:
            raise ValueError("Embedding vocal inválido (silêncio).")
        return emb / norm

    def enroll(self, audio_samples: List[np.ndarray], sample_rate: int = 16000) -> dict:
        """Gera e salva a assinatura vocal oficial do TK a partir de múltiplas frases."""
        if not audio_samples:
            raise ValueError("Forneça ao menos uma gravação de voz.")

        embeddings = [self.extract_embedding(a, sample_rate=sample_rate) for a in audio_samples]
        avg = np.mean(np.stack(embeddings, axis=0), axis=0)
        avg = avg / (np.linalg.norm(avg) + 1e-8)

        # Mede consistência interna entre as gravações do próprio TK
        intra_scores = [float(np.dot(e, avg)) for e in embeddings]
        min_intra = min(intra_scores)
        # Limiar equilibrado para WeSpeaker ResNet34 (frases curtas caem ~0.25-0.35 em relação a clipes de 4s)
        suggested_threshold = round(max(0.45, min(0.55, min_intra - 0.30)), 2)
        short_threshold = round(max(0.38, suggested_threshold - 0.08), 2)

        self.voiceprint_path.parent.mkdir(parents=True, exist_ok=True)
        np.save(str(self.voiceprint_path), avg.astype(np.float32))
        meta = {
            "user": "TK",
            "samples": len(embeddings),
            "intra_scores": [round(s, 4) for s in intra_scores],
            "suggested_threshold": suggested_threshold,
            "short_threshold": short_threshold,
            "updated_at": datetime.now(timezone.utc).isoformat(),
        }
        VOICEPRINT_META_PATH.write_text(json.dumps(meta, indent=2, ensure_ascii=False), encoding="utf-8")
        self._reference = avg
        self.threshold = suggested_threshold
        self.short_threshold = short_threshold
        return meta

    def verify(self, audio_16k: np.ndarray, sample_rate: int = 16000) -> Tuple[bool, float]:
        """
        Compara a voz captada com a assinatura vocal do TK.
        Ajusta o limiar para falas curtas (< 2.2s, como 'fala tu fade' ou 'fé fé').
        Retorna: (eh_o_tk, similaridade_cosseno).
        """
        if self._reference is None:
            return False, 0.0
        if VOICEPRINT_META_PATH.exists():
            try:
                meta = json.loads(VOICEPRINT_META_PATH.read_text(encoding="utf-8"))
                self.threshold = float(meta.get("suggested_threshold", self.threshold))
                self.short_threshold = float(meta.get("short_threshold", max(0.38, self.threshold - 0.08)))
            except Exception:
                pass
        samples = np.asarray(audio_16k, dtype=np.float32).flatten()
        duration_sec = len(samples) / float(sample_rate)
        active_threshold = self.short_threshold if duration_sec < 2.2 else self.threshold
        try:
            emb = self.extract_embedding(samples, sample_rate=sample_rate)
        except ValueError:
            return False, 0.0
        score = float(np.dot(emb, self._reference))
        return score >= active_threshold, round(score, 4)
