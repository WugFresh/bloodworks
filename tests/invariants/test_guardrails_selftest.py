"""Exercise each guardrail against isolated workspaces, not the checkout."""

import json
import os
import subprocess

import pytest

from .test_apps_registry import check_license, registry, release_plan
from .test_architecture_boundaries import dependency_graph
from .test_crypto_authority import check_authority, check_crypto
from .test_file_size_budget import BACKSTOP_LINES, check_budget
from .test_rules_references import (
    check_public_metadata,
    check_public_references,
    check_rules,
)


def write(root, path, text):
    file = root / path
    file.parent.mkdir(parents=True, exist_ok=True)
    file.write_text(text, encoding="utf-8")


@pytest.fixture
def repo(tmp_path):
    write(tmp_path, "CLAUDE.md", "@AGENTS.md\n")
    write(tmp_path, "AGENTS.md", "- [Map](.cursor/rules/map.mdc)")
    write(tmp_path, ".cursor/rules/map.mdc", "Map")
    write(
        tmp_path,
        "LICENSE",
        "Apache License\nVersion 2.0, January 2004\nEND OF TERMS AND CONDITIONS",
    )
    write(
        tmp_path, "NOTICE", "Salesforce is a trademark. Not affiliated with Salesforce."
    )
    write(tmp_path, "THIRD_PARTY_NOTICES.md", "Blood — MIT")
    write(tmp_path, "workspace.blood", 'Workspace { members: ["apps/*", "pkg/*"] }')
    write(tmp_path, "pkg/common/package.blood", 'Package { name: "common" }')
    write(
        tmp_path,
        "pkg/api/package.blood",
        'Package { name: "api", deps: [Dep { name: "common" }] }',
    )
    entries = []
    for name, src in [("bsf", "src/"), ("other", "")]:
        folder = f"apps/{name}"
        deps = ', deps: [Dep { name: "api" }]' if name == "bsf" else ""
        write(
            tmp_path,
            f"{folder}/package.blood",
            f'Package {{ name: "{name}", version: "0.1.0", entry: "{name}.main"{deps} }}',
        )
        write(tmp_path, f"{folder}/VERSION", "0.1.0\n")
        main = f"{folder}/{src}main.blood"
        write(tmp_path, main, f"namespace {name}\npub fn main() {{}}")
        entries.append(
            {
                "name": name,
                "package_dir": folder,
                "version": "0.1.0",
                "entrypoint": main,
                "description": name,
                "targets": ["linux-x64"],
            }
        )
    write(tmp_path, "ops/release/apps.json", json.dumps({"apps": entries}))
    return tmp_path


@pytest.mark.parametrize(
    "check",
    [
        check_rules,
        check_license,
        dependency_graph,
        check_budget,
        check_crypto,
        check_authority,
        registry,
    ],
)
def test_compliant_workspace(repo, check):
    check(repo)


def test_private_reference_in_tracked_content(repo, monkeypatch):
    # Do not inherit the caller's index or worktree when running under a hook.
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    path = ".github/workflows/fixture.yml"
    write(repo, path, "# " + "WuGFrEsH" + "oS")
    check_public_references(repo)  # Untracked.
    subprocess.run(["git", "add", path], cwd=repo, check=True)
    with pytest.raises(AssertionError, match="tracked content"):
        check_public_references(repo)
    write(repo, path, "# WugFresh/bloodworks by Wug Fresh: wug_cli, wug_vault")
    with pytest.raises(AssertionError, match="tracked content"):
        check_public_references(repo)  # Still staged.
    subprocess.run(["git", "add", path], cwd=repo, check=True)
    check_public_references(repo)


@pytest.mark.parametrize("field", ["title", "body", "messages"])
def test_private_reference_in_metadata(field):
    metadata = dict.fromkeys(
        ("title", "body", "messages"),
        "WugFresh/bloodworks by Wug Fresh: wug_cli, wug_vault",
    )
    check_public_metadata(**metadata)
    metadata[field] = "WUGFRESH" + "OS"
    with pytest.raises(AssertionError, match="Private project reference"):
        check_public_metadata(**metadata)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("CLAUDE.md", "@AGENTS.md\nMore instructions"),
        ("AGENTS.md", ".cursor/rules/map.mdc .cursor/rules/map.mdc"),
        ("AGENTS.md", ".cursor/rules/stale.mdc"),
        (".cursor/rules/new.mdc", "Absent from index"),
    ],
)
def test_rules_drift(repo, path, text):
    write(repo, path, text)
    with pytest.raises(AssertionError):
        check_rules(repo)


