@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYEXE=%~dp0runtime-portable\python.exe"
set "PRODUCT_OPPORTUNITY_PORT=3101"
set "LOCALAPPDATA=%~dp0data\genmap-local-appdata"
set "HERMES_HOME="
set "TEMP=%LOCALAPPDATA%\hermes\tmp"
set "TMP=%TEMP%"
set "HERMES_CLI_PATH=%~dp0hermes-agent\.venv\Scripts\hermes.cmd"

if not exist "%PYEXE%" (
  echo Portable runtime was not found: %PYEXE%
  echo Please download the complete GitHub project folder, including runtime-portable.
  pause
  exit /b 1
)

"%PYEXE%" -c "import fastapi, uvicorn, httpx, PIL" >nul 2>&1
if errorlevel 1 (
  echo Portable runtime is incomplete. Please download the complete project again.
  pause
  exit /b 1
)

if not exist "%HERMES_CLI_PATH%" (
  echo Preparing the bundled Hermes Agent from offline dependencies...
  powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\Install-GenMap-HermesAgent.ps1"
  if errorlevel 1 (
    echo Hermes Agent setup failed. The canvas was not started because its local agent is unavailable.
    pause
    exit /b 1
  )
)

powershell -NoProfile -Command "$listener = Get-NetTCPConnection -LocalPort %PRODUCT_OPPORTUNITY_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($listener) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
  if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260731.hermes"
  exit /b 0
)

if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260731.hermes"
"%PYEXE%" main.py
