# Install or upgrade Bloodforce (bsf) on Windows x64 without Administrator rights.
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -c "irm https://raw.githubusercontent.com/WugFresh/bloodworks/main/ops/install/install.ps1 | iex"
& {
    $ErrorActionPreference = 'Stop'
    $ProgressPreference = 'SilentlyContinue'
    Set-StrictMode -Version Latest

    if ($env:OS -ne 'Windows_NT' -or ($env:PROCESSOR_ARCHITECTURE -ne 'AMD64' -and $env:PROCESSOR_ARCHITEW6432 -ne 'AMD64')) {
        throw 'Bloodforce Windows prebuilt archives require 64-bit Windows (x64).'
    }

    $repo = if ($env:BSF_REPO) { $env:BSF_REPO } else { 'WugFresh/bloodworks' }
    if ($repo -notmatch '^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$') {
        throw "Invalid BSF_REPO '$repo'."
    }
    $apiUrl = if ($env:BSF_API_URL) { $env:BSF_API_URL } else { "https://api.github.com/repos/$repo/releases?per_page=30" }
    $releaseBase = if ($env:BSF_RELEASE_BASE_URL) { $env:BSF_RELEASE_BASE_URL.TrimEnd('/') } else { "https://github.com/$repo/releases/download" }

    $bin = if ($env:BSF_INSTALL_DIR) {
        [IO.Path]::GetFullPath($env:BSF_INSTALL_DIR)
    } else {
        if (!$env:LOCALAPPDATA) { throw 'LOCALAPPDATA is not set; specify BSF_INSTALL_DIR.' }
        [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'Bloodforce\bin'))
    }

    $ver = ''
    if ($env:BSF_VERSION) {
        $candidate = ($env:BSF_VERSION.Trim() -replace '^(?:bsf-v|v)', '')
        if ($candidate -notmatch '^\d+\.\d+\.\d+$') {
            throw "Invalid BSF_VERSION '$($env:BSF_VERSION)'; expected X.Y.Z."
        }
        $ver = $candidate
    } else {
        $headers = @{
            'User-Agent' = 'bloodforce-installer'
            'Accept'     = 'application/vnd.github+json'
        }
        try {
            $rawJson = (Invoke-WebRequest -UseBasicParsing -Uri $apiUrl -Headers $headers).Content
            $parsed = ConvertFrom-Json -InputObject $rawJson
            $matched = @($parsed | ForEach-Object { $_ } | Where-Object {
                !$_.draft -and !$_.prerelease -and $_.tag_name -match '^bsf-v\d+\.\d+\.\d+$'
            } | Sort-Object { [version]($_.tag_name -replace '^bsf-v', '') } -Descending)
            if ($matched.Count -gt 0) {
                $ver = $matched[0].tag_name -replace '^bsf-v', ''
            }
        } catch {
            if ($env:BSF_API_URL) { throw }
        }
        if (!$ver) {
            if ($env:BSF_API_URL) { throw "No non-prerelease bsf-v* tag found at $apiUrl." }
            $effective = (& curl.exe -fsSLI -o NUL -w '%{url_effective}' "https://github.com/$repo/releases/latest").Trim()
            if ($LASTEXITCODE -ne 0 -or $effective -notmatch '/releases/tag/bsf-v(\d+\.\d+\.\d+)$') {
                throw "Unable to resolve latest bsf-v* release tag from $repo."
            }
            $ver = $Matches[1]
        }
    }

    $tag = "bsf-v$ver"
    $zipName = "bsf-$ver-windows-x64.zip"
    $tmp = Join-Path ([IO.Path]::GetTempPath()) ('bsf-install-' + [guid]::NewGuid().ToString('N'))
    [void][IO.Directory]::CreateDirectory($tmp)
    [void][IO.Directory]::CreateDirectory($bin)

    try {
        $zipPath = Join-Path $tmp $zipName
        $sumsPath = Join-Path $tmp 'SHA256SUMS.txt'
        Invoke-WebRequest -UseBasicParsing -Uri "$releaseBase/$tag/$zipName" -OutFile $zipPath
        Invoke-WebRequest -UseBasicParsing -Uri "$releaseBase/$tag/SHA256SUMS.txt" -OutFile $sumsPath

        $rows = @(Get-Content -LiteralPath $sumsPath | Where-Object {
            $_ -cmatch ('^[a-f0-9]{64}  ' + [regex]::Escape($zipName) + '$')
        })
        if ($rows.Count -ne 1) {
            throw "Missing checksum entry for $zipName in SHA256SUMS.txt."
        }
        $expectedHash = $rows[0].Substring(0, 64)
        $actualHash = (Get-FileHash -LiteralPath $zipPath -Algorithm SHA256).Hash.ToLowerInvariant()
        if ($actualHash -cne $expectedHash) {
            throw "SHA-256 mismatch for $zipName (expected $expectedHash, got $actualHash)."
        }

        Unblock-File -LiteralPath $zipPath -ErrorAction SilentlyContinue
        $unpack = Join-Path $tmp 'unpack'
        Expand-Archive -LiteralPath $zipPath -DestinationPath $unpack -Force
        $stagedExe = Join-Path $unpack 'bsf.exe'
        if (!(Test-Path -LiteralPath $stagedExe -PathType Leaf)) {
            throw "Archive $zipName did not contain bsf.exe."
        }

        foreach ($notice in @('LICENSE', 'NOTICE', 'THIRD_PARTY_NOTICES.md')) {
            $noticeSrc = Join-Path $unpack $notice
            if (Test-Path -LiteralPath $noticeSrc -PathType Leaf) {
                Copy-Item -LiteralPath $noticeSrc -Destination (Join-Path $bin $notice) -Force
            }
        }

        $destExe = Join-Path $bin 'bsf.exe'
        $newExe = Join-Path $bin 'bsf.exe.new'
        $oldExe = Join-Path $bin 'bsf.exe.old'
        Move-Item -LiteralPath $stagedExe -Destination $newExe -Force
        Remove-Item -LiteralPath $oldExe -Force -ErrorAction SilentlyContinue
        $hadExisting = Test-Path -LiteralPath $destExe -PathType Leaf
        if ($hadExisting) {
            Move-Item -LiteralPath $destExe -Destination $oldExe -Force
        }
        try {
            Move-Item -LiteralPath $newExe -Destination $destExe -Force
        } catch {
            if ($hadExisting -and (Test-Path -LiteralPath $oldExe -PathType Leaf) -and !(Test-Path -LiteralPath $destExe -PathType Leaf)) {
                Move-Item -LiteralPath $oldExe -Destination $destExe -Force -ErrorAction SilentlyContinue
            }
            throw
        }
        Remove-Item -LiteralPath $oldExe -Force -ErrorAction SilentlyContinue
    } finally {
        Remove-Item -LiteralPath $tmp -Recurse -Force -ErrorAction SilentlyContinue
    }

    $normBin = $bin.TrimEnd('\')
    $noModifyPath = $env:BSF_NO_MODIFY_PATH -in @('1', 'true', 'TRUE')

    $legacyCleaned = $false
    $normLegacy = ''
    if (!$env:BSF_INSTALL_DIR -and $env:LOCALAPPDATA) {
        $legacyBin = [IO.Path]::GetFullPath((Join-Path $env:LOCALAPPDATA 'Programs\bloodworks\bin'))
        $normLegacy = $legacyBin.TrimEnd('\')
        if ($normLegacy -ine $normBin -and (Test-Path -LiteralPath (Join-Path $legacyBin 'bsf.exe') -PathType Leaf)) {
            Remove-Item -LiteralPath (Join-Path $legacyBin 'bsf.exe') -Force -ErrorAction SilentlyContinue
            $legacyCleaned = !(Test-Path -LiteralPath (Join-Path $legacyBin 'bsf.exe'))
        }
    }

    if (!$noModifyPath) {
        $rawUserPath = [Environment]::GetEnvironmentVariable('Path', 'User')
        $userEntries = @()
        if ($rawUserPath) {
            $userEntries = @($rawUserPath -split ';' | Where-Object {
                $_ -and $_.TrimEnd('\') -ine $normBin -and (!$legacyCleaned -or $_.TrimEnd('\') -ine $normLegacy)
            })
        }
        [Environment]::SetEnvironmentVariable('Path', ((@($bin) + $userEntries) -join ';'), 'User')
    }

    $procEntries = @()
    if ($env:Path) {
        $procEntries = @($env:Path -split ';' | Where-Object {
            $_ -and $_.TrimEnd('\') -ine $normBin -and (!$legacyCleaned -or $_.TrimEnd('\') -ine $normLegacy)
        })
    }
    [Environment]::SetEnvironmentVariable('Path', ((@($bin) + $procEntries) -join ';'), 'Process')

    $destFull = [IO.Path]::GetFullPath((Join-Path $bin 'bsf.exe'))
    $otherBsf = @(Get-Command bsf -All -ErrorAction SilentlyContinue | ForEach-Object {
        if ($_.Path) { [IO.Path]::GetFullPath($_.Path) } else { "$($_.CommandType):$($_.Definition)" }
    } | Where-Object { $_ -ine $destFull })
    if ($otherBsf.Count -gt 0) {
        Write-Warning ("Other 'bsf' entries found on PATH (remove to prevent shadowing in new shells): " + ($otherBsf -join ', '))
    }

    $reported = (& bsf --version).Trim()
    if ($LASTEXITCODE -ne 0 -or $reported -cne "bsf $ver") {
        $resolvedSrc = (Get-Command bsf -ErrorAction SilentlyContinue).Source
        throw "Expected 'bsf $ver' on PATH, got '$reported' (resolved from '$resolvedSrc')."
    }

    Write-Host "Installed $reported to $destFull"
    Write-Host 'Next: bsf doctor | bsf ctx -o <org-alias> | bsf init --mcp cursor -o <org-alias>'
}
