@echo off
color 0B
title Vuno Trader 30 - Retreino Inteligencia Artificial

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
echo                RETREINO DE MACHINE LEARNING E WALK-FORWARD
echo ===============================================================================
echo.
echo Esse script vai rodar os modulos matematicos das Fase 2 e Fase 5:
echo 1. Analisar os Trades com precisao (WIN/LOSS reais)
echo 2. Treinar um modelo Inteligente de ML (Basline/LightGBM)
echo 3. Rodar os testes de Walk-Forward rigorosos na maquina.
echo 4. Atualizar o Modelo no banco (Shadow ou Challenger).
echo.
pause

echo.
echo [1/2] Rodando Fase 2 - Promoter (Walk-Forward Real)...
call .venv\Scripts\python.exe scripts\fase2_run_promoter.py --asset-class FOREX
echo.
pause

echo.
echo [2/2] Rodando Fase 5 - Retreino Automatico Completo...
call .venv\Scripts\python.exe scripts\fase5_auto_retrain.py --data-dir data --min-samples 10
echo.

echo ===============================================================================
echo Treinamento concluido! O modelo aprendeu com suas entradas e saidas.
echo ===============================================================================
pause
exit /b 0
