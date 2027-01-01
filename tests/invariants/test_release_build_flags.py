"""Lock in zero-tradeoff release size flags, CPU targets, and macOS stripping."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from . import REPO_ROOT

WINDOWS_BUILD_RE = re.compile(
    r"(?m)^\s*&\s+blood\s+build\s+--release\s+--opt\s+s\s+--lto=thin\s+\"\$App\.main\"\s+-o\s+\$exe\s*$"
)
UNIX_BUILD_RE = re.compile(
    r"(?m)^blood\s+build\s+--release\s+--opt\s+s\s+--lto=thin\s+\"\$app\.main\"\s+-o\s+\"\$exe\"\s*$"
)
LINUX_X64_AVX2_RE = re.compile(
    r'(?m)^\s*"Linux x86_64:linux-x64"\)\s+export\s+BLOOD_CPU=x86-64-v3\s*;;\s*$'
)
LINUX_X64_BASELINE_RE = re.compile(
    r'(?m)^\s*"Linux x86_64:linux-x64-baseline"\)\s+export\s+BLOOD_CPU=x86-64\s*;;\s*$'
)
MACOS_STRIP_CODESIGN_RE = re.compile(
    r'(?ms)^if\s+\[\[\s+\$target\s*==\s*macos-\*\s*\]\];\s*then\n'
    r'\s*strip\s+-x\s+"\$exe"\s*&&\s*codesign\s+-s\s+-\s+--force\s+"\$exe"\n'
    r'fi$'
)


def check_release_build_flags(root: Path) -> None:
    win_script = (root / "ops/release/build-windows.ps1").read_text(encoding="utf-8")
    unix_script = (root / "ops/release/build-unix.sh").read_text(encoding="utf-8")

    assert WINDOWS_BUILD_RE.search(win_script), (
        "ops/release/build-windows.ps1 must build with `--release --opt s --lto=thin`"
    )
    assert "--lto=full" not in win_script and "--opt z" not in win_script, (
        "ops/release/build-windows.ps1 must not use `--lto=full` or `--opt z`"
    )

    assert UNIX_BUILD_RE.search(unix_script), (
        "ops/release/build-unix.sh must build with `--release --opt s --lto=thin`"
    )
    assert "--lto=full" not in unix_script and "--opt z" not in unix_script, (
        "ops/release/build-unix.sh must not use `--lto=full` or `--opt z`"
    )

    assert LINUX_X64_AVX2_RE.search(unix_script), (
        "ops/release/build-unix.sh must set BLOOD_CPU=x86-64-v3 for linux-x64"
    )
    assert LINUX_X64_BASELINE_RE.search(unix_script), (
        "ops/release/build-unix.sh must set BLOOD_CPU=x86-64 for linux-x64-baseline"
    )

    build_match = UNIX_BUILD_RE.search(unix_script)
    strip_match = MACOS_STRIP_CODESIGN_RE.search(unix_script)
    smoke_pos = unix_script.find('"$exe" --version')
    tar_pos = unix_script.find("tar -czf")
    assert strip_match is not None, (
        'ops/release/build-unix.sh must run `strip -x "$exe" && codesign -s - --force "$exe"` on macos-* targets'
    )
    assert build_match is not None and smoke_pos != -1 and tar_pos != -1
    assert build_match.end() < strip_match.start() < smoke_pos < tar_pos, (
        "macOS strip + ad-hoc codesign must run after `blood build` and before smoke tests and archiving"
    )


def test_release_build_flags():
    check_release_build_flags(REPO_ROOT)


def test_wasm_invariant_uses_opt_s():
    wasm_test = (REPO_ROOT / "tests/invariants/test_bsf_engine_wasm.py").read_text(
        encoding="utf-8"
    )
    # Both cdylib and fallback obj invocations must compile with `--opt s`.
    opt_s_occurrences = re.findall(
        r'"--release",\s*"--opt",\s*"s",\s*"--target",\s*"wasm32-unknown-unknown"',
        wasm_test,
    )
    assert len(opt_s_occurrences) == 2, (
        "tests/invariants/test_bsf_engine_wasm.py must pass `--opt s` to both wasm32 build invocations"
    )


@pytest.mark.parametrize(
    ("rel_path", "old", "new", "match"),
    [
        (
            "ops/release/build-windows.ps1",
            "--release --opt s --lto=thin",
            "--release --lto=thin",
            "--opt s",
        ),
        (
            "ops/release/build-unix.sh",
            "--release --opt s --lto=thin",
            "--release --lto=thin",
            "--opt s",
        ),
        (
            "ops/release/build-unix.sh",
            '"Linux x86_64:linux-x64") export BLOOD_CPU=x86-64-v3 ;;',
            '"Linux x86_64:linux-x64") export BLOOD_CPU=x86-64 ;;',
            "x86-64-v3",
        ),
        (
            "ops/release/build-unix.sh",
            '"Linux x86_64:linux-x64-baseline") export BLOOD_CPU=x86-64 ;;',
            '"Linux x86_64:linux-x64-baseline") export BLOOD_CPU=x86-64-v3 ;;',
            "linux-x64-baseline",
        ),
        (
            "ops/release/build-unix.sh",
            'strip -x "$exe" && codesign -s - --force "$exe"',
            'strip -x "$exe"',
            "codesign",
        ),
    ],
)
def test_release_build_flags_rejects_regressions(
    tmp_path: Path, rel_path: str, old: str, new: str, match: str
):
    for copy_rel in ("ops/release/build-windows.ps1", "ops/release/build-unix.sh"):
        src = REPO_ROOT / copy_rel
        dst = tmp_path / copy_rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        dst.write_text(src.read_text(encoding="utf-8"), encoding="utf-8")

    target_file = tmp_path / rel_path
    content = target_file.read_text(encoding="utf-8")
    assert old in content
    target_file.write_text(content.replace(old, new, 1), encoding="utf-8")

    with pytest.raises(AssertionError, match=match):
        check_release_build_flags(tmp_path)


def _find_bash() -> str | None:
    if os.name != "nt":
        return shutil.which("bash")
    git_bash = Path(r"C:\Program Files\Git\bin\bash.exe")
    return str(git_bash) if git_bash.is_file() else None


@pytest.mark.parametrize(
    ("uname_sm", "target", "expected_cpu", "expect_macos_strip"),
    [
        ("Linux x86_64", "linux-x64", "x86-64-v3", False),
        ("Linux x86_64", "linux-x64-baseline", "x86-64", False),
        ("Linux aarch64", "linux-arm64", "generic", False),
        ("Darwin arm64", "macos-arm64", "generic", True),
    ],
)
def test_unix_release_script_end_to_end_dispatch(
    tmp_path: Path,
    uname_sm: str,
    target: str,
    expected_cpu: str,
    expect_macos_strip: bool,
):
    bash_bin = _find_bash()
    if not bash_bin:
        pytest.skip("POSIX bash unavailable")

    # Stage a minimal repository layout around the real ops/release/build-unix.sh.
    work = tmp_path / "repo"
    (work / "ops/release").mkdir(parents=True)
    (work / "apps/bsf").mkdir(parents=True)
    for notice in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        (work / notice).write_text(notice + "\n", encoding="utf-8")
    shutil.copyfile(
        REPO_ROOT / "ops/release/apps.json", work / "ops/release/apps.json"
    )
    shutil.copyfile(REPO_ROOT / "apps/bsf/VERSION", work / "apps/bsf/VERSION")
    unix_script = work / "ops/release/build-unix.sh"
    unix_script.write_bytes((REPO_ROOT / "ops/release/build-unix.sh").read_bytes())

    log_file = tmp_path / "events.log"
    stubs = tmp_path / "stubs"
    stubs.mkdir()

    def write_stub(name: str, body: str) -> None:
        p = stubs / name
        p.write_bytes(("#!/usr/bin/env bash\nset -eu\n" + body).encode("utf-8"))
        p.chmod(0o755)

    version = (REPO_ROOT / "apps/bsf/VERSION").read_text(encoding="utf-8").strip()
    write_stub("uname", f'echo "{uname_sm}"\n')
    write_stub(
        "jq",
        f"""if [[ "${{1:-}}" == "-er" ]]; then
    echo "{version}"
