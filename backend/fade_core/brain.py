"""Orquestrador principal do cérebro único da Fade."""

from __future__ import annotations

import time
from typing import Any, Awaitable, Callable, Dict, List, Optional

from .config import FadeConfig
from .llm_manager import LocalLlmManager
from .memory import UnifiedMemory
from .persona import VALID_EMOTIONS, build_system_prompt, parse_response_tags
from .state import EventHub, FadeState


class FadeBrain:
    """Conecta memória unificada, personalidade, LLM local Vulkan e eventos em tempo real."""

    def __init__(
        self,
        cfg: FadeConfig,
        memory: UnifiedMemory,
        llm: LocalLlmManager,
        hub: EventHub,
    ) -> None:
        self.cfg = cfg
        self.memory = memory
        self.llm = llm
        self.hub = hub

    def _is_emergency_phrase(self, text: str) -> bool:
        low = text.strip().lower()
        return any(p.lower() in low for p in self.cfg.voice.emergency_stop_phrases)

    async def chat(
        self,
        user_text: str,
        *,
        voice_mode: bool = True,
        deep_think: bool = False,
        keep_speaking_state: bool = False,
        on_token: Optional[Callable[[str], Awaitable[None]]] = None,
    ) -> Dict[str, Any]:
        """Executa um turno completo de conversa com streaming, emoção e memória."""
        text = user_text.strip()
        if not text:
            return {"reply": "", "emotion": "neutral", "saved_memories": [], "ttft_ms": 0, "total_ms": 0}

        if self._is_emergency_phrase(text):
            await self.hub.emergency_stop("Comando verbal de parada de emergência")
            return {
                "reply": "Tudo parado na hora, TK.",
                "emotion": "focused",
                "saved_memories": [],
                "cancelled": True,
                "ttft_ms": 0,
                "total_ms": 0,
            }

        self.hub.clear_cancel()
        private = self.hub.private_mode
        t0 = time.perf_counter()
        ttft_ms: Optional[float] = None

        await self.hub.set_state(FadeState.THINKING, emotion="thinking")
        await self.hub.broadcast({"type": "user_message", "text": text, "private": private})

        memories = self.memory.recall_relevant(text, limit=8)
        system_prompt = build_system_prompt(
            self.cfg,
            memories=memories,
            voice_mode=voice_mode,
            private_mode=private,
        )

        messages: List[Dict[str, str]] = [{"role": "system", "content": system_prompt}]
        for msg in self.memory.get_recent_messages(limit=8 if voice_mode else 12):
            messages.append({"role": msg["role"], "content": msg["content"]})
        messages.append({"role": "user", "content": text})

        raw_chunks: List[str] = []
        detected_emotion = "neutral"
        emotion_sent = False
        prefix_buf = ""
        in_remember_tag = False

        try:
            async for tok in self.llm.stream_chat(
                messages,
                hub=self.hub,
                deep_think=deep_think,
                max_tokens=320 if voice_mode and not deep_think else 1024,
            ):
                if ttft_ms is None:
                    ttft_ms = (time.perf_counter() - t0) * 1000.0
                raw_chunks.append(tok)

                # Detecção rápida da tag [emo:xxx] no início para o avatar reagir sem atraso
                if not emotion_sent:
                    prefix_buf += tok
                    if "]" in prefix_buf and "[emo:" in prefix_buf:
                        start = prefix_buf.find("[emo:") + 5
                        end = prefix_buf.find("]", start)
                        if end != -1:
                            cand = prefix_buf[start:end].strip().lower()
                            if cand in VALID_EMOTIONS:
                                detected_emotion = cand
                            remainder = prefix_buf[end + 1 :].lstrip()
                            emotion_sent = True
                            await self.hub.set_state(FadeState.SPEAKING, emotion=detected_emotion)
                            if remainder and "[remember" not in remainder:
                                await self.hub.broadcast({"type": "token", "text": remainder})
                                if on_token:
                                    await on_token(remainder)
                    elif len(prefix_buf) > 24 and "[emo:" not in prefix_buf:
                        emotion_sent = True
                        await self.hub.set_state(FadeState.SPEAKING, emotion="neutral")
                        await self.hub.broadcast({"type": "token", "text": prefix_buf})
                        if on_token:
                            await on_token(prefix_buf)
                else:
                    if "[remember" in tok:
                        in_remember_tag = True
                    if not in_remember_tag:
                        await self.hub.broadcast({"type": "token", "text": tok})
                        if on_token:
                            await on_token(tok)
                    if "[/remember]" in tok:
                        in_remember_tag = False

            raw_full = "".join(raw_chunks)
            clean_reply, parsed_emo, learned = parse_response_tags(raw_full, voice_mode=voice_mode)
            final_emotion = parsed_emo if parsed_emo != "neutral" else detected_emotion

            saved_memories: List[Dict[str, Any]] = []
            if not private and not self.hub.is_cancelled:
                self.memory.add_message("user", text)
                self.memory.add_message("assistant", clean_reply, emotion=final_emotion)
                for cat, fact in learned:
                    saved_memories.append(self.memory.add_memory(fact, category=cat, importance=3))

            total_ms = (time.perf_counter() - t0) * 1000.0
            await self.hub.broadcast({
                "type": "assistant_done",
                "text": clean_reply,
                "emotion": final_emotion,
                "saved_memories": saved_memories,
                "ttft_ms": round(ttft_ms or 0.0, 1),
                "total_ms": round(total_ms, 1),
                "cancelled": self.hub.is_cancelled,
            })
            if not keep_speaking_state:
                await self.hub.set_state(FadeState.IDLE, emotion=final_emotion)

            return {
                "reply": clean_reply,
                "emotion": final_emotion,
                "saved_memories": saved_memories,
                "ttft_ms": round(ttft_ms or 0.0, 1),
                "total_ms": round(total_ms, 1),
                "cancelled": self.hub.is_cancelled,
                "private_mode": private,
            }
        except Exception as exc:
            await self.hub.set_state(FadeState.ERROR, emotion="concerned", detail=str(exc))
            raise
