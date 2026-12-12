"""Cliente de terminal em tempo real para conversar e testar o cérebro da Fade."""

from __future__ import annotations

import asyncio
import json
import sys

import httpx
import websockets

API_URL = "http://127.0.0.1:8080"
WS_URL = "ws://127.0.0.1:8080/ws"


async def main() -> None:
    print("=" * 60)
    print("  FADE — Teste Interativo do Cérebro Local (RX 580 Vulkan)")
    print("=" * 60)
    print("Comandos: /think (raciocínio profundo), /voice (modo voz),")
    print("          /private (anônimo), /memories, /remember <fato>,")
    print("          /clear (limpar histórico), /sair")
    print("-" * 60)

    deep_think = False
    voice_mode = True
    private_mode = False

    async with httpx.AsyncClient(timeout=120.0) as client:
        try:
            health = (await client.get(f"{API_URL}/health")).json()
            print(f"[OK] Fade v{health['version']} | GPU: {health['device']} | Memórias: {health['memory_stats']['memories']}\n")
        except Exception as exc:
            print(f"[ERRO] Servidor Fade não está rodando em {API_URL}: {exc}")
            print("Inicie primeiro com: E:\\fade\\scripts\\start_brain.ps1")
            return

        async with websockets.connect(WS_URL) as ws:
            # Consome snapshot inicial
            await ws.recv()

            while True:
                try:
                    user_in = await asyncio.to_thread(input, "\nTK > ")
                except (EOFError, KeyboardInterrupt):
                    print("\nEncerrando chat.")
                    break

                text = user_in.strip()
                if not text:
                    continue
                if text in {"/sair", "/exit", "/quit"}:
                    break
                if text == "/think":
                    deep_think = not deep_think
                    print(f"[Modo Raciocínio Profundo: {'ON' if deep_think else 'OFF'}]")
                    continue
                if text == "/voice":
                    voice_mode = not voice_mode
                    print(f"[Modo Voz (curto/fluido): {'ON' if voice_mode else 'OFF (texto detalhado)'}]")
                    continue
                if text == "/private":
                    private_mode = not private_mode
                    await client.post(f"{API_URL}/mode/private", json={"enabled": private_mode})
                    print(f"[Modo Privado/Anônimo: {'ON (não salva nada)' if private_mode else 'OFF'}]")
                    continue
                if text == "/memories":
                    mems = (await client.get(f"{API_URL}/memories")).json()["items"]
                    print("\n--- Memórias da Fade ---")
                    for m in mems:
                        print(f"  #{m['id']} [{m['category']}|imp={m['importance']}] {m['content']}")
                    continue
                if text.startswith("/remember "):
                    fact = text[len("/remember ") :].strip()
                    saved = (await client.post(f"{API_URL}/memories", json={"content": fact, "category": "tk"})).json()
                    print(f"[Memória salva #{saved['id']}]: {saved['content']}")
                    continue
                if text == "/clear":
                    res = (await client.delete(f"{API_URL}/history")).json()
                    print(f"[Histórico limpo: {res['deleted_messages']} mensagens removidas]")
                    continue

                await ws.send(json.dumps({
                    "type": "chat",
                    "message": text,
                    "voice_mode": voice_mode,
                    "deep_think": deep_think,
                }))

                printed_header = False
                while True:
                    msg = json.loads(await ws.recv())
                    mtype = msg.get("type")
                    if mtype == "token":
                        if not printed_header:
                            print("Fade > ", end="", flush=True)
                            printed_header = True
                        print(msg["text"], end="", flush=True)
                    elif mtype == "assistant_done":
                        if not printed_header and msg.get("text"):
                            print(f"Fade > {msg['text']}", end="")
                        print(
                            f"\n  [emo:{msg['emotion']} | 1º token: {msg['ttft_ms']}ms | total: {msg['total_ms']}ms]"
                        )
                        if msg.get("saved_memories"):
                            for sm in msg["saved_memories"]:
                                print(f"  [+memória #{sm['id']} ({sm['category']}): {sm['content']}]")
                        break
                    elif mtype == "emergency_stop":
                        print(f"\n[PARADA DE EMERGÊNCIA] {msg.get('reason')}")
                        break


if __name__ == "__main__":
    if sys.platform == "win32":
        sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())
