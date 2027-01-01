# Usage: ./ops/release/build-windows.ps1 -App bsf
[CmdletBinding()]
param([Parameter(Mandatory)][ValidatePattern('^[a-z][a-z0-9_]*$')][string]$App)

$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
Set-StrictMode -Version Latest

function Assert-NativeExe([string]$Path) {
    $bytes = [IO.File]::ReadAllBytes($Path)
    if ($bytes.Length -lt 64 -or [BitConverter]::ToUInt16($bytes, 0) -ne 0x5A4D) {
        throw 'Missing MZ header'
    }
    $pe = [BitConverter]::ToUInt32($bytes, 0x3C)
    if ($pe -lt 64 -or $pe -gt $bytes.Length - 26 -or
        [BitConverter]::ToUInt32($bytes, $pe) -ne 0x4550 -or
        [BitConverter]::ToUInt16($bytes, $pe + 4) -ne 0x8664 -or
        [BitConverter]::ToUInt16($bytes, $pe + 24) -ne 0x20B) {
        throw 'Expected a PE32+ x64 executable'
    }

    # Zero-MinGW-DLL gate: fail closed on empty/unrecognized import reports.
    $imports = & llvm-readobj --coff-imports $Path
    if ($LASTEXITCODE -ne 0) { throw 'Cannot inspect COFF imports' }
    $dlls = @($imports | ForEach-Object {
        if ($_ -match '^\s*Name:\s+(\S+\.dll)\s*$') { $Matches[1] }
    })
    if (!$dlls.Count) { throw 'No imported DLLs reported' }
    $banned = $dlls -match '^(libgcc_s|libstdc\+\+|libwinpthread|msys-|cygwin1\.dll$)'
    if ($banned) { throw "Forbidden runtime dependency: $banned" }
    Write-Host "Verified PE32+ x64 ($($bytes.Length) bytes); imports: $dlls"
}

Push-Location "$PSScriptRoot/../.."
$oldHome = $env:BSF_HOME
$stage = [IO.Directory]::CreateTempSubdirectory()
try {
    $registry = Get-Content -Raw ops/release/apps.json | ConvertFrom-Json
    $entry = @($registry.apps | Where-Object { $_.name -ceq $App })
    if ($entry.Count -ne 1 -or $entry[0].targets -notcontains 'windows-x64') {
        throw 'App is not registered for windows-x64'
    }
    $version = $entry[0].version
    if ($version -notmatch '^\d+\.\d+\.\d+$' -or
        $version -ne (Get-Content -Raw "apps/$App/VERSION").Trim()) {
        throw 'Invalid or inconsistent app version'
    }
    $env:BSF_HOME = Join-Path $stage.FullName 'home'
    $exe = Join-Path $stage.FullName "$App.exe"
    & blood build --release --opt s --lto=thin "$App.main" -o $exe
    if ($LASTEXITCODE -ne 0) { throw 'Blood build failed' }
    Assert-NativeExe $exe

    # Launch the actual packaged binary: .\bsf.exe --version, --help, doctor --json.
    $reported = & $exe --version
    if ($LASTEXITCODE -ne 0 -or "$reported" -notmatch [regex]::Escape($version)) {
        throw 'Version smoke test failed'
    }
    $helpText = & $exe --help
    if ($LASTEXITCODE -ne 0 -or !$helpText) { throw 'Help smoke test failed' }
    if ($App -eq 'bsf') {
        $doctor = & $exe doctor --json
        if ($LASTEXITCODE -ne 0 -or ($doctor | ConvertFrom-Json) -isnot [PSCustomObject]) {
            throw 'Doctor smoke test failed'
        }
    }
    New-Item -ItemType Directory -Force dist | Out-Null
    Compress-Archive -LiteralPath $exe, 'LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md' `
        -DestinationPath "dist/$App-$version-windows-x64.zip" -Force
} finally {
    $env:BSF_HOME = $oldHome
    Remove-Item -LiteralPath $stage.FullName -Recurse -Force
    Pop-Location
}
