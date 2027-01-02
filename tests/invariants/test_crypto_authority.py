"""Require AWS-LC where used; Blood 0.0.30's bindings are still pre-audit."""

import re
from pathlib import Path

from . import REPO_ROOT, blood_text, sources
from .test_architecture_boundaries import dependency_graph

# Exact, whitespace-insensitive declarations by manifest. Treat new sources,
# callbacks, capabilities, grant chains and even field changes as review events.
ALLOWED_AUTHORITY = {
    "apps/bsf/package.blood": {
        'Dep { name: "crypto.awslc", source: .Blood, caps: [.Random], allow_ffi: true }',
        'Dep { name: "tls.awslc", source: .Blood, caps: [.Fs, .Random], allow_ffi: true }',
        'Dep { name: "sfdc_core", caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio], allow_ffi: true }',
        'Dep { name: "sfdc_api", caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio], allow_ffi: true }',
    },
    "pkg/sfdc_api/package.blood": {
        'Dep { name: "sfdc_core", caps: [.Clock, .Env, .Fs, .Net, .Process, .Random, .Scheduler, .Stdio], allow_ffi: true }',
    },
    "pkg/sfdc_core/package.blood": {
        'Dep { name: "crypto.awslc", source: .Blood, caps: [.Random], allow_ffi: true }',
        'Dep { name: "tls.awslc", source: .Blood, caps: [.Fs, .Random], allow_ffi: true }',
    },
    "workspace.blood": {
        'Grant { via: ["http", "tls.io"], source: .Blood, caps: [.Fs, .Net] }',
        'Grant { via: ["sql.sqlite", "bsqlite"], source: .Blood, caps: [.Clock, .Fs, .Random, .Stdio] }',
    },
}


def check_authority(root: Path, allowed=ALLOWED_AUTHORITY) -> None:
    manifests = [root / "workspace.blood"]
    manifests.extend(path for path in sources(root) if path.name == "package.blood")
    for path in manifests:
        text = blood_text(path, manifest=True)
        rel = path.relative_to(root).as_posix()
        if rel == "apps/bsf/package.blood" and "allow_ffi" in text:
            # 0.0.30 requires direct root approval of both FFI layers.
            # Approval is specific to the complete native transport bundle.
            entry = blood_text(path.parent / "src/main.blood")
            assert re.search(r"provide\s*\{[^}]*\bsfdc_core\.Native\b", entry), (
                "allow_ffi requires the transport bundle"
            )
            assert all(
                re.sub(r"\s+", "", block) in re.sub(r"\s+", "", text)
                for block in allowed[rel]
            ), "allow_ffi requires the complete transport dependencies"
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
    adapter = root / "pkg/sfdc_core/src/transport.blood"
    updater = root / "apps/bsf/src/update.blood"
    allowed_update_prefixes = (
        "https://api.github.com/repos/WugFresh/bloodworks/",
        "https://github.com/WugFresh/bloodworks/releases/download/",
        "https://objects.githubusercontent.com/",
        "https://release-assets.githubusercontent.com/",
    )
    if adapter.exists():
        # Bundles can be provided only at a root. Verify the actual bindings
        # before giving downstream apps credit for using the named bundle.
        raw_adapter = blood_text(adapter)
        assert "github" not in raw_adapter.lower(), (
            f"{adapter}: keep sfdc_core transport Salesforce-only"
        )
        bindings = re.sub(r"\s+", "", raw_adapter)
        assert "layerAwsLc={crypto.awslc.Sys,crypto.awslc.Live,tls.awslc.Sys,tls.awslc.Live}" in bindings
        assert "layerNative={AwsLc,http.DnsLookup,std.tasks.PoolTasks,http.Client.Live}" in bindings
        assert "http.Client.Decompress(MAX_RESPONSE)" in bindings
    if updater.exists():
        raw_updater = Path(updater).read_text(encoding="utf-8")
        stripped_updater = blood_text(updater)
        assert not re.search(
            r"\bRedirects\b|\bexecute_with_redirects\b|\bexecute_with_retry_and_redirects\b",
            stripped_updater,
        ), f"{updater}: automatic HTTP redirect middleware forbidden; verify single-hop CDN target explicitly"
        for url_match in re.finditer(r"https?://[^\s\"'`]+", raw_updater):
            literal = url_match.group(0)
            assert any(
                literal.startswith(prefix) for prefix in allowed_update_prefixes
            ), f"{updater}: unapproved update URL origin {literal!r}"
    required = {name: set() for name in graph}
    providers = {name: set() for name in graph}
    for path in sources(root):
        if path.name.endswith("_tests.blood"):
            continue
        text = blood_text(path, manifest=path.name == "package.blood")
        for match in re.finditer(r"\.\s*Unaudited\b|\bhttp\s*\.\s*tls\s*\.\s*Live\b", text):
            line = text.count("\n", 0, match.start()) + 1
            raise AssertionError(f"{path}:{line}: unaudited provider; use AWS-LC")
        name = path.relative_to(root).parts[1]
        if path.name == "package.blood":
            required[name].update(
                re.findall(r'\bname\s*:\s*"(crypto|tls)(?:\.awslc)?"', text)
            )
            continue
        if path not in (adapter, updater):
            assert not re.search(r"\bhttp\s*\.|\btls\s*\.(?!\s*awslc\b)", text), (
                f"{path}: isolate HTTP and TLS in the transport adapter"
            )
        if path != adapter and name == "bsf" and adapter.exists():
            assert not re.search(r"\b(?:tls|crypto)\s*\.\s*awslc\b", text), (
                f"{path}: consume AWS-LC through the transport adapter"
            )
        for block in re.findall(r"\bprovide\s*\{([^}]*)}", text):
            providers[name].update(re.findall(r"\b(crypto|tls)\.awslc\.Live\b", block))
            if adapter.exists() and re.search(r"\bsfdc_core\.(Native|AwsLc)\b", block):
                providers[name].update(("crypto", "tls"))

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
