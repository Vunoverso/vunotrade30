@echo off
color 0A
title Vuno Trader 30 - Ambiente

cd /d %~dp0

call "%~dp0_BOOTSTRAP_VUNO_TRADER.bat"
if errorlevel 1 (
    echo [VUNO] Bootstrap falhou.
    pause
    exit /b 1
)

start "Vuno Trader 30" cmd /k "cd /d %~dp0 && call .venv\Scripts\activate.bat && echo. && echo [VUNO] Ambiente ativado em %CD% && echo [VUNO] Use python -m ghost.cli.main --help para listar os comandos."
exit /b 0