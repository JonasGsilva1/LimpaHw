@echo off
setlocal EnableDelayedExpansion
chcp 65001 >nul
title Inicializador NocKit
cd /d "%~dp0"

set "PORTA=8501"
set "LOG_INST=%~dp0logs\instalacao.log"
set "NOCKIT_CACHE=%LOCALAPPDATA%\NocKit"
set "UV_DIR=%NOCKIT_CACHE%\uv"
set "PY_PORTABLE_DIR=%NOCKIT_CACHE%\python312"
set "UV_URL=https://github.com/astral-sh/uv/releases/latest/download/uv-x86_64-pc-windows-msvc.zip"
set "NUGET_PY_URL=https://www.nuget.org/api/v2/package/python/3.12.8"

echo ==============================================================
echo        NOCKIT - Inicializador do Painel Web (Porta %PORTA%)
echo ==============================================================
echo.

if not exist "logs" mkdir "logs"

:: 1. Verifica se ja existe algum processo escutando na porta
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":%PORTA%" ^| findstr "LISTENING"') do (
    echo [OK] O servico NocKit ja esta em execucao ^(PID: %%a^).
    echo Abrindo navegador em http://localhost:%PORTA% ...
    start "" "http://localhost:%PORTA%"
    timeout /t 3 >nul
    exit /b 0
)

:: 2. Ambiente ja pronto? Vai direto para o servidor
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -c "import streamlit, netmiko, paramiko, openpyxl, pandas" >nul 2>&1
    if !errorlevel! equ 0 goto :START_SERVER
)

echo [PRIMEIRA EXECUCAO] Preparando ambiente e instalando dependencias...
echo Isso leva de 1 a 5 minutos apenas na primeira vez neste computador.
echo Detalhes completos sendo gravados em logs\instalacao.log
echo.
> "%LOG_INST%" echo ==== Instalacao NocKit iniciada em %date% %time% ====
>> "%LOG_INST%" echo Pasta: %CD%

:: Evita erros de hardlink em pastas do OneDrive, rede corporativa ou antivirus/EDR
set "UV_NATIVE_TLS=1"
set "UV_LINK_MODE=copy"
set "UV_HTTP_TIMEOUT=120"
set "PIP_DISABLE_PIP_VERSION_CHECK=1"

:: 3. Proxy corporativo: detecta e aplica o proxy configurado no Windows, se houver
call :DETECTAR_PROXY

:: 4. Verifica se existe Python portatil embarcado na pasta do projeto (modo pen-drive/offline)
if exist "python_portatil\tools\python.exe" (
    call :LOG "[INFO] Usando Python portatil local encontrado em python_portatil\..."
    if exist ".venv" rmdir /s /q ".venv"
    "python_portatil\tools\python.exe" -m venv .venv >> "%LOG_INST%" 2>&1
    if exist ".venv\Scripts\python.exe" goto :INSTALAR_PACOTES
)

:: 5. Tenta com o Python ja instalado no PC (somente versao 3.10 ou superior)
set "SYS_PYTHON="
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
if !errorlevel! equ 0 (
    set "SYS_PYTHON=py -3"
) else (
    python -c "import sys; sys.exit(0 if sys.version_info >= (3,10) else 1)" >nul 2>&1
    if !errorlevel! equ 0 set "SYS_PYTHON=python"
)

if defined SYS_PYTHON (
    call :LOG "[1/2] Criando ambiente virtual com o Python do sistema (!SYS_PYTHON!)..."
    if exist ".venv" rmdir /s /q ".venv"
    !SYS_PYTHON! -m venv .venv >> "%LOG_INST%" 2>&1
    if exist ".venv\Scripts\python.exe" goto :INSTALAR_PACOTES
    call :LOG "[AVISO] Falha ao criar .venv com Python do sistema. Tentando modo portatil..."
) else (
    call :LOG "[INFO] Python 3.10+ nao encontrado neste PC. Usando o modo portatil [sem Admin]..."
)

