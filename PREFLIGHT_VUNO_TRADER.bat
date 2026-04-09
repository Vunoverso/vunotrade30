@echo off
color 0B
title Vuno Trader 30 - Preflight

cd /d %~dp0

call "%~dp0_BOOTSTRAP_VUNO_TRADER.bat"
if errorlevel 1 (
    echo [VUNO] Bootstrap falhou.
    pause
    exit /b 1
)

call .venv\Scripts\activate.bat
if errorlevel 1 exit /b 1

echo.
echo ================================
echo [VUNO] Executando preflight local...
echo ================================

python -m ghost.cli.main --log-level ERROR preflight-live --telegram-test > data\preflight_live_output.json
type data\preflight_live_output.json
exit /b %errorlevel%