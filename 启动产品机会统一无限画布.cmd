@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYEXE=%~dp0runtime\Scripts\python.exe"
set "PRODUCT_OPPORTUNITY_PORT=3101"
rem Keep local ComfyUI ready with the canvas so the first ComfyUI node does not fail.
set "COMFYUI_AUTO_START=true"
set "COMFYUI_START_ON_CANVAS_BOOT=true"
set "COMFYUI_LOCAL_ROOT=E:\comfyUI\ComfyUI_windows_portable"
if not exist "%PYEXE%" (
  echo Required local runtime was not found: %PYEXE%
  pause
  exit /b 1
)
powershell -NoProfile -Command "$listener = Get-NetTCPConnection -LocalPort %PRODUCT_OPPORTUNITY_PORT% -State Listen -ErrorAction SilentlyContinue | Select-Object -First 1; if (-not $listener) { exit 1 }; try { $server = Get-Process -Id $listener.OwningProcess -ErrorAction Stop; $source = Get-Item '%~dp0main.py' -ErrorAction Stop; if ($server.StartTime -lt $source.LastWriteTime) { Stop-Process -Id $server.Id -Force; Start-Sleep -Milliseconds 500; exit 1 } } catch {}; exit 0" >nul 2>&1
if not errorlevel 1 (
  if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260727.1"
  exit /b 0
)
if not "%PRODUCT_OPPORTUNITY_NO_BROWSER%"=="1" start "" "http://127.0.0.1:%PRODUCT_OPPORTUNITY_PORT%/?ui=20260727.1"
"%PYEXE%" main.py