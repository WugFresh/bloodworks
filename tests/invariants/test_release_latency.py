"""Exercise the release harness without relying on CI host speed."""

from collections import Counter
from pathlib import Path

import pytest

from . import REPO_ROOT


@pytest.fixture
def latency(monkeypatch):
    monkeypatch.syspath_prepend(str(REPO_ROOT))
    from ops.release import latency

    return latency


def test_windows_net_of_spawn_floor(latency, monkeypatch, tmp_path):
    monkeypatch.setenv("SystemRoot", str(tmp_path))
    control = (tmp_path / "System32" / "cmd.exe", "/d", "/c", "exit", "0")
    exe = Path("bsf.exe")
    calls = Counter()

    def measure(argv):
        args = tuple(argv)
        calls[args] += 1
        if args == control:
            return 90_000_000 if calls[args] == 1 else 10_000_000
        return {"--version": 9_000_000, "--help": 17_999_999, "doctor": 18_000_000}[argv[1]]

    monkeypatch.setattr(latency, "measure", measure)
    receipt = latency.benchmark(exe, "bsf", "windows-x64")
    assert receipt["samples"] == 21
    assert calls == {
        control: 21,
        (exe, "--version"): 21,
        (exe, "--help"): 21,
        (exe, "doctor", "--json"): 21,
    }
    assert receipt["windows_spawn_baseline_ms"] == 10
    commands = receipt["commands"]
    assert commands["--version"]["net_median_ms"] == 0
    assert commands["--help"]["net_median_ms"] == 7.999999
    assert commands["doctor --json"]["median_ms"] == 18
    with pytest.raises(SystemExit, match="doctor --json"):
        latency.enforce(receipt)
    commands["doctor --json"]["net_median_ms"] = 7.999999
    latency.enforce(receipt)


@pytest.mark.parametrize("target", ["macos-arm64", "macos-x64"])
def test_macos_net_of_spawn_floor(latency, monkeypatch, target):
    monkeypatch.delenv("SystemRoot", raising=False)
    control = (Path("/usr/bin/true"),)
    exe = Path("bsf")
    calls = Counter()

    def measure(argv):
        args = tuple(argv)
        calls[args] += 1
        if args == control:
            return 12_000_000 if calls[args] == 1 else 4_500_000
        return {"--version": 4_800_000, "--help": 9_499_999, "doctor": 9_500_000}[argv[1]]

    monkeypatch.setattr(latency, "measure", measure)
    receipt = latency.benchmark(exe, "bsf", target)
    assert calls == {
        control: 21,
        (exe, "--version"): 21,
        (exe, "--help"): 21,
        (exe, "doctor", "--json"): 21,
    }
    assert receipt["macos_spawn_baseline_ms"] == 4.5
    assert "windows_spawn_baseline_ms" not in receipt
    commands = receipt["commands"]
    assert commands["--version"]["net_median_ms"] == pytest.approx(0.3)
    assert commands["--help"]["net_median_ms"] == pytest.approx(4.999999)
    assert commands["doctor --json"]["median_ms"] == 9.5
    with pytest.raises(SystemExit, match="doctor --json"):
        latency.enforce(receipt)
    commands["doctor --json"]["net_median_ms"] = 4.999999
    latency.enforce(receipt)


@pytest.mark.parametrize("target", ["linux-x64", "linux-x64-baseline", "linux-arm64"])
def test_linux_requires_strict_raw_median(latency, monkeypatch, target):
    monkeypatch.delenv("SystemRoot", raising=False)
    monkeypatch.setattr(latency, "measure", lambda argv: 4_999_999)
    receipt = latency.benchmark(Path("bsf"), "bsf", target)
    assert "windows_spawn_baseline_ms" not in receipt
    assert "macos_spawn_baseline_ms" not in receipt
    latency.enforce(receipt)
    receipt["commands"]["--version"]["median_ms"] = 5
    with pytest.raises(SystemExit, match="median_ms"):
        latency.enforce(receipt)