:: 6. Modo portatil A: tenta via gerenciador 'uv'
set "UV_EXE="
if exist "%UV_DIR%\uv.exe" set "UV_EXE=%UV_DIR%\uv.exe"
if not defined UV_EXE if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_EXE=%USERPROFILE%\.local\bin\uv.exe"
if not defined UV_EXE if exist "%USERPROFILE%\.cargo\bin\uv.exe" set "UV_EXE=%USERPROFILE%\.cargo\bin\uv.exe"
if not defined UV_EXE (
    where uv >nul 2>&1
    if !errorlevel! equ 0 set "UV_EXE=uv"
)
if not defined UV_EXE call :BAIXAR_UV

if defined UV_EXE (
    >> "%LOG_INST%" echo uv utilizado: !UV_EXE!
    if exist ".venv" rmdir /s /q ".venv"
    call :LOG "[1/2] Baixando Python portatil 3.12 e criando ambiente .venv via uv..."
    "!UV_EXE!" venv .venv --python 3.12 --seed >> "%LOG_INST%" 2>&1
    if not exist ".venv\Scripts\python.exe" (
        >> "%LOG_INST%" echo Tentando download do Python 3.12 contornando inspecao SSL corporativa...
        "!UV_EXE!" venv .venv --python 3.12 --seed --allow-insecure-host github.com --allow-insecure-host objects.githubusercontent.com --allow-insecure-host release-assets.githubusercontent.com >> "%LOG_INST%" 2>&1
    )
    if exist ".venv\Scripts\python.exe" goto :INSTALAR_PACOTES
    call :LOG "[AVISO] uv nao conseguiu baixar o Python do GitHub [possivel bloqueio de rede]. Tentando fonte alternativa Microsoft NuGet..."
)

:: 7. Modo portatil B (Fallback corporativo sem GitHub): baixa Python 3.12 oficial da PSF via Microsoft NuGet
call :BAIXAR_PYTHON_NUGET
if exist "%PY_PORTABLE_DIR%\tools\python.exe" (
    call :LOG "[1/2] Criando ambiente .venv com Python 3.12 portatil [NuGet]..."
    if exist ".venv" rmdir /s /q ".venv"
    "%PY_PORTABLE_DIR%\tools\python.exe" -m venv .venv >> "%LOG_INST%" 2>&1
    if exist ".venv\Scripts\python.exe" goto :INSTALAR_PACOTES
)

call :LOG "[ERRO] Nao foi possivel obter um interpretador Python 3.10+ neste computador."
goto :FALHA

:: ------------------------------------------------------------------
:INSTALAR_PACOTES
call :LOG "[2/2] Instalando bibliotecas no ambiente .venv..."

:: Caso exista pasta 'pacotes_offline' preparada previamente, instala 100% offline sem internet
if exist "pacotes_offline" (
    call :LOG "[INFO] Pasta pacotes_offline detectada! Instalando localmente sem usar a internet..."
    ".venv\Scripts\python.exe" -m ensurepip --upgrade >> "%LOG_INST%" 2>&1
    ".venv\Scripts\python.exe" -m pip install --no-index --find-links="pacotes_offline" -r requirements.txt --no-warn-script-location >> "%LOG_INST%" 2>&1
    if !errorlevel! equ 0 goto :VERIFICAR
)

:: Camada 1: instala via uv (rapido, certificados nativos do Windows)
if defined UV_EXE (
    "!UV_EXE!" pip install -r requirements.txt --python "%~dp0.venv\Scripts\python.exe" >> "%LOG_INST%" 2>&1
    if !errorlevel! equ 0 goto :VERIFICAR

    :: Camada 2: uv contornando inspecao SSL/TLS de firewall corporativo
    >> "%LOG_INST%" echo Retentando uv pip com allow-insecure-host para firewall corporativo...
    "!UV_EXE!" pip install -r requirements.txt --python "%~dp0.venv\Scripts\python.exe" --allow-insecure-host pypi.org --allow-insecure-host files.pythonhosted.org >> "%LOG_INST%" 2>&1
    if !errorlevel! equ 0 goto :VERIFICAR
)

