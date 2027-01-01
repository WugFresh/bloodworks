"""Guard README, brand SVG assets, portable example lens, and release provenance."""

import re
import tomllib
import xml.etree.ElementTree as ET
from pathlib import Path

from . import REPO_ROOT

BRAND_SVGS = (
    "assets/bloodforce-hero-dark.svg",
    "assets/bloodforce-hero-light.svg",
    "assets/bloodworks-mark.svg",
)

FORBIDDEN_DOC_PHRASES = (
    "do not use production credentials",
    "use a disposable sandbox and synthetic data",
    "bindings are pre-audit",
    "themselves unaudited",
)

SECRET_MARKERS = (
    "password",
    "passwd",
    "secret",
    "privatekey",
    "token",
    "apikey",
    "authurl",
    "sessionid",
)


def test_brand_svg_assets_self_contained_and_compact():
    for rel in BRAND_SVGS:
        path = REPO_ROOT / rel
        assert path.is_file(), f"Missing SVG asset: {rel}"
        raw = path.read_bytes()
        assert 0 < len(raw) < 7000, f"{rel}: {len(raw)} bytes exceeds 7 KB budget"
        text = raw.decode("utf-8")
        root = ET.fromstring(text)
        assert root.tag == "{http://www.w3.org/2000/svg}svg", rel
        lower = text.lower()
        assert "@import" not in lower, f"{rel}: external CSS @import forbidden"
        assert "https://" not in lower and "http://" not in lower.replace(
            "http://www.w3.org/2000/svg", ""
        ), f"{rel}: external URLs forbidden under GitHub SVG CSP"
        for elem in root.iter():
            local = elem.tag.rsplit("}", 1)[-1]
            assert local not in {"script", "foreignObject", "image"}, (
                f"{rel}: forbidden SVG element <{local}>"
            )
        if "hero" in rel:
            assert "by WugFresh" in text and "a bloodworks initiative" in text, rel
        if rel.endswith("mark.svg"):
            assert "salesforce" not in lower, f"{rel}: mark must be pure own-brand"


def test_readme_and_security_posture_and_benchmarks():
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    security = (REPO_ROOT / "SECURITY.md").read_text(encoding="utf-8")

    for doc_name, content in (("README.md", readme), ("SECURITY.md", security)):
        lower = content.lower()
        for phrase in FORBIDDEN_DOC_PHRASES:
            assert phrase not in lower, f"{doc_name}: forbidden phrase {phrase!r}"

    # Dark/light hero picture block
    assert 'srcset="assets/bloodforce-hero-dark.svg"' in readme
    assert 'srcset="assets/bloodforce-hero-light.svg"' in readme

    # Exact Stage 2 4-arm benchmark receipts
    for figure in (
        "47,577.40 ms",
        "47,499.69 ms",
        "256.82 ms",
        "87.60 ms",
        "857,503",
        "65,338",
        "74,543",
        "75,171",
        "0.67 / 3.25 ms",
        "303.98 / 354.37 ms",
        "11.27 MiB",
        "11.53 MiB",
        "189.06 MiB",
    ):
        assert figure in readme, f"README.md missing exact Stage 2 figure: {figure}"

    # Explicit read + write surface, dogfooded install guards, and Org Safety Tiers
    for required in (
        "$ErrorActionPreference = 'Stop'",
        "--retry 5 --retry-all-errors",
        "Unblock-File",
        "bsf data create",
        "bsf code push",
        "bsf apex run",
        "BSF_PROD_WRITES=allow:",
        "E_PROD_WRITE_BLOCKED",
        "HANDOFF_TO_SF",
        "OUTCOME_UNKNOWN",
        "--target-org` / `-o` (CLI) > `BSF_TARGET_ORG` > `SF_TARGET_ORG` > project `.sf/config.json`",
        "ops/build.sh",
        r".\ops\build.ps1",
        "by WugFresh · a `bloodworks` initiative",
        "## Built with Blood & Acknowledgments",
        "https://github.com/anomalyco/blood",
        "not affiliated with, endorsed by, or sponsored by Salesforce",
    ):
        assert required in readme, f"README.md missing required content: {required}"


def test_example_lens_portable_standard_fields_and_secret_clean():
    raw = (REPO_ROOT / "bloodforce.example.toml").read_text(encoding="utf-8")
    lower = raw.lower()
    assert "force://" not in lower and "bearer " not in lower
    compact = lower.replace("_", "").replace("-", "").replace(" ", "")
    for marker in SECRET_MARKERS:
        assert marker not in compact, (
            f"bloodforce.example.toml triggers looks_secret on {marker!r}"
        )

    parsed = tomllib.loads(raw)
    assert parsed["schema_version"] == 1
    opp = parsed["objects"]["Opportunity"]
    assert opp["default_fields"] == [
        "Id",
        "Name",
        "StageName",
        "Amount",
        "CloseDate",
    ]
    for field in opp["default_fields"]:
        assert not field.endswith("__c"), f"Uncommented custom field in example: {field}"
    for preset_name, predicate in opp["presets"].items():
        assert "__c" not in predicate, (
            f"Uncommented custom field in preset {preset_name}: {predicate}"
        )


def test_build_scripts_and_provenance_workflow():
    for rel in ("ops/build.sh", "ops/build.ps1"):
        assert (REPO_ROOT / rel).is_file(), f"Missing {rel}"

    unix_release = (REPO_ROOT / "ops/release/build-unix.sh").read_text(encoding="utf-8")
    assert "x86-64-v3" not in unix_release, (
        "default linux-x64 release target must use portable x86-64 baseline"
    )
    assert "export BLOOD_CPU=x86-64" in unix_release

    workflow = (REPO_ROOT / ".github/workflows/release-app.yml").read_text(
        encoding="utf-8"
    )
    # Top-level permissions remain read-only
    assert re.search(r"(?m)^permissions:\n  contents: read\n", workflow)
    # All uses: lines are SHA-pinned (except local ./.github/workflows/...)
    for target in re.findall(r"(?m)^\s*-?\s*uses:\s*(\S+)", workflow):
        if target.startswith("./"):
            continue
        assert re.fullmatch(r"[^@]+@[0-9a-f]{40}", target), f"Unpinned action: {target}"

    assert "actions/attest-build-provenance@" in workflow
    # Attestation write permissions appear only once (inside github-release job)
    assert workflow.count("attestations: write") == 1
    assert workflow.count("id-token: write") == 1
