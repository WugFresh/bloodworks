"""Validate release inputs before turning them into matrix jobs or tags."""

import json
import re
from pathlib import Path

from . import REPO_ROOT, blood_text
from .test_architecture_boundaries import dependency_graph

RUNNERS = {
    "windows-x64": "windows-2025",
    "linux-x64": "ubuntu-24.04",
    "linux-x64-baseline": "ubuntu-24.04",
    "linux-arm64": "ubuntu-24.04-arm",
    "macos-arm64": "macos-15",
}


def check_license(root: Path) -> None:
    for name in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
        path = root / name
        assert path.is_file() and path.stat().st_size, f"Missing or empty {name}"
    license_text = " ".join((root / "LICENSE").read_text(encoding="utf-8").split())
    assert "Apache License Version 2.0, January 2004" in license_text
    assert "END OF TERMS AND CONDITIONS" in license_text
    notice = " ".join((root / "NOTICE").read_text(encoding="utf-8").lower().split())
    assert "salesforce" in notice and "trademark" in notice, "Missing trademark notice"
    assert re.search(r"\b(?:not|no|non[- ])\b.{0,60}affiliat", notice), (
        "NOTICE must disclaim Salesforce affiliation"
    )


def registry(root: Path) -> dict:
    entries = json.loads((root / "ops/release/apps.json").read_text(encoding="utf-8"))[
        "apps"
    ]
    apps = {entry["name"]: entry for entry in entries}
    assert len(apps) == len(entries) and apps, "Empty or duplicate app registration"
    folders = {d.name for d in (root / "apps").iterdir() if d.is_dir()}
    assert apps.keys() == folders, f"App registry mismatch: {apps.keys() ^ folders}"
    for name, entry in apps.items():
        assert re.fullmatch(r"[a-z][a-z0-9_]*", name), f"Invalid app name: {name}"
        version = entry["version"]
        assert re.fullmatch(r"(?:0|[1-9]\d*)(?:\.(?:0|[1-9]\d*)){2}", version, re.ASCII)
        folder = root / "apps" / name
        assert (folder / "VERSION").read_text(encoding="utf-8").strip() == version, (
            f"{name}: VERSION disagrees with registry"
        )
        manifest = blood_text(folder / "package.blood", manifest=True)
        assert re.search(rf'\bversion\s*:\s*"{re.escape(version)}"', manifest), (
            f"{name}: package.blood version disagrees with registry"
        )
        assert re.search(rf'\bentry\s*:\s*"{name}\.main"', manifest), (
            f"Missing {name}.main"
        )
        assert entry["package_dir"] == f"apps/{name}"
        assert entry["entrypoint"] in {
            f"apps/{name}/main.blood",
            f"apps/{name}/src/main.blood",
        }
        entry_path = root / entry["entrypoint"]
        assert entry_path.is_file(), f"{name}: missing entrypoint"
        entry_source = entry_path.read_text(encoding="utf-8")
        banner_versions = re.findall(
            rf'\b{re.escape(name)}\s+(\d+\.\d+\.\d+)\\n', entry_source
        )
        if root == REPO_ROOT and name == "bsf":
            assert banner_versions, f"{name}: missing --version literal in {entry['entrypoint']}"
        for found in banner_versions:
            assert found == version, (
                f"{name}: {entry['entrypoint']} embeds {found}, expected {version}"
            )
        mcp_path = folder / "src/mcp.blood"
        if mcp_path.is_file():
            mcp_source = mcp_path.read_text(encoding="utf-8")
            mcp_versions = re.findall(
                rf'Session\.Config\.new\(\s*"{re.escape(name)}"\s*,\s*"([^"]+)"\s*\)',
                mcp_source,
            )
            assert mcp_versions == [version], (
                f"{name}: src/mcp.blood MCP version {mcp_versions} disagrees with {version}"
            )
        assert entry["description"].strip()
        targets = entry["targets"]
        assert (
            targets
            and len(set(targets)) == len(targets)
            and set(targets) <= RUNNERS.keys()
        )
    return apps


def release_plan(
    root: Path, requested: str, changed: list[str], *, tag: str | None = None
) -> list[dict]:
    """Publish one registered version, or rebuild affected consumers on main."""
    apps = registry(root)
    if tag is not None:
        name, separator, version = tag.partition("-v")
        if requested or not separator or name not in apps or version != apps[name]["version"]:
            raise ValueError("Tag must match a registered <app>-v<version>")
        return [apps[name]]
    graph = dependency_graph(root)
    if requested:
        if requested not in apps:
            raise ValueError("Unknown app")
        selected = {requested}
    else:
        selected = set()
        for path in changed:
            if path.startswith(("apps/", "pkg/")):
                selected.add(path.split("/")[1])
            elif path.startswith(
                ("ops/release/", "ops/toolchain/", ".github/workflows/")
            ) or path in {
                "workspace.blood",
                "package.lock",
                "LICENSE",
                "NOTICE",
                "THIRD_PARTY_NOTICES.md",
            }:
                selected.update(apps)
        while (
            added := {name for name, deps in graph.items() if deps & selected}
            - selected
        ):
            selected.update(added)
    return [entry for name, entry in apps.items() if name in selected]


def test_apps_registry():
    registry(REPO_ROOT)


def test_bsf_native_release_matrix():
    [app] = release_plan(REPO_ROOT, "bsf", [])
    assert {target: RUNNERS[target] for target in app["targets"]} == {
        "windows-x64": "windows-2025",
        "linux-x64": "ubuntu-24.04",
        "linux-x64-baseline": "ubuntu-24.04",
        "linux-arm64": "ubuntu-24.04-arm",
        "macos-arm64": "macos-15",
    }


def test_apache_license_and_notice():
    check_license(REPO_ROOT)
