"""Smoke test automatizado do Módulo 1.1 (Cérebro da Fade + Vulkan + Memória + Modo Privado)."""

from __future__ import annotations

import asyncio
import sys

import httpx

API = "http://127.0.0.1:8080"


async def run_tests() -> None:
    async with httpx.AsyncClient(timeout=120.0) as client:
        # 1. Health
        h = (await client.get(f"{API}/health")).json()
        print("[1/5] HEALTH:", h["name"], h["version"], "| llm_ready:", h["llm_ready"], "| device:", h["device"])
        assert h["llm_ready"] is True, "LLM local não está pronto!"

        # 2. Conversa de apresentação (Modo Voz rápido)
        r1 = (await client.post(
            f"{API}/chat",
            json={"message": "Fala tu Fade! Acabou de acordar no meu PC, se apresenta rapidinho.", "voice_mode": True},
        )).json()
        print(f"[2/5] VOICE GREETING (emo={r1['emotion']}, ttft={r1['ttft_ms']}ms, total={r1['total_ms']}ms):")
        print("     ", r1["reply"])
        assert len(r1["reply"]) > 5

        # 3. Teste de domínio (FL Studio 24 + música)
        r2 = (await client.post(
            f"{API}/chat",
            json={"message": "Tô fazendo um beat trap em D menor no FL Studio 24, qual progressão rápida de 4 acordes casa bem?", "voice_mode": True},
        )).json()
        print(f"[3/5] MUSIC / FL STUDIO (emo={r2['emotion']}, ttft={r2['ttft_ms']}ms, total={r2['total_ms']}ms):")
        print("     ", r2["reply"])
        assert len(r2["reply"]) > 10

        # 4. Teste Modo Privado (não pode gravar histórico)
        hist_before = len((await client.get(f"{API}/history")).json()["items"])
        await client.post(f"{API}/mode/private", json={"enabled": True})
        r3 = (await client.post(
            f"{API}/chat",
            json={"message": "Segredo de teste em modo privado: código 9999.", "voice_mode": True},
        )).json()
        await client.post(f"{API}/mode/private", json={"enabled": False})
        hist_after = len((await client.get(f"{API}/history")).json()["items"])
        print(f"[4/5] PRIVATE MODE: hist_before={hist_before}, hist_after={hist_after}, reply={r3['reply'][:80]}...")
        assert hist_before == hist_after, "Modo privado vazou mensagem para o histórico!"

        # 5. Limpa histórico do teste para deixar o banco limpinho para o TK
        cleared = (await client.delete(f"{API}/history")).json()
        print(f"[5/5] CLEANUP: {cleared}")
        print("\n=== TODOS OS TESTES DO MÓDULO 1.1 PASSARAM! ===")


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(run_tests())
