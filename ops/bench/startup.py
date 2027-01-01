#!/usr/bin/env python3
"""Linux --version comparison. Supply a native release and an isolated local npm install.

Requires Python 3.9+, hyperfine, node, npm and ldd. Only npm audit uses the network.
Cold means zero resident pages of the private executable, not a cold OS or JS tree.
"""

import argparse
import ctypes
from datetime import datetime, timezone
import hashlib
import json
import math
import mmap
import os
from pathlib import Path
import platform
import re
import shlex
import shutil
import stat
import statistics
import subprocess
import sys
import tempfile
import time


WARMUPS = 3
VERSION = r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.-]+)?"
SEVERITIES = ("info", "low", "moderate", "high", "critical", "total")


class BenchmarkError(Exception):
    """Only fixed, publishable diagnostics; never include a child command or output."""


class Parser(argparse.ArgumentParser):
    def error(self, message):
        super().error("invalid arguments; see --help")


def clean_env(work, node):
    home = work / "home"
    home.mkdir()
    return {
        "HOME": str(home),
        "PATH": os.pathsep.join([str(node.parent), os.defpath]),
        "TMPDIR": str(work),
        "LANG": "C.UTF-8",
        "CI": "true",
        "NO_COLOR": "1",
        "SF_DISABLE_TELEMETRY": "true",
        "SFDX_DISABLE_TELEMETRY": "true",
        "SF_AUTOUPDATE_DISABLE": "true",
        "SFDX_AUTOUPDATE_DISABLE": "true",
        "SF_DISABLE_AUTOUPDATE": "true",
        "SF_DISABLE_LOG_FILE": "true",
        "SF_SKIP_NEW_VERSION_CHECK": "true",
        "SFDX_SKIP_NEW_VERSION_CHECK": "true",
        "OCLIF_SKIP_NEW_VERSION_CHECK": "true",
        "SF_HIDE_RELEASE_NOTES": "true",
        "npm_config_userconfig": str(home / "npmrc"),
        "npm_config_globalconfig": str(home / "global-npmrc"),
        "npm_config_update_notifier": "false",
        "npm_config_ignore_scripts": "true",
    }


def run(argv, work, env, *, timeout=30, check=True):
    return subprocess.run(argv, cwd=work, env=env, stdin=subprocess.DEVNULL,
                          capture_output=True, timeout=timeout, check=check)


def version(argv, work, env, prefix=""):
    text = run([*argv, "--version"], work, env).stdout.decode().strip()
    match = re.match(re.escape(prefix) + f"({VERSION})(?:\\s|$)", text)
    if not match:
        raise BenchmarkError("unexpected --version response")
    return match[1]


def executable(name):
    path = shutil.which(name)
    if not path:
        raise BenchmarkError(f"missing required tool: {name}")
    return Path(path).absolute()


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def private_copy(source, dest):
    # A new inode, never a hard link, and no strip/relink or other binary edits.
    with source.open("rb") as src, dest.open("xb") as out:
        shutil.copyfileobj(src, out)
        out.flush()
        os.fsync(out.fileno())
    dest.chmod(0o700)
    digest = sha256(dest)
    if digest != sha256(source):
        raise BenchmarkError("executable copy verification failed")
    return {"bytes": dest.stat().st_size, "sha256": digest}


def ldd_summary(work, env):
    proc = run(["ldd", "./bsf"], work, env, check=False)
    text = (proc.stdout + proc.stderr).decode()
    if "not a dynamic executable" in text or "statically linked" in text:
        return {"linkage": "static", "libraries": []}
    if proc.returncode or "not found" in text:
        raise BenchmarkError("ldd failed or a library is missing")
    # Publish SONAMEs only, never resolved paths or ASLR addresses.
    names = {Path(line.split()[0]).name for line in text.splitlines() if line.strip()}
    return {"linkage": "dynamic", "libraries": sorted(
        name for name in names if re.fullmatch(r"[\w.+-]+\.so(?:\.\d+)*", name)
    )}


