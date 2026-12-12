"""Ponto de entrada standalone para rodar a Fade por voz integrada ao cérebro Vulkan."""

from __future__ import annotations

import asyncio
import sys

from fade_core.brain import FadeBrain
from fade_core.config import load_config
from fade_core.llm_manager import LocalLlmManager
from fade_core.memory import UnifiedMemory
from fade_core.state import EventHub
from fade_voice.pipeline import FadeVoicePipeline


async def main() -> None:
    cfg = load_config()
    memory = UnifiedMemory()
    hub = EventHub()
    llm = LocalLlmManager(cfg.llm.local)

    print("[FADE] Conectando/iniciando cérebro local na RX 580 Vulkan...")
    info = await llm.ensure_started()
    print(f"[FADE] Cérebro pronto: {info}")

    brain = FadeBrain(cfg=cfg, memory=memory, llm=llm, hub=hub)
    voice = FadeVoicePipeline(cfg=cfg, brain=brain, hub=hub, require_wake_word=True)

    try:
        await voice.run_forever()
    except KeyboardInterrupt:
        print("\n[FADE] Encerrando voz...")
    finally:
        voice.stop()
        await llm.stop()


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