:: Camada 3: pip padrao dentro do .venv com --trusted-host (maxima compatibilidade com proxy/firewall Windows 10)
call :LOG "[INFO] Tentando instalacao via pip padrao com contorno de certificado SSL..."
".venv\Scripts\python.exe" -m pip --version >nul 2>&1
if !errorlevel! neq 0 (
    ".venv\Scripts\python.exe" -m ensurepip --upgrade >> "%LOG_INST%" 2>&1
)
".venv\Scripts\python.exe" -m pip install --upgrade pip --trusted-host pypi.org --trusted-host files.pythonhosted.org --no-warn-script-location >> "%LOG_INST%" 2>&1
".venv\Scripts\python.exe" -m pip install -r requirements.txt --trusted-host pypi.org --trusted-host files.pythonhosted.org --no-warn-script-location >> "%LOG_INST%" 2>&1
if !errorlevel! neq 0 (
    call :LOG "[ERRO] Falha ao instalar as bibliotecas do requirements.txt."
    goto :FALHA
)

:VERIFICAR
".venv\Scripts\python.exe" -c "import streamlit, netmiko, paramiko, openpyxl, pandas" >> "%LOG_INST%" 2>&1
if !errorlevel! neq 0 (
    call :LOG "[ERRO] As bibliotecas foram instaladas mas nao puderam ser carregadas."
    goto :FALHA
)
call :LOG "[OK] Ambiente pronto!"

:START_SERVER
echo.
echo Iniciando servidor NocKit em segundo plano...
start "NocKit Service" /min cmd /c "".venv\Scripts\python.exe" -m streamlit run app\web_app.py --server.port %PORTA% --server.headless true --browser.gatherUsageStats false > logs\servidor_web.log 2>&1"

echo Aguardando o servidor responder na porta %PORTA%...
set /a TRIES=0
:WAIT_LOOP
set /a TRIES+=1
for /f "tokens=5" %%a in ('netstat -aon ^| findstr ":%PORTA%" ^| findstr "LISTENING"') do (
    echo.
    echo [OK] Servidor ativo ^(PID: %%a^)! Abrindo navegador em http://localhost:%PORTA% ...
    start "" "http://localhost:%PORTA%"
    echo Para encerrar o servico depois, execute "parar_nockit.bat".
    timeout /t 3 >nul
    exit /b 0
)

if !TRIES! lss 30 (
    timeout /t 1 /nobreak >nul
    goto :WAIT_LOOP
)

echo.
echo [ERRO] O servidor nao iniciou na porta %PORTA% dentro do tempo esperado.
if exist "logs\servidor_web.log" (
    echo Detalhes do log ^(logs\servidor_web.log^):
    type "logs\servidor_web.log"
)
echo.
pause
exit /b 1

:: ------------------------------------------------------------------
:FALHA
echo.
echo ==============================================================
echo [ERRO] Nao foi possivel instalar as dependencias automaticamente.
echo ==============================================================
echo Ultimas linhas do log de instalacao:
echo --------------------------------------------------------------
powershell -NoProfile -ExecutionPolicy Bypass -Command "Get-Content -LiteralPath '%LOG_INST%' -Tail 25"
echo --------------------------------------------------------------
echo Log completo salvo em: %LOG_INST%
echo.
echo Alternativa para PC corporativo com internet bloqueada:
echo  1. Em qualquer PC com internet, execute "baixar_pacotes_offline.bat"
echo  2. Copie a pasta do projeto ^(com pacotes_offline e python_portatil^) via rede/pen-drive
echo  3. Execute "iniciar_nockit.bat" novamente ^(instalara 100%% offline sem internet^).
echo.
pause
exit /b 1

:: ------------------------------------------------------------------
:LOG
echo %~1
>> "%LOG_INST%" echo %~1
goto :EOF

:: ------------------------------------------------------------------
:DETECTAR_PROXY
if defined HTTPS_PROXY (
    >> "%LOG_INST%" echo Proxy ja definido no ambiente: %HTTPS_PROXY%
    goto :EOF
)
set "SYS_PROXY="
for /f "usebackq delims=" %%p in (`powershell -NoProfile -ExecutionPolicy Bypass -Command "$u='https://pypi.org'; try { $p=[System.Net.WebRequest]::GetSystemWebProxy().GetProxy([Uri]$u).AbsoluteUri.TrimEnd('/'); if ($p -and $p -ne $u) { $p } } catch {}"`) do set "SYS_PROXY=%%p"
if defined SYS_PROXY (
    set "HTTP_PROXY=!SYS_PROXY!"
    set "HTTPS_PROXY=!SYS_PROXY!"
    call :LOG "[INFO] Proxy corporativo detectado e aplicado: !SYS_PROXY!"
) else (
    >> "%LOG_INST%" echo Nenhum proxy de sistema detectado.
)
goto :EOF

