@echo off
setlocal
cd /d "%~dp0"

if not exist ".venv\Scripts\python.exe" (
  echo The local Python runtime was not found.
  echo Please run the project setup again.
  pause
  exit /b 1
)

echo Starting Infinite Canvas at http://127.0.0.1:3000/
echo Keep this window open while using the app. Close it to stop the local service.
echo.
".venv\Scripts\python.exe" "_codex_local_runner.py"

if errorlevel 1 (
  echo.
  echo Infinite Canvas stopped with an error.
  pause
)
