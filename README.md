# Fade — Assistente Pessoal 3D Local & Híbrida

Assistente pessoal criada sob medida para **TK** no Windows 11, com processamento local acelerado por **Vulkan (AMD Radeon RX 580 8 GB)**, voz em tempo real com biometria vocal, avatar 3D VRM transparente e borda LED RGB reativa no monitor.

## Estrutura de Pastas (`E:\fade`)

- `backend/` — Cérebro único em Python (FastAPI + WebSocket, pipeline de voz local, biometria vocal, memória unificada, ferramentas de PC, engenharia de software e música).
- `frontend/` — App desktop leve (Electron + Three.js / `@pixiv/three-vrm`) contendo:
  - Janela transparente do **avatar 3D VRM** (mini humana).
  - Overlay click-through da **borda LED RGB (5 px)** no monitor.
  - **Dashboard** de controle fixado na barra de tarefas.
- `config/` — Configurações principais (`fade.config.json`).
- `models/` — Modelos locais (não versionados no Git): `llm/`, `stt/`, `tts/`, `speaker/`, `avatar/`.
- `tools/` — Ferramentas portáteis (`llama-cpp` Vulkan, `node`, `ffmpeg`).
- `data/` — Memória unificada SQLite e índice RAG local (privado, não versionado no Git).
- `docs/` — Documentação técnica e guias de uso.

## Comandos Principais (em construção — Fase 0/1)

- Ativação por voz: **"fala tu fade"** (somente voz do TK)
- Confirmação de ações sensíveis: **"fé fé"**
- Parada de emergência: **"fade pare tudo"**

## Hardware Alvo

- Windows 11 Pro · Ryzen 5 4500 (6C/12T) · 16 GB RAM · AMD Radeon RX 580 8 GB (Vulkan)
- DAW principal: **FL Studio 24**
