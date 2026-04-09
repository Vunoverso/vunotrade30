@echo off
setlocal
color 0A
title Vuno Trader 30 - Bootstrap

cd /d %~dp0

set "STAMP_FILE=.venv\.bootstrap-complete"
set "FORCE_INSTALL=0"
if /I "%~1"=="--force" set "FORCE_INSTALL=1"

if not exist .venv\Scripts\python.exe goto create_venv
if "%FORCE_INSTALL%"=="1" goto install
if not exist "%STAMP_FILE%" goto install

powershell -NoProfile -ExecutionPolicy Bypass -Command "$stamp = Get-Item '.venv/.bootstrap-complete'; $project = Get-Item 'pyproject.toml'; if ($stamp.LastWriteTimeUtc -lt $project.LastWriteTimeUtc) { exit 1 } else { exit 0 }"
if errorlevel 1 goto install

echo.
echo [VUNO] Ambiente local ja provisionado. Pulando reinstalacao de dependencias.
exit /b 0

:create_venv

echo ================================
echo [VUNO] Criando ambiente virtual local...
echo ================================

where py >nul 2>nul
if %errorlevel%==0 (
    py -3.12 -m venv .venv
) else (
    python -m venv .venv
)

if errorlevel 1 (
    echo [VUNO] Falha ao criar a .venv local.
    exit /b 1
)

:install
call .venv\Scripts\activate.bat
if errorlevel 1 (
    echo [VUNO] Falha ao ativar a .venv local.
    exit /b 1
)

echo.
echo [VUNO] Atualizando pip...
python -m pip install --upgrade pip
if errorlevel 1 exit /b 1

echo.
echo [VUNO] Instalando dependencias locais do projeto...
python -m pip install -e .[dev,mt5]
if errorlevel 1 exit /b 1

echo ok>"%STAMP_FILE%"

echo.
echo [VUNO] Ambiente local pronto.
exit /b 0