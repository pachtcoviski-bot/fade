@echo off
chcp 65001 >nul
title Fade — Ativar Voz Integrada (100%% Sincronizada)
color 0D

echo Garantindo que o servidor unificado da Fade (Voz + Avatar 3D + LED RGB) esteja rodando...
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"

if errorlevel 1 (
    echo Iniciando servidor unificado da Fade na RX 580 Vulkan...
    start "Fade Core Server" /min cmd /c "set FADE_ENABLE_VOICE=1 && set PYTHONPATH=E:\fade\backend && cd /d E:\fade\backend && E:\fade\.venv\Scripts\python.exe -m uvicorn fade_core.main:app --host 127.0.0.1 --port 8080"
    powershell -NoProfile -Command "for ($i=0; $i -lt 90; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"
) else (
    powershell -NoProfile -Command "Invoke-RestMethod -Method Post -Uri 'http://127.0.0.1:8080/voice/start' -TimeoutSec 10 | ConvertTo-Json"
)

echo.
echo Voz integrada ATIVA! Diga "fala tu fade" para conversar.
echo (Para ver avatar 3D, borda LED RGB 5px e painel, use iniciar_fade.bat)
pause
