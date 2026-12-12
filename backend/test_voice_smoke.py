"""Smoke test end-to-end do Módulo 1.2 (Kokoro TTS -> Resample -> Silero VAD + WeSpeaker Biometria + Whisper STT)."""

from __future__ import annotations

import sys
import time

import numpy as np
import sherpa_onnx
from scipy.signal import resample_poly

from fade_core.config import load_config
from fade_voice.pipeline import SILERO_VAD_PATH
from fade_voice.speaker_id import SpeakerVerifier
from fade_voice.stt import LocalSTT, is_confirm_phrase, is_emergency_stop, match_wake_phrase
from fade_voice.tts import LocalTTS


def main() -> None:
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")

    cfg = load_config()

    # 1. Kokoro TTS (PT-BR + multilíngue)
    print("[1/4] Testando Kokoro TTS (100% local)...")
    t0 = time.perf_counter()
    tts = LocalTTS()
    samples_24k, sr = tts.synthesize("Fala tu Fade, tudo certo no FL Studio?", lang="pt-br")
    tts_ms = (time.perf_counter() - t0) * 1000.0
    dur = len(samples_24k) / sr
    print(f"      PT-BR OK: {dur:.2f}s de áudio @ {sr}Hz gerado em {tts_ms:.0f}ms")
    assert dur > 0.8

    # Testa EN/FR rapidamente
    for lang, sample_txt in [("en", "Ready to code, TK."), ("fr", "Salut TK, tout va bien.")]:
        s_l, sr_l = tts.synthesize(sample_txt, lang=lang)
        assert len(s_l) > sr_l * 0.4
    print("      Multilíngue (PT/EN/FR) OK!")

    # Resample 24k -> 16k para alimentar VAD, Biometria e Whisper
    samples_16k = resample_poly(samples_24k, 16000, sr).astype(np.float32)

    # 2. Silero VAD
    print("[2/4] Testando Silero VAD...")
    vad_cfg = sherpa_onnx.VadModelConfig()
    vad_cfg.silero_vad.model = str(SILERO_VAD_PATH)
    vad_cfg.silero_vad.threshold = 0.45
    vad_cfg.silero_vad.min_silence_duration = 0.3
    vad_cfg.silero_vad.min_speech_duration = 0.2
    vad_cfg.sample_rate = 16000
    vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=15.0)
    padded = np.concatenate([samples_16k, np.zeros(16000, dtype=np.float32)])
    for i in range(0, len(padded), 512):
        chunk = padded[i : i + 512]
        if len(chunk) == 512:
            vad.accept_waveform(chunk)
    vad.flush()
    segs = []
    while not vad.empty():
        segs.append(np.asarray(vad.front.samples, dtype=np.float32))
        vad.pop()
    print(f"      Silero VAD OK: {len(segs)} segmento(s) de fala detectado(s)")
    assert len(segs) >= 1

    # 3. Biometria Vocal (WeSpeaker ResNet34)
    print("[3/4] Testando Biometria Vocal (WeSpeaker ResNet34)...")
    verifier = SpeakerVerifier()
    emb1 = verifier.extract_embedding(samples_16k, sample_rate=16000)
    samples_2, sr2 = tts.synthesize("Fé fé, pode mandar ver no código agora.", lang="pt-br")
    samples_2_16k = resample_poly(samples_2, 16000, sr2).astype(np.float32)
    emb2 = verifier.extract_embedding(samples_2_16k, sample_rate=16000)
    same_voice_sim = float(np.dot(emb1, emb2))
    noise = np.random.default_rng(42).normal(0, 0.05, size=32000).astype(np.float32)
    emb_noise = verifier.extract_embedding(noise, sample_rate=16000)
    noise_sim = float(np.dot(emb1, emb_noise))
    print(f"      Mesma voz (mesma locutora): {same_voice_sim:.3f} | Ruído diferente: {noise_sim:.3f}")
    assert same_voice_sim > 0.65 and same_voice_sim > noise_sim + 0.3

    # 4. Faster-Whisper STT + Wake Word / Confirmação / Emergência
    print("[4/4] Testando Faster-Whisper STT (int8 CPU) + Wake Word...")
    stt = LocalSTT(cfg.voice.stt, cfg.voice)
    t1 = time.perf_counter()
    text, lang = stt.transcribe(samples_16k, language=None)
    stt_ms = (time.perf_counter() - t1) * 1000.0
    print(f"      STT ({stt_ms:.0f}ms | lang={lang}): \"{text}\"")
    woke, rem = match_wake_phrase(text)
    print(f"      Wake Word match: {woke} | Restante: \"{rem}\"")
    assert woke is True, f"Wake word não detectada em: {text}"
    assert is_confirm_phrase("Fé fé, manda ver") is True
    assert is_emergency_stop("Fade pare tudo agora!", cfg.voice.emergency_stop_phrases) is True

    print("\n=== TODOS OS TESTES DO MÓDULO 1.2 (VOZ 100% LOCAL) PASSARAM! ===")


if __name__ == "__main__":
    main()