@pytest.mark.parametrize(
    ("path", "text"),
    [
        ("LICENSE", "MIT"),
        ("NOTICE", "Salesforce is a trademark."),
        ("NOTICE", "Not affiliated with Salesforce."),
    ],
)
def test_license_drift(repo, path, text):
    write(repo, path, text)
    with pytest.raises(AssertionError):
        check_license(repo)


@pytest.mark.parametrize("name", ["LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"])
def test_missing_release_notice(repo, name):
    (repo / name).unlink()
    with pytest.raises(AssertionError, match=name):
        check_license(repo)


@pytest.mark.parametrize(
    ("path", "text", "error"),
    [
        ("apps/other/main.blood", "bsf.main()", "forbidden"),
        ("pkg/common/io.blood", "other.read()", "forbidden"),
        (
            "pkg/api/package.blood",
            'Package { name: "api", deps: [Dep { name: "bsf" }] }',
            "forbidden",
        ),
        (
            "apps/other/package.blood",
            'Package { name: "other", deps: [Dep { name: "alias", source: .Path { path: "../bsf" } }] }',
            "forbidden",
        ),
        (
            "pkg/common/package.blood",
            'Package { name: "common", deps: [Dep { name: "api" }] }',
            "cycle",
        ),
    ],
)
def test_boundaries(repo, path, text, error):
    write(repo, path, text)
    with pytest.raises(AssertionError, match=error):
        dependency_graph(repo)


def test_size_ratchet(repo):
    path = "pkg/common/large.blood"
    write(repo, path, "\n" * (BACKSTOP_LINES + 1))
    with pytest.raises(AssertionError, match="exceeds"):
        check_budget(repo)
    budget = {path: BACKSTOP_LINES + 1}
    check_budget(repo, budget)
    write(repo, path, "\n" * (BACKSTOP_LINES + 2))
    with pytest.raises(AssertionError, match="exceeds"):
        check_budget(repo, budget)
    write(repo, path, "\n" * BACKSTOP_LINES)
    check_budget(repo)
    with pytest.raises(AssertionError, match="stale"):
        check_budget(repo, budget)


@pytest.mark.parametrize("path", ["apps/bsf/src/main.blood", "pkg/api/network.blood"])
def test_unaudited_provider(repo, path):
    write(repo, "pkg/common/mock_tests.blood", "tls.Unaudited")
    write(repo, path, '// crypto.Unaudited\n"tls.Unaudited"')
    check_crypto(repo)
    write(repo, path, "provide { crypto .\n Unaudited }")
    with pytest.raises(AssertionError, match="unaudited"):
        check_crypto(repo)
    write(repo, path, "provide { http . tls .\n Live }")
    with pytest.raises(AssertionError, match="unaudited"):
        check_crypto(repo)
    write(repo, path, "http.Client.get(url)?")
    with pytest.raises(AssertionError, match="transport adapter"):
        check_crypto(repo)


def test_transitive_backend(repo):
    write(
        repo,
        "pkg/api/package.blood",
        'Package { name: "api", deps: [Dep { name: "tls" }] }',
    )
    with pytest.raises(AssertionError, match="AWS-LC"):
        check_crypto(repo)
    write(repo, "apps/bsf/src/main.blood", "provide { tls.awslc.Sys, tls.awslc.Live }")
    check_crypto(repo)


def test_update_adapter_origin_and_redirect_guard(repo):
    write(
        repo,
        "apps/bsf/src/update.blood",
        'namespace bsf\nconst U: str = "https://api.github.com/repos/WugFresh/bloodworks/releases"\nfn f() { let _ = http.ClientRequest.get(U) }\n',
    )
    check_crypto(repo)
    write(
        repo,
        "apps/bsf/src/update.blood",
        'namespace bsf\nfn f() { provide { http.Client.Redirects(cfg) } {} }\n',
    )
    with pytest.raises(AssertionError, match="redirect"):
        check_crypto(repo)
    write(
        repo,
        "apps/bsf/src/update.blood",
        'namespace bsf\nconst BAD: str = "https://evil.example/payload.zip"\n',
    )
    with pytest.raises(AssertionError, match="unapproved update URL"):
        check_crypto(repo)


