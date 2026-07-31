[CmdletBinding()]
param()

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $repoRoot "runtime-portable\python.exe"
$uv = Join-Path $repoRoot "tools\bin\uv.exe"
$agentRoot = Join-Path $repoRoot "hermes-agent"
$venv = Join-Path $agentRoot ".venv"
$venvPython = Join-Path $venv "Scripts\python.exe"
$hermesCmd = Join-Path $venv "Scripts\hermes.cmd"
$wheelhouse = Join-Path $agentRoot "wheelhouse"
$requirements = Join-Path $agentRoot "requirements-genmap-core.txt"
$uvCache = Join-Path $agentRoot ".uv-cache"
$localAppData = Join-Path $repoRoot "data\genmap-local-appdata"
$hermesHome = Join-Path $localAppData "hermes"
$tempRoot = Join-Path $hermesHome "tmp"

foreach ($requiredPath in @($python, $uv, $agentRoot, $wheelhouse, $requirements)) {
    if (-not (Test-Path -LiteralPath $requiredPath)) {
        throw "GenMap Hermes package is incomplete: $requiredPath"
    }
}

New-Item -ItemType Directory -Force -Path $uvCache, $localAppData, $hermesHome, $tempRoot | Out-Null
$env:UV_CACHE_DIR = $uvCache
$env:LOCALAPPDATA = $localAppData
Remove-Item Env:HERMES_HOME -ErrorAction SilentlyContinue
$env:TEMP = $tempRoot
$env:TMP = $tempRoot

if (-not (Test-Path -LiteralPath $venvPython -PathType Leaf)) {
    & $uv venv --python $python $venv
    if ($LASTEXITCODE -ne 0) {
        throw "Could not create the bundled Hermes virtual environment."
    }
}

& $uv pip install --python $venvPython --no-index --find-links $wheelhouse --require-hashes -r $requirements
if ($LASTEXITCODE -ne 0) {
    throw "Could not install the bundled Hermes dependencies from wheelhouse."
}

$wrapper = @'
@echo off
setlocal DisableDelayedExpansion
set "AGENT_ROOT=%~dp0..\.."
set "PYTHONPATH=%AGENT_ROOT%;%PYTHONPATH%"
"%~dp0python.exe" -m hermes_cli.main %*
exit /b %ERRORLEVEL%
'@
Set-Content -LiteralPath $hermesCmd -Value $wrapper -Encoding ascii -NoNewline

& $hermesCmd --version
if ($LASTEXITCODE -ne 0) {
    throw "The bundled Hermes CLI did not start."
}

& (Join-Path $PSScriptRoot "Install-GenMap-HermesProfiles.ps1") -HermesCli $hermesCmd
if ($LASTEXITCODE -ne 0) {
    throw "The bundled Hermes CLI started, but GenMap role installation failed."
}

Write-Host "Bundled Hermes Agent is ready: $hermesCmd"
