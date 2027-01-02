"""Ensure pkg/bsf_engine stays zero-I/O pure Blood and compiles to wasm32-unknown-unknown (< 2 MB)."""

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from . import REPO_ROOT, blood_text

MAX_WASM_BYTES = 2 * 1024 * 1024
REQUIRED_EXPORTS = (
    "bsf_engine_abi_version",
    "bsf_spot_entities",
    "bsf_cartographer_build",
    "bsf_triangulate_score",
    "bsf_flatten_factmap",
    "bsf_verify_license",
)
FORBIDDEN_ENGINE_MODULES = re.compile(
    r"\b(?:std\s*\.\s*sys|std\s*\.\s*crypto|crypto\s*\.|tls\s*\.|http\s*\.|sql\s*\.|sfdc_core\s*\.|sfdc_api\s*\.)"
)


def _ensure_wasm_ld_env(tmp_path: Path) -> tuple[dict[str, str], bool]:
    env = dict(os.environ)
    if shutil.which("wasm-ld", path=env.get("PATH")):
        return env, True

    candidates: list[Path] = []
    if os.name == "nt":
        prog = Path(env.get("ProgramFiles", r"C:\Program Files")) / "LLVM" / "bin" / "wasm-ld.exe"
        if prog.is_file():
            candidates.append(prog)
    else:
        for directory in (Path("/usr/bin"), *sorted(Path("/usr/lib").glob("llvm-*/bin"), reverse=True)):
            if not directory.is_dir():
                continue
            exact = directory / "wasm-ld"
            if exact.is_file():
                candidates.append(exact)
            candidates.extend(sorted(directory.glob("wasm-ld-*"), reverse=True))

    if not candidates:
        return env, False

    shim_dir = tmp_path / "wasm_bin"
    shim_dir.mkdir(parents=True, exist_ok=True)
    target = candidates[0]
    if os.name == "nt":
        env["PATH"] = f"{target.parent}{os.pathsep}{env.get('PATH', '')}"
    else:
        (shim_dir / "wasm-ld").symlink_to(target)
        env["PATH"] = f"{shim_dir}{os.pathsep}{env.get('PATH', '')}"
    return env, True


def test_bsf_engine_zero_io_manifest_and_purity():
    manifest_path = REPO_ROOT / "pkg/bsf_engine/package.blood"
    assert manifest_path.is_file(), "Missing pkg/bsf_engine/package.blood"
    manifest = blood_text(manifest_path, manifest=True)
    compact = re.sub(r"\s+", "", manifest)
    assert "caps:[]" in compact, "pkg/bsf_engine must declare zero OS capabilities (caps: [])"
    assert "allow_ffi" not in compact, "pkg/bsf_engine must not consume native C FFI libraries"
    for sym in REQUIRED_EXPORTS:
        assert f'"{sym}"' in manifest, f"Missing exported symbol {sym!r} in pkg/bsf_engine/package.blood"

    src_dir = REPO_ROOT / "pkg/bsf_engine/src"
    blood_files = sorted(src_dir.glob("*.blood"))
    assert blood_files, "pkg/bsf_engine/src has no .blood files"
    for path in blood_files:
        text = blood_text(path)
        match = FORBIDDEN_ENGINE_MODULES.search(text)
        assert match is None, (
            f"{path.relative_to(REPO_ROOT)}: forbidden host/FFI reference {match.group(0)!r} in pure engine"
        )


def test_bsf_engine_compiles_to_wasm32_within_size_budget(tmp_path: Path):
    blood_bin = shutil.which("blood")
    if not blood_bin:
        pytest.skip("blood compiler not on PATH")

    env, has_wasm_ld = _ensure_wasm_ld_env(tmp_path)
    if has_wasm_ld:
        out_wasm = tmp_path / "bsf_engine.wasm"
        proc = subprocess.run(
            [
                blood_bin,
                "build",
                "bsf_engine",
                "--release",
                "--opt",
                "s",
                "--target",
                "wasm32-unknown-unknown",
                "--emit",
                "cdylib",
                "-o",
                str(out_wasm),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"wasm32 cdylib build failed:\n{proc.stdout}\n{proc.stderr}"
        assert out_wasm.is_file(), "bsf_engine.wasm was not emitted"
        wasm_bytes = out_wasm.read_bytes()
        assert wasm_bytes[:8] == b"\x00asm\x01\x00\x00\x00", "Invalid WebAssembly binary header"
        assert 0 < len(wasm_bytes) < MAX_WASM_BYTES, (
            f"bsf_engine.wasm size {len(wasm_bytes)} bytes exceeds 2 MiB budget ({MAX_WASM_BYTES})"
        )
    else:
        out_obj = tmp_path / "bsf_engine.wasm.o"
        proc = subprocess.run(
            [
                blood_bin,
                "build",
                "bsf_engine",
                "--release",
                "--opt",
                "s",
                "--target",
                "wasm32-unknown-unknown",
                "--emit",
                "obj",
                "-o",
                str(out_obj),
            ],
            cwd=REPO_ROOT,
            env=env,
            capture_output=True,
            text=True,
        )
        assert proc.returncode == 0, f"wasm32 object codegen failed:\n{proc.stdout}\n{proc.stderr}"
        assert out_obj.is_file() and out_obj.stat().st_size > 0
