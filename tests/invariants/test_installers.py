"""Guard ops/install/install.{ps1,sh}, versionless release aliases, and README install commands."""

import shutil
import subprocess

from . import REPO_ROOT


def test_install_scripts_lf_syntax_and_safety_guards():
    ps1_path = REPO_ROOT / "ops/install/install.ps1"
    sh_path = REPO_ROOT / "ops/install/install.sh"
    assert ps1_path.is_file(), "Missing ops/install/install.ps1"
    assert sh_path.is_file(), "Missing ops/install/install.sh"

    ps1_raw = ps1_path.read_bytes()
    sh_raw = sh_path.read_bytes()
    assert b"\r\n" not in ps1_raw, "ops/install/install.ps1 must use LF line endings"
    assert b"\r\n" not in sh_raw, "ops/install/install.sh must use LF line endings"

    ps1 = ps1_raw.decode("utf-8")
    sh = sh_raw.decode("utf-8")

    # Canonical Windows install path, SHA-256 pre-extraction check, live-MCP swap, PATH prepend & shadow warning
    for token in (
        "$ErrorActionPreference = 'Stop'",
        "Bloodforce\\bin",
        "BSF_INSTALL_DIR",
        "BSF_VERSION",
        "SHA256SUMS.txt",
        "Get-FileHash",
        "Unblock-File",
        "bsf.exe.old",
        "Programs\\bloodworks\\bin",
        "Get-Command bsf -All",
        "bsf --version",
        "bsf doctor",
        "bsf init --mcp cursor",
    ):
        assert token in ps1, f"install.ps1 missing required guard: {token}"

    assert ps1.index("Get-FileHash") < ps1.index("Expand-Archive"), (
        "install.ps1 must verify SHA256SUMS.txt before Expand-Archive"
    )

    # Canonical Unix install path, SHA-256 pre-extraction check, atomic mv -f, PATH prepend & shadow warning
    assert sh.startswith("#!/bin/sh\n"), "install.sh must be a POSIX #!/bin/sh script"
    for token in (
        "set -eu",
        "$HOME/.local/bin",
        "BSF_INSTALL_DIR",
        "BSF_VERSION",
        "SHA256SUMS.txt",
        "sha256sum",
        "shasum -a 256",
        "mv -f",
        "bsf --version",
        "bsf doctor",
        "bsf init --mcp cursor",
    ):
        assert token in sh, f"install.sh missing required guard: {token}"

    assert sh.index("SHA-256 mismatch") < sh.index("tar -xzf"), (
        "install.sh must verify SHA256SUMS.txt before tar -xzf"
    )

    # AST / shell syntax validation where host shell is present
    pwsh = shutil.which("pwsh") or shutil.which("powershell")
    if pwsh:
        check_cmd = (
            "$t = $null; $e = $null; "
            f"[void][System.Management.Automation.Language.Parser]::ParseFile('{ps1_path.as_posix()}', [ref]$t, [ref]$e); "
            "if ($e.Count -gt 0) { Write-Error ($e | Out-String); exit 1 }"
        )
        res = subprocess.run([pwsh, "-NoProfile", "-Command", check_cmd], capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, f"install.ps1 AST parse errors: {res.stderr}"

    sh_bin = shutil.which("sh") or shutil.which("bash")
    if not sh_bin and (REPO_ROOT.anchor and shutil.which("C:/Program Files/Git/bin/sh.exe")):
        sh_bin = "C:/Program Files/Git/bin/sh.exe"
    if sh_bin:
        res = subprocess.run([sh_bin, "-n", sh_path.as_posix()], capture_output=True, text=True, timeout=30)
        assert res.returncode == 0, f"install.sh syntax errors: {res.stderr}"


def test_release_workflow_versionless_aliases_and_latest_guard():
    workflow = (REPO_ROOT / ".github/workflows/release-app.yml").read_text(encoding="utf-8")
    assert 'alias_archive="$APP-$target.$extension"' in workflow
    assert 'cp -f "$stem.$extension" "$alias_archive"' in workflow
    assert "if [[ $APP != bsf ]]; then" in workflow
    assert "--latest=false" in workflow

    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "https://raw.githubusercontent.com/WugFresh/bloodworks/main/ops/install/install.ps1" in readme
    assert "https://raw.githubusercontent.com/WugFresh/bloodworks/main/ops/install/install.sh" in readme
    assert "bsf update" in readme
    assert "gh release download" in readme
    assert "gh attestation verify" in readme
    assert r"Programs\bloodworks\bin" not in readme
