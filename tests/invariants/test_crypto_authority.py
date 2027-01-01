"""Require AWS-LC where used; Blood 0.0.30's bindings are still pre-audit."""

import re
from pathlib import Path

from . import REPO_ROOT, blood_text, sources
from .test_architecture_boundaries import dependency_graph

# Exact, whitespace-insensitive declarations by manifest. Treat new sources,
# callbacks, capabilities, grant chains and even field changes as review events.
ALLOWED_AUTHORITY = {
    "pkg/wug_vault/package.blood": {
        'Dep { name: "crypto.awslc", source: .Blood, allow_ffi: true }',
    },
    "pkg/sfdc_core/package.blood": {
        'Dep { name: "crypto.awslc", source: .Blood, allow_ffi: true }',
        'Dep { name: "tls.awslc", source: .Blood, allow_ffi: true }',
    },
    "pkg/sfdc_project/package.blood": {
        'Dep { name: "bsqlite", source: .Blood, allow_ffi: true }',
    },
    "workspace.blood": {
        'Grant { via: ["tls.awslc", "crypto.awslc"], source: .Blood, allow_ffi: true }',
        'Grant { via: ["sql.sqlite", "bsqlite"], source: .Blood, caps: [.Clock, .Fs, .Random, .Stdio] }',
    },
}


def check_authority(root: Path, allowed=ALLOWED_AUTHORITY) -> None:
    manifests = [root / "workspace.blood"]
    manifests.extend(path for path in sources(root) if path.name == "package.blood")
    for path in manifests:
        text = blood_text(path, manifest=True)
        rel = path.relative_to(root).as_posix()
        for declaration in allowed.get(rel, ()):
            # Match the entire reviewed block; never allow by dependency name alone.
            pattern = r"\s*".join(
                map(re.escape, re.findall(r'"[^"]*"|\w+|\S', declaration))
            )
            text = re.sub(r"\b" + pattern, "", text)
        assert not re.search(
            r"\bGrant\b|\ballow_callbacks\b|\ballow_ffi\s*:\s*(?!false\b)\S", text
        ), (
            f"{rel}: unreviewed Grant, allow_callbacks or allow_ffi; review the full declaration"
        )


def check_crypto(root: Path) -> None:
    graph = dependency_graph(root)
    required = {name: set() for name in graph}
    providers = {name: set() for name in graph}
    for path in sources(root):
        if path.name.endswith("_tests.blood"):
            continue
        text = blood_text(path, manifest=path.name == "package.blood")
        for match in re.finditer(r"\.\s*Unaudited\b", text):
            line = text.count("\n", 0, match.start()) + 1
            raise AssertionError(f"{path}:{line}: unaudited provider; use AWS-LC")
        name = path.relative_to(root).parts[1]
        if path.name == "package.blood":
            required[name].update(
                re.findall(r'\bname\s*:\s*"(crypto|tls)(?:\.awslc)?"', text)
            )
            continue
        for block in re.findall(r"\bprovide\s*\{([^}]*)}", text):
            providers[name].update(re.findall(r"\b(crypto|tls)\.awslc\.Live\b", block))

    for folder in (root / "apps").iterdir():
        if not folder.is_dir():
            continue
        reachable = {folder.name}
        while added := set().union(*(graph[m] for m in reachable)) - reachable:
            reachable.update(added)
        needed = set().union(*(required[m] for m in reachable))
        supplied = set().union(*(providers[m] for m in reachable))
        assert not needed - supplied, (
            f"{folder}: missing AWS-LC providers for {needed - supplied}"
        )


def test_crypto_authority():
    check_crypto(REPO_ROOT)


def test_ffi_authority():
    check_authority(REPO_ROOT)
