"""Gate fresh-process startup of the exact packaged executable on a native runner."""

import json
import os
import platform
import statistics
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path

SAMPLES = 21


def measure(argv):
    start = time.perf_counter_ns()
    subprocess.run(argv, stdout=subprocess.DEVNULL, check=True)
    return time.perf_counter_ns() - start


def spawn_control(target):
    if target == "windows-x64":
        cmd = Path(os.environ["SystemRoot"]) / "System32" / "cmd.exe"
        return "windows_spawn_baseline_ms", [cmd, "/d", "/c", "exit", "0"]
    if target.startswith("macos-"):
        return "macos_spawn_baseline_ms", [Path("/usr/bin/true")]
    return None, None


def benchmark(exe, app, target):
    commands = {"--version": [exe, "--version"], "--help": [exe, "--help"]}
    if app == "bsf":
        commands["doctor --json"] = [exe, "doctor", "--json"]
    timings = {key: [] for key in commands}
    baseline = []
    baseline_key, control = spawn_control(target)

    # Interleave the control and commands so they see the same runner load.
    for _ in range(SAMPLES):
        if control is not None:
            baseline.append(measure(control))
        for key, argv in commands.items():
            timings[key].append(measure(argv))

    report = {"target": target, "samples": SAMPLES, "commands": {}}
    if baseline:
        floor = statistics.median(baseline)
        report[baseline_key] = floor / 1_000_000
    for key, samples in timings.items():
        median = statistics.median(samples)
        result = {
            "first_ms": samples[0] / 1_000_000,
            "median_ms": median / 1_000_000,
            "p95_ms": sorted(samples)[-2] / 1_000_000,
        }
        if baseline:
            # Subtract integer nanoseconds before converting at the millisecond boundary.
            result["net_median_ms"] = max(0, median - floor) / 1_000_000
        report["commands"][key] = result
    return report


def enforce(receipt):
    target = receipt["target"]
    if target == "windows-x64":
        metric, limit = "net_median_ms", 8.0
    elif target.startswith("macos-"):
        metric, limit = "net_median_ms", 5.0
    else:
        metric, limit = "median_ms", 5.0
    for name, durations in receipt["commands"].items():
        if durations[metric] >= limit:
            raise SystemExit(f"{name}: {metric} must be <{limit} ms")


def main():
    app, target = os.environ["APP"], os.environ["TARGET"]
    if (target == "windows-x64") != (os.name == "nt"):
        raise SystemExit("Release target does not match host OS")
    stem = f"{app}-{os.environ['VERSION']}-{target}"
    exe = Path.cwd() / (app + ".exe" if os.name == "nt" else app)
    if os.name == "nt":
        with zipfile.ZipFile(stem + ".zip") as archive:
            exe.write_bytes(archive.read(exe.name))
    else:
        with tarfile.open(stem + ".tar.gz", "r:gz") as archive:
            exe.write_bytes(archive.extractfile(exe.name).read())
        exe.chmod(0o755)
    with tempfile.TemporaryDirectory() as home:
        os.environ["BSF_HOME"] = home
        receipt = benchmark(exe, app, target)
    receipt.update(
        cpu=platform.machine(), bytes=exe.stat().st_size, commit=os.environ["GITHUB_SHA"]
    )
    report = json.dumps(receipt, indent=2)
    print(report)
    Path(stem + ".latency.json").write_text(report + "\n", encoding="utf-8")
    enforce(receipt)


if __name__ == "__main__":
    main()
