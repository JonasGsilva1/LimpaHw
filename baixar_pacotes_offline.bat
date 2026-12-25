@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
title Preparador de Pacotes Offline - NocKit
cd /d "%~dp0"

echo ==============================================================
echo    NOCKIT - Baixar Python Portatil + Pacotes para Uso Offline
echo ==============================================================
echo Execute este script em um PC com acesso livre a internet para
echo gerar as pastas "python_portatil" e "pacotes_offline".
echo Depois basta copiar a pasta inteira do projeto para o PC
echo corporativo e rodar "iniciar_nockit.bat" ^(sem precisar de internet^).
echo.

if not exist "python_portatil\tools\python.exe" (
    echo [1/2] Baixando Python 3.12.8 portatil oficial ^(Microsoft NuGet^)...
    if not exist "python_portatil" mkdir "python_portatil"
    set "PY_ZIP=%TEMP%\nockit_offline_py312.zip"
    curl.exe -L -o "!PY_ZIP!" "https://www.nuget.org/api/v2/package/python/3.12.8"
    if not exist "!PY_ZIP!" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; Invoke-WebRequest -Uri 'https://www.nuget.org/api/v2/package/python/3.12.8' -OutFile '!PY_ZIP!'"
    )
    if exist "!PY_ZIP!" (
        powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '!PY_ZIP!' -DestinationPath 'python_portatil' -Force"
        del /q "!PY_ZIP!" >nul 2>&1
    )
)

if not exist "python_portatil\tools\python.exe" (
    echo [ERRO] Nao foi possivel baixar o Python portatil. Verifique a conexao com a internet.
    pause
    exit /b 1
)

echo [2/2] Baixando todas as bibliotecas ^(wheels Windows x64^) em pacotes_offline\...
if not exist "pacotes_offline" mkdir "pacotes_offline"
"python_portatil\tools\python.exe" -m ensurepip --upgrade
"python_portatil\tools\python.exe" -m pip install --upgrade pip
"python_portatil\tools\python.exe" -m pip download -r requirements.txt -d "pacotes_offline"

if !errorlevel! neq 0 (
    echo.
    echo [ERRO] Falha ao baixar um ou mais pacotes.
    pause
    exit /b 1
)

echo.
echo ==============================================================
echo [OK] Pacotes offline prontos!
echo Agora voce pode copiar a pasta inteira do projeto para o PC
echo corporativo ^(Windows 10/11^) e clicar em "iniciar_nockit.bat".
echo ==============================================================
pause
