@echo off
chcp 65001 >nul
title Fade — Cadastro de Biometria Vocal (TK)
color 0E

set PYTHONPATH=E:\fade\backend
"E:\fade\.venv\Scripts\python.exe" -m fade_voice.enroll_tk
echo.
pause