else
    cat >/dev/null
fi
""",
    )
    write_stub(
        "blood",
        f"""echo "blood:$BLOOD_CPU:$BLOOD_OBJ_CACHE:$*" >> "$STUB_LOG"
out=""
while [[ $# -gt 0 ]]; do
    if [[ "$1" == "-o" ]]; then out="$2"; shift 2; else shift; fi
done
cat > "$out" <<'EXE'
#!/usr/bin/env bash
echo "exe:$*" >> "$STUB_LOG"
case "${{1:-}}" in
    --version) echo "bsf {version}" ;;
    --help) echo "usage: bsf" ;;
    doctor) echo '{{"ok":true}}' ;;
esac
EXE
chmod +x "$out"
""",
    )
    write_stub("strip", 'echo "strip:$*" >> "$STUB_LOG"\n')
    write_stub("codesign", 'echo "codesign:$*" >> "$STUB_LOG"\n')

    def _posix_path(p: Path) -> str:
        resolved = p.resolve()
        if os.name != "nt":
            return str(resolved)
        drive = resolved.drive.rstrip(":").lower()
        tail = resolved.as_posix().split(":/", 1)[1]
        return f"/{drive}/{tail}"

    env = {
        **os.environ,
        "STUB_DIR": _posix_path(stubs),
        "STUB_LOG": _posix_path(log_file),
    }
    proc = subprocess.run(
        [
            bash_bin,
            "-c",
            'export PATH="$STUB_DIR:$PATH"; exec bash ops/release/build-unix.sh "$@"',
            "bash",
            "bsf",
            target,
        ],
        cwd=work,
        env=env,
        capture_output=True,
        text=True,
    )
    assert proc.returncode == 0, f"build-unix.sh failed:\n{proc.stdout}\n{proc.stderr}"
    assert (work / f"dist/bsf-{version}-{target}.tar.gz").is_file()

    events = log_file.read_text(encoding="utf-8").splitlines()
    assert events[0].startswith(
        f"blood:{expected_cpu}:0:build --release --opt s --lto=thin bsf.main -o "
    ), events
    if expect_macos_strip:
        assert events[1].startswith("strip:-x "), events
        assert events[2].startswith("codesign:-s - --force "), events
        smoke_events = events[3:]
    else:
        assert not any(e.startswith(("strip:", "codesign:")) for e in events), events
        smoke_events = events[1:]
    assert smoke_events == [
        "exe:--version",
        "exe:--help",
        "exe:doctor --json",
    ]
