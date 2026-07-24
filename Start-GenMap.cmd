@echo off
setlocal EnableExtensions
cd /d "%~dp0"

set "PYEXE=%~dp0runtime-portable\python.exe"
set "PRODUCT_OPPORTUNITY_PORT=3101"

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

powershell -NoProfile -Command "$listener = Get-NetTCPConnection -LocalPort %PRODUCT_OPPORTUNITY_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if ($listener) { exit 0 } else { exit 1 }" >nul 2>&1
if not errorlevel 1 (
  if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260724.8"
  exit /b 0
)

if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260724.8"
"%PYEXE%" main.py
