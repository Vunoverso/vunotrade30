@echo off
color 0E
title Vuno Trader 30 - Sistema de Aprendizado

cd /d "%~dp0"

echo [VUNO INSTRUCAO] Inicializando ambiente virtual...
call "%~dp0_BOOTSTRAP_VUNO_TRADER.bat"
if errorlevel 1 (
    echo [ERROR] Bootstrap falhou.
    pause
    exit /b 1
)

echo.
echo ===============================================================================
echo          SISTEMA DE APRENDIZADO E CALIBRACAO - VUNO TRADER 30
echo ===============================================================================
echo.
echo Este processo ira:
echo 1. Analisar com precisao todas as Entradas e Saidas dos ultimos 30 dias.
echo 2. Calibrar matematicamente as pontuacoes do modelo (aprendizado).
echo 3. Persistir os novos pesos e limites ideais no banco de dados.
echo.
pause

echo.
echo [1/2] Analisando relatorio profundo de trades...
call .venv\Scripts\python.exe -m ghost.cli.main trade-report --days 30 --save
echo.

echo [2/2] Iniciando modulo de aprendizado (Calibracao Base)...
call .venv\Scripts\python.exe -m ghost.cli.main calibrate-confluence --days 30 --persist
echo.

echo ===============================================================================
echo Tudo pronto! O robo analisou os resultados e persistiu os novos parametros.
echo ===============================================================================
pause
exit /b 0
