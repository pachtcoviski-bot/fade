@echo off
chcp 65001 >nul
title Fade — Assistente Pessoal 3D (Iniciando...)

echo [1/2] Verificando cerebro e voz local da Fade...
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"

if errorlevel 1 (
    echo Subindo servidor unificado da Fade (RX 580 Vulkan + Voz Local)...
    start "Fade Core Server" /min cmd /c "set FADE_ENABLE_VOICE=1 && set PYTHONPATH=E:\fade\backend && cd /d E:\fade\backend && E:\fade\.venv\Scripts\python.exe -m uvicorn fade_core.main:app --host 127.0.0.1 --port 8080"
    powershell -NoProfile -Command "for ($i=0; $i -lt 90; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"
) else (
    echo Servidor ja estava ativo! Garantindo voz local ligada...
    powershell -NoProfile -Command "try { Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8080/voice/start' -TimeoutSec 5 | Out-Null } catch {}"
)

echo [2/2] Abrindo Mini Humana 3D + Borda LED RGB 5px + Dashboard...
set PATH=E:\fade\tools\node;%PATH%
cd /d E:\fade\frontend
start "" "E:\fade\frontend\node_modules\.bin\electron.cmd" .
