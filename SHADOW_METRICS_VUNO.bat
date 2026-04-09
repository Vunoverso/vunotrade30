@echo off
color 0D
title Vuno Trader 30 - Metricas Shadow Mode (Modo Sombra)

cd /d "%~dp0"

echo [VUNO] Inicializando ambiente virtual...
call "%~dp0_BOOTSTRAP_VUNO_TRADER.bat"
if errorlevel 1 (
    echo [ERROR] Bootstrap falhou.
    pause
    exit /b 1
)

echo.
echo ===============================================================================
echo               ANALISE SHADOW MODE (MODO SOMBRA) - FASE 1
echo ===============================================================================
echo.
echo Este script (fase1_shadow_metrics.py) avalia as operacoes gravadas no "Modo Sombra".
echo Ele cruza o que a maquina PENSOU em fazer com os rotulos reais (WIN/LOSS) 
echo e calcula com precisao:
echo.
echo - Correlacao de Spearman (Existe vantagem/edge?)
echo - Lift (As operacoes mais confiaveis acertam mais?)
echo - Erro Medio de Calibracao
echo.
pause

echo.
echo Analisando banco de dados...
echo.
call .venv\Scripts\python.exe scripts\fase1_shadow_metrics.py

echo.
echo ===============================================================================
echo Fim da inspecao Shadow Mode!
echo ===============================================================================
pause
exit /b 0