:: ------------------------------------------------------------------
:BAIXAR_ARQUIVO
:: Parametros: %~1 = URL, %~2 = Destino
set "DL_URL=%~1"
set "DL_DST=%~2"
if exist "%DL_DST%" del /q "%DL_DST%" >nul 2>&1

:: Tentativa 1: PowerShell WebClient com credenciais de rede padrao e bypass de inspecao SSL corporativa
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; [Net.ServicePointManager]::ServerCertificateValidationCallback={$true}; $wc=New-Object Net.WebClient; $wc.Proxy=[Net.WebRequest]::GetSystemWebProxy(); $wc.Proxy.Credentials=[Net.CredentialCache]::DefaultNetworkCredentials; $wc.DownloadFile('%DL_URL%','%DL_DST%')" >> "%LOG_INST%" 2>&1
if exist "%DL_DST%" goto :EOF

:: Tentativa 2: curl nativo do Windows 10 com proxy NTLM
curl.exe -L -k --ssl-no-revoke --proxy-ntlm -U : -o "%DL_DST%" "%DL_URL%" >> "%LOG_INST%" 2>&1
if exist "%DL_DST%" goto :EOF

:: Tentativa 3: curl nativo direto
curl.exe -L -k --ssl-no-revoke -o "%DL_DST%" "%DL_URL%" >> "%LOG_INST%" 2>&1
goto :EOF

:: ------------------------------------------------------------------
:BAIXAR_UV
call :LOG "[INFO] Baixando o gerenciador portatil uv..."
if not exist "%UV_DIR%" mkdir "%UV_DIR%"
set "UV_ZIP=%TEMP%\nockit_uv.zip"
call :BAIXAR_ARQUIVO "%UV_URL%" "%UV_ZIP%"

if exist "%UV_ZIP%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%UV_ZIP%' -DestinationPath '%UV_DIR%' -Force" >> "%LOG_INST%" 2>&1
    del /q "%UV_ZIP%" >nul 2>&1
)
for /r "%UV_DIR%" %%f in (uv.exe) do if exist "%%f" set "UV_EXE=%%f"
if defined UV_EXE goto :EOF

:: Tentativa extra: instalador oficial astral.sh
powershell -NoProfile -ExecutionPolicy Bypass -Command "[Net.ServicePointManager]::SecurityProtocol=[Net.SecurityProtocolType]::Tls12; [Net.ServicePointManager]::ServerCertificateValidationCallback={$true}; [Net.WebRequest]::DefaultWebProxy.Credentials=[Net.CredentialCache]::DefaultNetworkCredentials; irm https://astral.sh/uv/install.ps1 | iex" >> "%LOG_INST%" 2>&1
if exist "%USERPROFILE%\.local\bin\uv.exe" set "UV_EXE=%USERPROFILE%\.local\bin\uv.exe"
goto :EOF

:: ------------------------------------------------------------------
:BAIXAR_PYTHON_NUGET
if exist "%PY_PORTABLE_DIR%\tools\python.exe" goto :EOF
call :LOG "[INFO] Baixando Python 3.12 portatil oficial via Microsoft NuGet..."
if not exist "%PY_PORTABLE_DIR%" mkdir "%PY_PORTABLE_DIR%"
set "PY_ZIP=%TEMP%\nockit_py312.zip"
call :BAIXAR_ARQUIVO "%NUGET_PY_URL%" "%PY_ZIP%"

if exist "%PY_ZIP%" (
    powershell -NoProfile -ExecutionPolicy Bypass -Command "Expand-Archive -LiteralPath '%PY_ZIP%' -DestinationPath '%PY_PORTABLE_DIR%' -Force" >> "%LOG_INST%" 2>&1
    del /q "%PY_ZIP%" >nul 2>&1
)
goto :EOF