def test_ffi_scope_and_source(repo):
    dep = 'Dep { name: "crypto.awslc", source: .Blood, caps: [.Random], allow_ffi: true }'
    path = "pkg/sfdc_core/package.blood"
    write(repo, path, dep)
    check_authority(repo)
    write(repo, path, dep.replace(".Blood", '.Git { url: "https://invalid.example" }'))
    with pytest.raises(AssertionError, match="allow_ffi"):
        check_authority(repo)
    write(repo, path, dep)
    write(repo, "apps/bsf/package.blood", dep)
    with pytest.raises(AssertionError, match="allow_ffi"):
        check_authority(repo)


def test_unreviewed_grant(repo):
    write(repo, "workspace.blood", 'Grant { via: ["http", "other"], source: .Blood }')
    with pytest.raises(AssertionError, match="Grant"):
        check_authority(repo)


def test_sqlite_grant_cannot_grow(repo):
    grant = 'Grant { via: ["sql.sqlite", "bsqlite"], source: .Blood, caps: [.Clock, .Fs, .Random, .Stdio] }'
    write(repo, "workspace.blood", grant)
    check_authority(repo)
    write(repo, "workspace.blood", grant.replace(".Fs", ".Fs, .Net"))
    with pytest.raises(AssertionError, match="Grant"):
        check_authority(repo)


def test_unreviewed_callback(repo):
    write(
        repo,
        "pkg/api/package.blood",
        'Dep { name: "diff", allow_callbacks: ["other"] }',
    )
    with pytest.raises(AssertionError, match="allow_callbacks"):
        check_authority(repo)


def test_manifest_version_drift(repo):
    path = "apps/bsf/package.blood"
    write(repo, path, (repo / path).read_text().replace("0.1.0", "0.2.0"))
    with pytest.raises(AssertionError, match="version"):
        registry(repo)


def test_source_and_mcp_version_drift(repo):
    write(
        repo,
        "apps/bsf/src/main.blood",
        'namespace bsf\npub fn main() { let _ = "bsf 0.9.9\\n" }',
    )
    with pytest.raises(AssertionError, match="0.9.9"):
        registry(repo)
    write(
        repo,
        "apps/bsf/src/main.blood",
        'namespace bsf\npub fn main() { let _ = "bsf 0.1.0\\n" }',
    )
    write(
        repo,
        "apps/bsf/src/mcp.blood",
        'namespace bsf\nfn s() { mcp.Session.Config.new("bsf", "0.9.9") }',
    )
    with pytest.raises(AssertionError, match="mcp.blood"):
        registry(repo)
    write(
        repo,
        "apps/bsf/src/mcp.blood",
        'namespace bsf\nfn s() { mcp.Session.Config.new("bsf", "0.1.0") }',
    )
    registry(repo)


@pytest.mark.parametrize("path", ["apps/bsf/VERSION", "apps/unlisted/main.blood"])
def test_registry_drift(repo, path):
    write(repo, path, "0.2.0")
    with pytest.raises(AssertionError):
        registry(repo)


def test_registry_rejects_duplicates(repo):
    apps = list(registry(repo).values())
    write(repo, "ops/release/apps.json", json.dumps({"apps": apps + apps}))
    with pytest.raises(AssertionError, match="duplicate"):
        registry(repo)


def test_affected_apps(repo):
    apps = registry(repo)
    assert release_plan(repo, "", ["pkg/common/io.blood"]) == [apps["bsf"]]
    assert release_plan(repo, "", ["apps/other/main.blood"]) == [apps["other"]]
    assert release_plan(repo, "", ["README.md"]) == []
    assert release_plan(repo, "", ["workspace.blood"]) == list(apps.values())
    assert release_plan(repo, "", ["THIRD_PARTY_NOTICES.md"]) == list(apps.values())
    assert release_plan(repo, "other", []) == [apps["other"]]
    with pytest.raises(ValueError):
        release_plan(repo, "absent", [])


def test_tag_selects_exactly_one_registered_version(repo):
    app = registry(repo)["bsf"]
    assert release_plan(repo, "", ["workspace.blood"], tag="bsf-v0.1.0") == [app]
    for tag in ("", "bsf", "absent-v0.1.0", "bsf-v0.2.0", "bsf-v0.1.0-rc", "x/bsf-v0.1.0"):
        with pytest.raises(ValueError, match="registered"):
            release_plan(repo, "", [], tag=tag)
    with pytest.raises(ValueError, match="registered"):
        release_plan(repo, "other", [], tag="bsf-v0.1.0")
