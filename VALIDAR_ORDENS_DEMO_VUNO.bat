@echo off
color 0A
title Vuno Trader 30 - Validacao Demo com Live Orders

cd /d %~dp0

:: ============================================================
:: SIMBOLOS — deve coincidir com os do INICIAR_VUNO_TRADER.bat
:: ============================================================
set "SYMBOLS=EURUSD GBPUSD USDJPY AUDUSD USDCAD USDCHF NZDUSD"

call "%~dp0_BOOTSTRAP_VUNO_TRADER.bat"
if errorlevel 1 exit /b 1

call .venv\Scripts\activate.bat
if errorlevel 1 exit /b 1

echo.
echo ================================
echo [VUNO] Preflight antes da validacao demo...
echo ================================

python -m ghost.cli.main --log-level ERROR preflight-live --telegram-test > data\preflight_live_output.json
type data\preflight_live_output.json
if errorlevel 1 (
    echo.
    echo [VUNO] Preflight falhou. A validacao com live-orders foi abortada.
    pause
    exit /b 1
)

echo.
echo ================================
echo [VUNO] Rodando validacao com live-orders na demo...
echo ================================

python -m ghost.cli.main --log-level ERROR run-once --live-orders --symbols %SYMBOLS% > data\run_once_live_validation_output.json
type data\run_once_live_validation_output.json
if errorlevel 1 (
    echo.
    echo [VUNO] A validacao live-demo falhou.
    pause
    exit /b 1
)

echo.
echo [VUNO] Validacao live-demo concluida.
pause