# Inicia o servidor do cérebro da Fade (FastAPI + llama-server Vulkan)
$ErrorActionPreference = "Stop"
Set-Location "E:\fade\backend"
& "E:\fade\.venv\Scripts\python.exe" -m uvicorn fade_core.main:app --host 127.0.0.1 --port 8080
