@echo off
color 0A
title Vuno Trader 30 - Runtime Seguro

cd /d %~dp0

:: ============================================================
:: SIMBOLOS OPERADOS (edite aqui para adicionar ou remover pares)
:: Disponiveis: EURUSD GBPUSD USDJPY AUDUSD USDCAD USDCHF NZDUSD
::              BTCUSD ETHUSD BNBUSD XRPUSD ADAUSD
:: ============================================================
set "SYMBOLS=EURUSD GBPUSD USDJPY AUDUSD USDCAD USDCHF NZDUSD"

set "VALIDATE_LIVE_DEMO=0"
if /I "%~1"=="--live-demo" set "VALIDATE_LIVE_DEMO=1"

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
echo [VUNO] Validando ambiente antes do loop...
echo ================================

python -m ghost.cli.main --log-level ERROR preflight-live --telegram-test > data\preflight_live_output.json
type data\preflight_live_output.json
if errorlevel 1 (
    echo.
    echo [VUNO] Preflight falhou. Corrija o ambiente antes de iniciar o loop.
    echo [VUNO] Se o MT5 pedir login, confirme a conta demo e tente novamente.
    findstr /C:"Authorization failed" data\preflight_live_output.json >nul
    if not errorlevel 1 (
        echo [VUNO] O terminal MT5 perdeu autorizacao. Isso nao significa criar nova conta demo.
        echo [VUNO] Significa apenas fazer login novamente na conta demo existente ou preencher MT5_PASSWORD no .env.
    )
    pause
    exit /b 1
)

echo.
echo ================================
echo [VUNO] Executando run-once controlado...
echo ================================

python -m ghost.cli.main --log-level ERROR run-once --symbols %SYMBOLS% > data\run_once_output.json
type data\run_once_output.json
if errorlevel 1 (
    echo.
    echo [VUNO] O run-once controlado falhou. O loop continuo nao sera iniciado.
    pause
    exit /b 1
)

if "%VALIDATE_LIVE_DEMO%"=="1" (
    echo.
    echo ================================
    echo [VUNO] Validando caminho com live-orders na conta demo...
    echo ================================

    python -m ghost.cli.main --log-level ERROR run-once --live-orders --symbols %SYMBOLS% > data\run_once_live_validation_output.json
    type data\run_once_live_validation_output.json
    if errorlevel 1 (
        echo.
        echo [VUNO] A validacao com live-orders falhou. O loop continuo nao sera iniciado.
        pause
        exit /b 1
    )
)

:loop
echo.
echo ================================
echo [VUNO] Iniciando engine em modo seguro...
echo ================================

python -m ghost.cli.main --log-level INFO run --symbols %SYMBOLS%

echo.
echo [VUNO] Engine encerrado ou reiniciado pelo sistema.
echo [VUNO] Nova tentativa em 5 segundos...
timeout /t 5 >nul
goto loop