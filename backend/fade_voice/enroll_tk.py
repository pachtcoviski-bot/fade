"""Cadastro interativo da biometria vocal do TK (somente a voz do TK controla a Fade)."""

from __future__ import annotations

import sys
import time

import numpy as np
import sounddevice as sd

from fade_voice.speaker_id import SpeakerVerifier

SAMPLE_RATE = 16000
PHRASES = [
    ("Frase 1/4", "Fala tu Fade, tudo certo por aí hoje?"),
    ("Frase 2/4", "Fé fé, pode confirmar e executar esse comando agora."),
    ("Frase 3/4", "Fade, me ajuda a montar uma progressão nova no FL Studio 24."),
    ("Frase 4/4", "A Fade só responde aos comandos da minha voz e de mais ninguém."),
]


def trim_silence(audio: np.ndarray, threshold_ratio: float = 0.08) -> np.ndarray:
    """Remove silêncio das pontas para alinhar o cadastro ao áudio recortado pelo Silero VAD."""
    abs_a = np.abs(audio)
    peak = float(np.max(abs_a)) if audio.size else 0.0
    if peak < 1e-4:
        return audio
    mask = abs_a > (peak * threshold_ratio)
    idx = np.where(mask)[0]
    if idx.size < 3200:
        return audio
    pad = int(0.15 * SAMPLE_RATE)
    start = max(0, int(idx[0]) - pad)
    end = min(len(audio), int(idx[-1]) + pad)
    return audio[start:end]


def record_clip(seconds: float = 4.0) -> np.ndarray:
    print(f"   [GRAVANDO {seconds:.0f}s... fale agora!]")
    audio = sd.rec(int(seconds * SAMPLE_RATE), samplerate=SAMPLE_RATE, channels=1, dtype="float32")
    sd.wait()
    print("   [OK! Gravação capturada.]")
    return trim_silence(audio.flatten())


def main() -> None:
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")

    print("=" * 64)
    print("   CADASTRO DE BIOMETRIA VOCAL DA FADE — PERFIL DO TK")
    print("=" * 64)
    print("Vou gravar 4 frases curtas com seu microfone para a Fade")
    print("reconhecer EXCLUSIVAMENTE a sua voz.")
    print(f"Microfone ativo: {sd.query_devices(kind='input')['name']}")
    print("-" * 64)

    verifier = SpeakerVerifier()
    clips = []

    for label, text in PHRASES:
        print(f"\n{label}: leia em voz natural -> \"{text}\"")
        input("   Aperte ENTER quando estiver pronto para falar...")
        time.sleep(0.25)
        clip = record_clip(4.0)
        rms = float(np.sqrt(np.mean(clip * clip)))
        if rms < 0.003:
            print("   [AVISO] Áudio muito baixo! Vamos repetir essa frase falando um pouco mais perto do mic.")
            input("   Aperte ENTER para tentar novamente...")
            clip = record_clip(4.0)
        clips.append(clip)

    print("\nCalculando assinatura vocal do TK...")
    meta = verifier.enroll(clips, sample_rate=SAMPLE_RATE)
    print("=" * 64)
    print("  BIOMETRIA VOCAL DO TK SALVA COM SUCESSO!")
    print(f"  Consistência entre frases: {meta['intra_scores']}")
    print(f"  Limiar calibrado automático: {meta['suggested_threshold']}")
    print("=" * 64)


if __name__ == "__main__":
    main()