def evict(binary):
    """hyperfine --prepare helper, outside the timed interval. Fail closed."""
    mincore = ctypes.CDLL(None, use_errno=True).mincore
    mincore.argtypes = (ctypes.c_void_p, ctypes.c_size_t, ctypes.POINTER(ctypes.c_ubyte))
    mincore.restype = ctypes.c_int
    with open(binary, "rb") as stream, mmap.mmap(stream.fileno(), 0, access=mmap.ACCESS_COPY) as view:
        pages = (ctypes.c_ubyte * ((len(view) + mmap.PAGESIZE - 1) // mmap.PAGESIZE))()
        address = ctypes.addressof(ctypes.c_char.from_buffer(view))
        for attempt in range(5):
            if attempt:
                time.sleep(0.02)
            os.posix_fadvise(stream.fileno(), 0, 0, os.POSIX_FADV_DONTNEED)
            if mincore(address, len(view), pages):
                raise BenchmarkError("mincore failed")
            if not any(page & 1 for page in pages):
                with open(binary + ".checks", "ab") as log:
                    log.write(b"0")
                return
    raise BenchmarkError("executable pages still resident")


def summarize(result, runs):
    times = result["times"]
    if (len(times) != runs or result["exit_codes"] != [0] * runs
            or not all(math.isfinite(t) and t > 0 for t in times)):
        raise BenchmarkError("invalid hyperfine samples")
    ms = [t * 1000 for t in times]
    return {"times_ms": ms, "median_ms": statistics.median(ms),
            "p95_ms": sorted(ms)[(95 * runs + 99) // 100 - 1]}


def measure(command, runs, work, env, hyperfine):
    binary = Path(command[0]).name
    measurements = {}
    for mode in ("warm", "cold"):
        report = work / f"{binary}-{mode}.json"
        args = [hyperfine, "--shell=none", "--runs", str(runs), "--export-json", report]
        if mode == "warm":
            args += ["--warmup", str(WARMUPS)]
        else:
            prepare = [sys.executable, "-I", "-B", str(Path(__file__).resolve()), "--evict", binary]
            args += ["--prepare", shlex.join(prepare)]
        try:
            run([*args, shlex.join([*command, "--version"])], work, env, timeout=30 + 10 * runs)
        except subprocess.SubprocessError:
            raise BenchmarkError(f"{binary} {mode} run failed; cold requires verified eviction") from None
        result, = json.loads(report.read_bytes())["results"]
        measurements[mode] = summarize(result, runs)
        if mode == "cold":
            if (work / (binary + ".checks")).read_bytes() != b"0" * runs:
                raise BenchmarkError("eviction check count mismatch")
            measurements[mode].update(verified_evictions=runs, resident_pages_before_each=0)
    return measurements


def tree_usage(root):
    """Count regular files and installed package instances; du-style bytes per inode."""
    logical = allocated = files = packages = 0
    seen = set()

    def fail(error):
        raise error

    for directory, dirs, names in os.walk(root, onerror=fail):
        base = Path(directory)
        if "package.json" in names and (base.parent.name == "node_modules" or (
                base.parent.name.startswith("@") and base.parent.parent.name == "node_modules")):
            packages += 1
        entries = dirs + names
        if base == root:
            entries.append(".")
        for name in entries:
            info = (base / name).lstat()
            files += stat.S_ISREG(info.st_mode)
            key = (info.st_dev, info.st_ino)
            if key not in seen:
                seen.add(key)
                logical += info.st_size
                allocated += info.st_blocks * 512
    return {"logical_bytes": logical, "allocated_bytes": allocated,
            "file_count": files, "package_count": packages}


def audit_summary(proc):
    data = json.loads(proc.stdout)
    if "error" in data or proc.returncode not in (0, 1):
        return {"error": "registry_or_npm_error"}
    counts = {k: data["metadata"]["vulnerabilities"][k] for k in SEVERITIES}
    if not all(type(n) is int and n >= 0 for n in counts.values()):
        return {"error": "invalid_counts"}
    # Modern npm repeats advisories across dependencies. String entries are
    # references to other packages, not additional advisory identifiers.
    sources = {int(via["source"]) for item in data["vulnerabilities"].values()
               for via in item["via"] if isinstance(via, dict)}
    return {"vulnerabilities": counts, "unique_advisories": len(sources),
            "advisory_sources": sorted(sources), "error": None}


def audit(prefix, work, env, npm):
    # Run after all measurements. Avoid project .npmrc, ambient credentials and
    # CLI preload flags. The lock contains only the isolated public install.
    dest = work / "audit"
    dest.mkdir()
    if not (prefix / "package-lock.json").is_file():
        return {"error": "missing_lockfile"}
    for name in ("package.json", "package-lock.json"):
        if (prefix / name).is_file():
            shutil.copyfile(prefix / name, dest / name)
    try:
        proc = run([npm, "audit", "--json", "--registry=https://registry.npmjs.org/",
                    "--fetch-retries=0", "--ignore-scripts"], dest, env, timeout=90, check=False)
        return audit_summary(proc)
    except subprocess.TimeoutExpired:
        return {"error": "timeout"}
    except (KeyError, TypeError, ValueError, AttributeError):
        return {"error": "invalid_npm_response"}


def machine():
    return {
        "os": "Linux", "kernel": re.match(r"[\d.]+", platform.release())[0],
        "arch": platform.machine(), "python": platform.python_version(),
        "logical_cpus": os.cpu_count(), "available_cpus": len(os.sched_getaffinity(0)),
        "memory_bytes": os.sysconf("SC_PHYS_PAGES") * mmap.PAGESIZE,
        "page_bytes": mmap.PAGESIZE,
    }


def benchmark(bsf, prefix, runs, work):
    node, npm, hyperfine = map(executable, ("node", "npm", "hyperfine"))
    env = clean_env(work, node)
    # Resolve the checked-in guard ourselves. Never inherit caller NODE_OPTIONS.
    guard = Path(__file__).resolve().with_name("loopback.cjs")
    if not guard.is_file():
        raise BenchmarkError("missing loopback guard")
    sf_env = dict(env, NODE_OPTIONS="--require=" + json.dumps(str(guard), ensure_ascii=False))
    modules = prefix / "node_modules"
    package = modules / "@salesforce" / "cli"
    manifest = json.loads((package / "package.json").read_bytes())
    entry = (package / manifest["bin"]["sf"]).resolve(strict=True)
    if not entry.is_relative_to(package.resolve()) or manifest["name"] != "@salesforce/cli":
        raise BenchmarkError("invalid isolated sf installation")
    (work / "sf").symlink_to(entry)
    bsf_cmd, sf_cmd = ["./bsf"], ["./node", "./sf"]
    native = private_copy(bsf, work / "bsf")
    runtime = private_copy(node, work / "node")
    native["ldd"] = ldd_summary(work, env)
    native["version"] = version(bsf_cmd, work, env, "bsf ")
    runtime["version"] = version(["./node"], work, sf_env, "v")
    sf_version = version(sf_cmd, work, sf_env, "@salesforce/cli/")
    if sf_version != manifest["version"]:
        raise BenchmarkError("sf version differs from the installed package")
    report = {
        "started_utc": datetime.now(timezone.utc).isoformat(),
        "machine": machine(),
        "hyperfine": version([hyperfine], work, env, "hyperfine "),
        "npm": version([npm], work, env),
        "method": {
            "argument": "--version", "shell": "none", "runs": runs, "warmups": WARMUPS,
            "p95": "nearest rank", "process": "fresh per run",
            "cold": "POSIX_FADV_DONTNEED + mincore before each run on a private executable copy "
                    "(bsf or Node binary only); OS, shared libraries and node_modules not evicted",
        },
        "bsf": native, "sf": {"version": sf_version, "node": runtime},
    }
    native.update(measure(bsf_cmd, runs, work, env, hyperfine))
    report["sf"].update(measure(sf_cmd, runs, work, sf_env, hyperfine))
    report["sf"]["node_modules"] = tree_usage(modules)
    report["sf"]["audit"] = audit(prefix, work, env, npm)
    return report


def main():
    if sys.argv[1:] in (["--evict", "bsf"], ["--evict", "node"]):
        evict(sys.argv[2])
        return
    parser = Parser(prog="startup.py", description=__doc__)
    parser.add_argument("--bsf", required=True, type=Path)
    parser.add_argument("--sf-prefix", required=True, type=Path)
    parser.add_argument("--runs", default=50, type=int)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    if args.runs < 1:
        raise BenchmarkError("--runs must be positive")
    if sys.platform != "linux":
        raise BenchmarkError("requires Linux for verified executable eviction")
    bsf, prefix = args.bsf.resolve(strict=True), args.sf_prefix.resolve(strict=True)
    if (args.out.exists() and args.out.samefile(bsf)) or args.out.resolve().is_relative_to(prefix / "node_modules"):
        raise BenchmarkError("output must not overwrite benchmark inputs")
    with tempfile.TemporaryDirectory() as tmp:
        report = benchmark(bsf, prefix, args.runs, Path(tmp))
    args.out.write_text(json.dumps(report, indent=2, allow_nan=False) + "\n", encoding="utf-8")


if __name__ == "__main__":
    try:
        main()
    except BenchmarkError as error:
        sys.exit(f"startup: {error}")
    except (OSError, subprocess.SubprocessError, LookupError, ValueError, TypeError, AttributeError):
        sys.exit("startup: check native release, npm prefix, Linux tools, guard and writable output")
