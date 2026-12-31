@echo off
setlocal
cd /d "%~dp0"
title LD13 LED CONTROLLER
python --version >nul 2>&1
if errorlevel 1 (
    echo Python 3.12 nao encontrado. Instale com:
    echo winget install --id Python.Python.3.12 -e
    pause
    exit /b 1
)
python -c "import bleak, pystray, PIL" >nul 2>&1
if errorlevel 1 (
    echo Instalando dependencias...
    python -m pip install -r requirements.txt
    if errorlevel 1 (
        echo Nao foi possivel instalar as dependencias.
        pause
        exit /b 1
    )
)
python ld13.py
if errorlevel 1 pause
