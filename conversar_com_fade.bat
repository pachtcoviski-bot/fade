@echo off
chcp 65001 >nul
title Fade — Chat Local (RX 580 Vulkan)
color 0B

echo Verificando servidor da Fade...
powershell -NoProfile -Command "try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } else { exit 1 } } catch { exit 1 }"

if errorlevel 1 (
    echo Iniciando o cerebro da Fade na RX 580 Vulkan... aguarde ~15 segundos...
    start "Fade Brain Server" /min powershell -NoProfile -ExecutionPolicy Bypass -File "E:\fade\scripts\start_brain.ps1"
    powershell -NoProfile -Command "for ($i=0; $i -lt 90; $i++) { try { $r = Invoke-WebRequest -Uri 'http://127.0.0.1:8080/health' -UseBasicParsing -TimeoutSec 2; if ($r.StatusCode -eq 200) { exit 0 } } catch {}; Start-Sleep -Seconds 1 }; exit 1"
)

"E:\fade\.venv\Scripts\python.exe" "E:\fade\backend\cli_chat.py"
pause
