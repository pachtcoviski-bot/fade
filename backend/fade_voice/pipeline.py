"""Pipeline de voz em tempo real da Fade: Silero VAD + Barge-in + Biometria + Whisper + Kokoro."""

from __future__ import annotations

import asyncio
import queue
import time
from pathlib import Path
from typing import Optional

import numpy as np
import sherpa_onnx
import sounddevice as sd

from fade_core.brain import FadeBrain
from fade_core.config import PROJECT_ROOT, FadeConfig
from fade_core.persona import sanitize_for_speech
from fade_core.state import EventHub, FadeState

from .speaker_id import SpeakerVerifier
from .stt import (
    LocalSTT,
    is_emergency_stop,
    is_sleep_phrase,
    match_wake_phrase,
)
from .tts import LocalTTS, SentenceSplitter, StreamingSpeechQueue

SILERO_VAD_PATH = PROJECT_ROOT / "models" / "speaker" / "silero_vad.onnx"
SAMPLE_RATE = 16000
FRAME_SAMPLES = 512  # 32 ms @ 16 kHz (exigido pelo Silero VAD)
ACTIVE_WINDOW_SECONDS = 60.0


class FadeVoicePipeline:
    """Escuta contínua local com wake word 'fala tu fade', biometria exclusiva do TK e interrupção natural."""

    def __init__(
        self,
        cfg: FadeConfig,
        brain: FadeBrain,
        hub: EventHub,
        *,
        require_wake_word: bool = True,
    ) -> None:
        self.cfg = cfg
        self.brain = brain
        self.hub = hub
        self.require_wake_word = require_wake_word

        self._loop: Optional[asyncio.AbstractEventLoop] = None
        self._running = False
        self._audio_q: "queue.Queue[np.ndarray]" = queue.Queue(maxsize=200)
        self._active_until: float = 0.0
        self._current_speech_queue: Optional[StreamingSpeechQueue] = None
        self._current_turn_task: Optional[asyncio.Task] = None

        # Inicializa modelos 100% locais em CPU
        print("[VOZ] Carregando Silero VAD...")
        if not SILERO_VAD_PATH.exists():
            raise FileNotFoundError(f"Silero VAD não encontrado em {SILERO_VAD_PATH}")
        vad_cfg = sherpa_onnx.VadModelConfig()
        vad_cfg.silero_vad.model = str(SILERO_VAD_PATH)
        vad_cfg.silero_vad.threshold = 0.50
        vad_cfg.silero_vad.min_silence_duration = 0.30
        vad_cfg.silero_vad.min_speech_duration = 0.22
        vad_cfg.silero_vad.max_speech_duration = 18.0
        vad_cfg.sample_rate = SAMPLE_RATE
        self._vad = sherpa_onnx.VoiceActivityDetector(vad_cfg, buffer_size_in_seconds=30.0)

        print("[VOZ] Carregando Biometria Vocal (WeSpeaker ResNet34)...")
        self.speaker = SpeakerVerifier(threshold=cfg.voice.speaker_similarity_threshold)

        print("[VOZ] Carregando STT local (faster-whisper)...")
        self.stt = LocalSTT(cfg.voice.stt, cfg.voice)

        print(f"[VOZ] Carregando TTS ({cfg.voice.tts.voice_preset} + fallback offline Helena/Kokoro)...")
        self.tts = LocalTTS(
            voice_preset=cfg.voice.tts.voice_preset,
            elevenlabs_voice_id=cfg.voice.tts.elevenlabs_voice_id,
            elevenlabs_model_id=cfg.voice.tts.elevenlabs_model_id,
            on_audio_level=self._on_tts_audio_level,
        )

        self._barge_in_frames = 0
        self._barge_in_rms_threshold = 0.14  # Só interrompe com fala firme de perto (ignora eco do fone/caixas)
        self._was_speaking = False

    def _on_tts_audio_level(self, rms: float) -> None:
        """Envia amplitude de voz em tempo real para o lip-sync do avatar 3D via WebSocket."""
        if self._loop and self._loop.is_running():
            asyncio.run_coroutine_threadsafe(
                self.hub.broadcast({"type": "audio_level", "rms": round(rms, 4)}),
                self._loop,
            )

    def _mic_callback(self, indata, _frames, _time_info, status) -> None:
        if status:
            pass
        chunk = np.asarray(indata[:, 0], dtype=np.float32).copy()
        try:
            self._audio_q.put_nowait(chunk)
        except queue.Full:
            pass

    async def _trigger_barge_in(self) -> None:
        """Interrompe a Fade imediatamente quando TK fala por cima dela."""
        print("[VOZ] Interrupção natural (barge-in) detectada! Calando Fade...")
        if self._current_speech_queue:
            self._current_speech_queue.cancel()
        self.tts.stop_immediately()
        self.hub._cancel_event.set()
        if self._current_turn_task and not self._current_turn_task.done():
            self._current_turn_task.cancel()
        self._active_until = time.monotonic() + ACTIVE_WINDOW_SECONDS
        await self.hub.set_state(FadeState.LISTENING, emotion="neutral")

    async def _handle_utterance(self, samples: np.ndarray) -> None:
        """Processa um trecho de fala capturado pelo Silero VAD."""
        t_start = time.perf_counter()

        # 1. Biometria vocal obrigatória (somente a voz do TK executa comandos)
        if self.cfg.voice.speaker_verification_required:
            if not self.speaker.is_enrolled:
                self.speaker.reload()
            if self.speaker.is_enrolled:
                dur_s = len(samples) / float(SAMPLE_RATE)
                lim = self.speaker.short_threshold if dur_s < 2.2 else self.speaker.threshold
                is_tk, score = await asyncio.to_thread(self.speaker.verify, samples, SAMPLE_RATE)
                if not is_tk:
                    print(f"[BIOMETRIA] Voz ignorada ({dur_s:.1f}s | score={score:.3f} < limiar={lim:.2f})")
                    await self.hub.set_state(FadeState.IDLE, emotion="neutral")
                    return
                print(f"[BIOMETRIA] TK verificado ({dur_s:.1f}s | score={score:.3f} >= limiar={lim:.2f})")
            else:
                print("[BIOMETRIA] AVISO: Voz do TK ainda não cadastrada (rode cadastrar_voz_tk.bat). Prosseguindo em modo aberto.")

        # Acende a borda RGB em modo THINKING imediatamente ao validar a voz do TK
        await self.hub.set_state(FadeState.THINKING, emotion="thinking")

        # 2. Transcrição local (faster-whisper)
        text, detected_lang = await asyncio.to_thread(self.stt.transcribe, samples, None)
        if not text or len(text.strip()) < 2:
            await self.hub.set_state(FadeState.IDLE, emotion="neutral")
            return
        stt_ms = (time.perf_counter() - t_start) * 1000.0
        print(f"[STT {stt_ms:.0f}ms | {detected_lang}] TK: {text}")

        # 3. Parada de emergência (funciona em qualquer estado)
        if is_emergency_stop(text, self.cfg.voice.emergency_stop_phrases):
            if self._current_speech_queue:
                self._current_speech_queue.cancel()
            self.tts.stop_immediately()
            await self.hub.emergency_stop("Comando de voz de emergência do TK")
            self._active_until = 0.0
            await self.tts.speak_async("Tudo parado na hora, TK.", lang="pt-br")
            return

        # 4. Verifica Wake Word ("fala tu fade") ou janela de conversa ativa
        now = time.monotonic()
        in_active_window = now < self._active_until
        woke, remainder = match_wake_phrase(text, self.cfg.voice.wake_phrase)

        if self.require_wake_word and not in_active_window and not woke:
            # Em standby: ignora falas que não chamaram "fala tu fade"
            print(f'[STANDBY] Aguardando "{self.cfg.voice.wake_phrase}" (ouviu: "{text}")')
            await self.hub.set_state(FadeState.IDLE, emotion="neutral")
            return

        if woke:
            self._active_until = now + ACTIVE_WINDOW_SECONDS
            if not remainder:
                # TK chamou só "fala tu fade": responde rápido e abre janela de escuta
                await self.hub.set_state(FadeState.SPEAKING, emotion="amused")
                await self.tts.speak_async("Fala, TK! Tô na escuta.", lang="pt-br")
                await self.hub.set_state(FadeState.LISTENING, emotion="happy")
                self._active_until = time.monotonic() + ACTIVE_WINDOW_SECONDS
                return
            user_prompt = remainder
        else:
            if is_sleep_phrase(text):
                self._active_until = 0.0
                await self.hub.set_state(FadeState.SPEAKING, emotion="happy")
                await self.tts.speak_async("Beleza, TK! Qualquer coisa é só mandar um fala tu Fade.", lang="pt-br")
                await self.hub.set_state(FadeState.IDLE, emotion="neutral")
                return
            user_prompt = text
            self._active_until = now + ACTIVE_WINDOW_SECONDS

        # 5. Envia ao cérebro da Fade com streaming frase-a-frase direto para o Kokoro TTS
        tts_lang = detected_lang if detected_lang in {"pt", "en", "fr", "ja"} else "pt-br"
        splitter = SentenceSplitter()
        speech_q = StreamingSpeechQueue(self.tts)
        self._current_speech_queue = speech_q
        speech_q.start()

        async def on_token(tok: str) -> None:
            for sent in splitter.push(tok):
                clean_s = sanitize_for_speech(sent)
                if clean_s:
                    speech_q.enqueue(clean_s, lang=tts_lang)

        try:
            res = await self.brain.chat(
                user_prompt,
                voice_mode=True,
                deep_think=False,
                keep_speaking_state=True,
                on_token=on_token,
            )
            tail = splitter.flush()
            if tail and not self.hub.is_cancelled:
                clean_tail = sanitize_for_speech(tail)
                if clean_tail:
                    speech_q.enqueue(clean_tail, lang=tts_lang)
            await asyncio.to_thread(speech_q.finish)
            print(
                f"[FADE] emo={res.get('emotion')} | 1º tok={res.get('ttft_ms')}ms | total={res.get('total_ms')}ms | {res.get('reply')}"
            )
            self._active_until = time.monotonic() + ACTIVE_WINDOW_SECONDS
            await self.hub.set_state(FadeState.LISTENING, emotion=res.get("emotion", "neutral"))
        except asyncio.CancelledError:
            speech_q.cancel()
        finally:
            self._current_speech_queue = None

    async def run_forever(self) -> None:
        """Loop principal de captura do microfone + VAD + Barge-in."""
        self._loop = asyncio.get_running_loop()
        self._running = True
        in_dev = sd.query_devices(kind="input")["name"]
        print("=" * 64)
        print("  FADE VOZ 100% LOCAL ATIVA!")
        print(f"  Microfone: {in_dev}")
        print(f"  Ativação: \"{self.cfg.voice.wake_phrase}\"")
        print(f"  Biometria TK cadastrada: {'SIM' if self.speaker.is_enrolled else 'NÃO (rode cadastrar_voz_tk.bat)'}")
        print("=" * 64)

        await self.hub.set_state(FadeState.IDLE, emotion="neutral")

        with sd.InputStream(
            samplerate=SAMPLE_RATE,
            channels=1,
            dtype="float32",
            blocksize=FRAME_SAMPLES,
            callback=self._mic_callback,
        ):
            while self._running:
                try:
                    frame = await asyncio.to_thread(self._audio_q.get, True, 0.1)
                except queue.Empty:
                    # Volta visualmente para IDLE se a janela de conversa ativa expirou
                    if self.hub.state == FadeState.LISTENING and time.monotonic() >= self._active_until:
                        await self.hub.set_state(FadeState.IDLE, emotion="neutral")
                    continue

                # Detecção de interrupção natural (barge-in) enquanto a Fade está falando
                if self.tts.is_speaking:
                    self._was_speaking = True
                    if self.cfg.voice.barge_in_enabled:
                        rms = float(np.sqrt(np.mean(frame * frame)))
                        if rms >= self._barge_in_rms_threshold:
                            self._barge_in_frames += 1
                            # ~384 ms contínuos de fala firme por cima da Fade -> corta na hora!
                            if self._barge_in_frames >= 12:
                                self._barge_in_frames = 0
                                self._vad.reset()
                                await self._trigger_barge_in()
                        else:
                            self._barge_in_frames = max(0, self._barge_in_frames - 1)
                    # NÃO alimenta o VAD com o eco da própria Fade enquanto ela fala!
                    continue

                # Limpa qualquer resíduo de eco do VAD assim que a Fade termina de falar
                if self._was_speaking:
                    self._was_speaking = False
                    self._barge_in_frames = 0
                    self._vad.reset()
                    continue

                self._barge_in_frames = 0
                self._vad.accept_waveform(frame)

                if self._vad.is_speech_detected() and self.hub.state == FadeState.IDLE:
                    await self.hub.set_state(FadeState.LISTENING, emotion="neutral")

                while not self._vad.empty():
                    seg = self._vad.front
                    samples = np.asarray(seg.samples, dtype=np.float32)
                    self._vad.pop()
                    # Ignora se o turno anterior ainda está rodando (evita empilhar falas)
                    if self._current_turn_task and not self._current_turn_task.done():
                        continue
                    self._current_turn_task = asyncio.create_task(self._handle_utterance(samples))

    def stop(self) -> None:
        self._running = False
        if self._current_speech_queue:
            self._current_speech_queue.cancel()
        self.tts.stop_immediately()
