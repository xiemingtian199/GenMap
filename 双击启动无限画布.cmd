@echo off
setlocal EnableExtensions
chcp 65001 >nul
cd /d "%~dp0"

set "PYEXE=%~dp0runtime\python\python.exe"
if not exist "%PYEXE%" set "PYEXE=%~dp0.venv\Scripts\python.exe"

if not exist "%PYEXE%" (
  echo.
  echo [错误] 未找到可用的 Python 运行环境。
  echo 请使用完整的“可复制本机版”文件夹，不要只复制其中一部分文件。
  echo.
  pause
  exit /b 1
)

"%PYEXE%" -c "import fastapi, uvicorn, httpx, PIL" >nul 2>&1
if errorlevel 1 (
  echo.
  echo [错误] Python 运行环境不完整，请重新复制完整文件夹。
  echo.
  pause
  exit /b 1
)

echo 正在启动 Infinite Canvas...
echo 浏览器将自动打开 http://127.0.0.1:3000/
echo 使用期间请保持此窗口开启。
echo.
"%PYEXE%" "_codex_local_runner.py"

if errorlevel 1 (
  echo.
  echo Infinite Canvas 已停止。请将本窗口内容截图后排查。
  pause
)
