@echo off
setlocal
cd /d "%~dp0"
title Gerar LD13 LED CONTROLLER
python --version >nul 2>&1
if errorlevel 1 (
    echo Python 3.12 nao encontrado.
    pause
    exit /b 1
)
echo Instalando dependencias de compilacao...
python -m pip install -r requirements.txt pyinstaller
if errorlevel 1 goto :erro
echo Criando o executavel Windows...
python -m PyInstaller --noconfirm --clean --onefile --windowed --name "LD13 LED CONTROLLER" --collect-submodules bleak --collect-submodules pystray ld13.py
if errorlevel 1 goto :erro
echo.
echo Executavel criado em:
echo %CD%\dist\LD13 LED CONTROLLER.exe
explorer "%CD%\dist"
pause
exit /b 0
:erro
echo Falha. Confira a mensagem acima.
pause
exit /b 1
