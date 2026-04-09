@echo off
color 0E
title Vuno Trader 30 - Dashboard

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
echo [VUNO] Abrindo dashboard textual...
echo ================================

python -m ghost.cli.main --log-level ERROR dashboard
pause