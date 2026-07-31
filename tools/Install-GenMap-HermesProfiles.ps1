[CmdletBinding()]
param(
    [string]$HermesCli = ""
)

$ErrorActionPreference = "Stop"
$repoRoot = Split-Path -Parent $PSScriptRoot
if (-not $HermesCli) {
    $HermesCli = Join-Path $env:LOCALAPPDATA "hermes\hermes-agent\venv\Scripts\hermes.exe"
}
if (-not (Test-Path -LiteralPath $HermesCli -PathType Leaf)) {
    throw "Hermes CLI was not found. Install Hermes Agent first, or pass -HermesCli with the hermes.exe path."
}

$profilesRoot = Join-Path $env:LOCALAPPDATA "hermes\profiles"
foreach ($profileId in @("dataops", "visualops", "productops")) {
    $source = Join-Path $repoRoot "hermes-profiles\$profileId"
    $target = Join-Path $profilesRoot $profileId
    $manifest = Join-Path $target "distribution.yaml"
    if ((Test-Path -LiteralPath $target -PathType Container) -and (Test-Path -LiteralPath $manifest -PathType Leaf)) {
        & $HermesCli profile update $profileId --yes
    } else {
        & $HermesCli profile install $source --name $profileId --alias --yes
    }
    if ($LASTEXITCODE -ne 0) {
        throw "Hermes profile $profileId installation or update failed."
    }
}

# Retire the eight former GenMap roles so the local Hermes profile list and the
# canvas integration stay aligned with the three-role model.
foreach ($legacyProfileId in @("launchassets", "listingops", "productdefinition", "marketresearch", "datareview", "promotiontest", "growthlead", "pm")) {
    $legacyTarget = Join-Path $profilesRoot $legacyProfileId
    if (-not (Test-Path -LiteralPath $legacyTarget -PathType Container)) {
        continue
    }
    & $HermesCli profile delete $legacyProfileId --yes
    if ($LASTEXITCODE -ne 0) {
        throw "Hermes legacy profile $legacyProfileId could not be deleted."
    }
}

Write-Host "GenMap Hermes roles are ready. Configure HENGPURA_API_KEY locally before running a role."
