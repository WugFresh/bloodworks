# 1-command source build on Windows x64: install pinned Blood toolchain,
# fetch packages, compile thin-LTO release EXE, and run offline smoke checks.
# Usage: .\ops\build.ps1 [-App bsf]
[CmdletBinding()]
param(
    [ValidatePattern('^[a-z][a-z0-9_]*$')]
    [string]$App = 'bsf'
)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-StrictMode -Version Latest

Push-Location "$PSScriptRoot/.."
$oldHome = $env:BSF_HOME
$smoke = [IO.Directory]::CreateTempSubdirectory()
try {
    $versionFile = "apps/$App/VERSION"
    if (!(Test-Path -LiteralPath $versionFile -PathType Leaf)) {
        throw "Unknown app: $App"
    }
    $version = (Get-Content -Raw -LiteralPath $versionFile).Trim()

    & "$PSScriptRoot/toolchain/install-blood.ps1" | Out-Null
    & blood --version
    if ($LASTEXITCODE -ne 0) { throw 'blood --version failed' }

    & blood pkg fetch
    if ($LASTEXITCODE -ne 0) { throw 'blood pkg fetch failed' }

    $exe = Join-Path (Get-Location) "$App.exe"
    & blood build "$App.main" --release --lto=thin -o $exe
    if ($LASTEXITCODE -ne 0) { throw 'blood build failed' }

    $env:BSF_HOME = Join-Path $smoke.FullName 'home'
    $reported = & $exe --version
    if ($LASTEXITCODE -ne 0 -or "$reported" -notmatch [regex]::Escape($version)) {
        throw 'Version smoke check failed'
    }
    $helpText = & $exe --help
    if ($LASTEXITCODE -ne 0 -or !$helpText) {
        throw 'Help smoke check failed'
    }
    if ($App -eq 'bsf') {
        $doctor = & $exe doctor --json
        if ($LASTEXITCODE -ne 0 -or ($doctor | ConvertFrom-Json) -isnot [PSCustomObject]) {
            throw 'Doctor smoke check failed'
        }
    }
    Write-Host "Built and verified $exe ($reported)"
} finally {
    $env:BSF_HOME = $oldHome
    Remove-Item -LiteralPath $smoke.FullName -Recurse -Force
    Pop-Location
}
