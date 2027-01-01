# Windows PowerShell 5.1 / PowerShell 7. Cache the archive, not the installed compiler.
$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest
if ($env:OS -ne 'Windows_NT' -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') {
    throw 'Blood requires an x64 Windows shell'
}
$lock = Get-Content -Raw -LiteralPath "$PSScriptRoot/toolchain.lock.json" | ConvertFrom-Json
$version = $lock.version
$pin = $lock.artifacts.'windows-x86_64'
$name = "blood-$version-windows-x86_64.zip"
if ($version -notmatch '^\d+\.\d+\.\d+$' -or $pin.sha256 -notmatch '^[a-f0-9]{64}$' -or
    $pin.url -cne "https://github.com/anomalyco/blood/releases/download/v$version/$name") {
    throw 'Invalid Blood pin'
}
$root = if ($env:BLOOD_INSTALL_ROOT) { $env:BLOOD_INSTALL_ROOT } else { "$env:LOCALAPPDATA\BloodLang" }
$root = [IO.Path]::GetFullPath($root)
$archive = "$root\cache\$name"
$dest = "$root\$version"
$temp = "$root\$([IO.Path]::GetRandomFileName())"
[void][IO.Directory]::CreateDirectory("$root\cache")
[void][IO.Directory]::CreateDirectory($temp)
try {
    if (!(Test-Path -LiteralPath $archive -PathType Leaf) -or
        (Get-FileHash -LiteralPath $archive -Algorithm SHA256).Hash -ne $pin.sha256) {
        $ProgressPreference = 'SilentlyContinue'
        Invoke-WebRequest -UseBasicParsing -Uri $pin.url -OutFile "$temp\download"
        if ((Get-FileHash -LiteralPath "$temp\download" -Algorithm SHA256).Hash -ne $pin.sha256) {
            throw 'Blood SHA-256 mismatch'
        }
        Move-Item -LiteralPath "$temp\download" -Destination $archive -Force
    }

    # K2 validates exact UTC ticks, which ZIP timestamps alone cannot preserve.
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($archive)
    try {
        $reader = [IO.BinaryReader]::new($zip.GetEntry('.blood-proof-mtimes').Open())
        try {
            foreach ($entry in $zip.Entries) {
                if ($entry.FullName -eq '.blood-proof-mtimes' -or !$entry.Name) { continue }
                $path = [IO.Path]::GetFullPath("$temp\dist\$($entry.FullName)")
                if (!$path.StartsWith("$temp\dist\", [StringComparison]::OrdinalIgnoreCase)) {
                    throw 'Invalid Blood archive path'
                }
                # std-store paths can exceed MAX_PATH on Windows PowerShell.
                $extended = "\\?\$path"
                [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($extended))
                [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, $extended)
                if ($entry.FullName -match '^share/blood/std-store/k2-std/[^/]+/proofs/') {
                    $stamp = [DateTime]::new($reader.ReadInt64(), [DateTimeKind]::Utc)
                    [IO.File]::SetLastWriteTimeUtc($extended, $stamp)
                }
            }
            if ($reader.BaseStream.ReadByte() -ne -1) { throw 'Unexpected Blood proof metadata' }
        } finally { $reader.Dispose() }
    } finally { $zip.Dispose() }
    if (!(Test-Path -LiteralPath "$temp\dist\bin\blood.exe")) { throw 'Missing blood.exe' }
    if (Test-Path -LiteralPath $dest) { [IO.Directory]::Move($dest, "$temp\previous") }
    [IO.Directory]::Move("$temp\dist", $dest)
} finally {
    [IO.Directory]::Delete("\\?\$temp", $true)
}
$env:PATH = "$dest\bin;$env:PATH"
if ($env:GITHUB_PATH) {
    [IO.File]::AppendAllText($env:GITHUB_PATH, "$dest\bin`n", [Text.UTF8Encoding]::new($false))
}
Write-Output "$dest\bin"
