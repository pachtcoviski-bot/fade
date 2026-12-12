@echo off
chcp 65001 >nul
title Fade — Voz em Tempo Real (100%% Local)
color 0D

set PYTHONPATH=E:\fade\backend
"E:\fade\.venv\Scripts\python.exe" "E:\fade\backend\run_voice.py"
echo.
pause
