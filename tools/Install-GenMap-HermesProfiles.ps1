[CmdletBinding()]
param(
    [string]$HermesCli = "",
    [switch]$RemoveLegacyProfiles
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
$localAppData = Join-Path $repoRoot "data\genmap-local-appdata"
$hermesHome = Join-Path $localAppData "hermes"
$tempRoot = Join-Path $hermesHome "tmp"
New-Item -ItemType Directory -Force -Path $localAppData, $hermesHome, $tempRoot | Out-Null
$env:LOCALAPPDATA = $localAppData
Remove-Item Env:HERMES_HOME -ErrorAction SilentlyContinue
$env:TEMP = $tempRoot
$env:TMP = $tempRoot
if (-not $HermesCli) {
    $HermesCli = Join-Path $repoRoot "hermes-agent\.venv\Scripts\hermes.cmd"
}
if (-not (Test-Path -LiteralPath $HermesCli -PathType Leaf)) {
    throw "Hermes CLI was not found. Run Install-GenMap-HermesAgent.ps1 first, or pass -HermesCli with the Hermes command path."
}

$profilesRoot = Join-Path $hermesHome "profiles"
New-Item -ItemType Directory -Force -Path $profilesRoot | Out-Null
foreach ($profileId in @("dataops", "visualops", "productops")) {
    $source = Join-Path $repoRoot "hermes-profiles\$profileId"
    $target = Join-Path $profilesRoot $profileId
    if (-not (Test-Path -LiteralPath $source -PathType Container)) {
        throw "Bundled Hermes profile is missing: $source"
    }
    New-Item -ItemType Directory -Force -Path $target | Out-Null
    Get-ChildItem -LiteralPath $source -Force | ForEach-Object {
        Copy-Item -LiteralPath $_.FullName -Destination $target -Recurse -Force
    }
    $template = Join-Path $target ".env.template"
    $envFile = Join-Path $target ".env"
    if ((Test-Path -LiteralPath $template -PathType Leaf) -and -not (Test-Path -LiteralPath $envFile -PathType Leaf)) {
        Copy-Item -LiteralPath $template -Destination $envFile
    }
}

if ($RemoveLegacyProfiles) {
    foreach ($legacyProfileId in @("launchassets", "listingops", "productdefinition", "marketresearch", "datareview", "promotiontest", "growthlead", "pm")) {
        $legacyTarget = Join-Path $profilesRoot $legacyProfileId
        if (Test-Path -LiteralPath $legacyTarget -PathType Container) {
            Remove-Item -LiteralPath $legacyTarget -Recurse -Force
        }
    }
}

Write-Host "GenMap Hermes roles are ready. Configure your provider API key locally before running a role."
