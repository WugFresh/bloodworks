"""Offline functional seed tests only. NOT FOR BENCHMARKING. Never invoke sf."""

import json
import subprocess
import tomllib
from xml.etree import ElementTree as ET

import pytest

import seed_personal_de as seed


USERNAME = "admin@example.invalid"
ORG_ID = "00D000000000001EAA"
ORG = {"Id": ORG_ID, "OrganizationType": "Developer Edition", "IsSandbox": False}
APPLY = ["--apply", "--target-org", USERNAME, "--confirm-personal-de", ORG_ID]


@pytest.fixture(autouse=True)
def offline(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(seed.shutil, "which", lambda *_: pytest.fail("unexpected CLI lookup"))
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: pytest.fail("unexpected subprocess"))


def test_default_synthetic_project(tmp_path, capsys):
    assert seed.main([]) == 0
    captured = capsys.readouterr()
    assert captured.err == ""
    assert json.loads(captured.out) == {"applied": False, "fields": 320, "rows": 200}
    root = tmp_path / "personal-de-seed"
    project = json.loads((root / "sfdx-project.json").read_bytes())
    base = root / project["packageDirectories"][0]["path"] / "main/default"
    obj = base / "objects/Bench__c"
    ns = {"": "http://soap.sforce.com/2006/04/metadata"}
    meta = ET.parse(obj / "Bench__c.object-meta.xml")
    assert meta.findtext("deploymentStatus", namespaces=ns) == "Deployed"
    assert meta.findtext("nameField/type", namespaces=ns) == "Text"
    names = set()
    for path in (obj / "fields").glob("*.field-meta.xml"):
        field = ET.parse(path)
        name = field.findtext("fullName", namespaces=ns)
        assert path.name == f"{name}.field-meta.xml"
        assert field.findtext("type", namespaces=ns) == "Text"
        names.add(name)
    assert len(names) == 320
    assert sum(name.startswith("Deprecated_") for name in names) == 100
    perm = ET.parse(base / f"permissionsets/{seed.PERMISSIONS}.permissionset-meta.xml")
    assert {f.text for f in perm.findall("fieldPermissions/field", ns)} == {
        f"Bench__c.{name}" for name in names
    }
    assert [f.text for f in perm.findall("objectPermissions/object", ns)] == ["Bench__c"]

    rows = json.loads((root / "rows.json").read_bytes())["records"]
    assert len(rows) == len({r["attributes"]["referenceId"] for r in rows}) == 200
    for row in rows:
        assert row["attributes"]["type"] == "Bench__c"
        assert set(row) - {"Name", "attributes"} <= names
        assert "Id" not in row and row["Name"]
    lens = tomllib.loads((root / "bloodforce.toml").read_text(encoding="utf-8"))
    assert lens["schema_version"] == 1 and lens["limits"]["max_rows"] == 200
    config = lens["objects"]["Bench__c"]
    assert set(config["default_fields"]) <= names | {"Id", "Name"}
    assert config["hidden_fields"] == ["Deprecated_*"]
    assert config["presets"]["alpha"] == "Field_001__c = 'alpha'"
    assert sum(row["Field_001__c"] == "alpha" for row in rows) == 100

    assert seed.main(["--out", "copy"]) == 0
    for path in root.rglob("*"):
        if path.is_file():
            assert (tmp_path / "copy" / path.relative_to(root)).read_bytes() == path.read_bytes()
    (root / "rows.json").write_text("keep")
    assert seed.main([]) == 1
    assert (root / "rows.json").read_text() == "keep"


@pytest.mark.parametrize("argv", [
    APPLY[1:], APPLY[:3], ["--apply", *APPLY[3:]], [*APPLY, "--out", "existing"],
    [*APPLY, "--unexpected=private-input"], ["--app", *APPLY[1:]],
])
def test_incomplete_or_unexpected_flags_never_touch_cli(argv, capsys):
    with pytest.raises(SystemExit) as exc:
        seed.main(argv)
    assert exc.value.code == 2 and "private-input" not in capsys.readouterr().err


@pytest.mark.parametrize("target,org", [
    ("--json", ORG_ID), ("personal", ORG_ID), ("a&b@example.invalid", ORG_ID),
    ("a@example.invalid --verbose", ORG_ID), (USERNAME, ORG_ID[:15]),
    (USERNAME, ORG_ID[:-1] + "B"), (USERNAME, "001000000000001AAA"),
])
def test_target_validation_before_cli(target, org, monkeypatch):
    monkeypatch.setattr(seed, "generate", lambda root: None)
    assert seed.main(["--apply", f"--target-org={target}", "--confirm-personal-de", org]) == 1


def records(*rows):
    return {"records": list(rows), "done": True, "totalSize": len(rows)}


@pytest.fixture
def stock(monkeypatch):
    """Record fixed argv and feed simulated sf JSON envelopes in order."""
    calls, replies = [], []
    monkeypatch.setattr(seed.shutil, "which", lambda cmd: "stub-sf" if cmd == "sf" else None)
    monkeypatch.setenv("SF_TARGET_ORG", "ignored")
    monkeypatch.setenv("NODE_OPTIONS", "ignored")
    monkeypatch.setenv("UNRELATED_ENV", "ignored")

    def run(argv, *, cwd, env, stdin, capture_output, timeout):
        assert argv[0] == "stub-sf" and argv[-3:] == ["--target-org", USERNAME, "--json"]
        assert stdin == subprocess.DEVNULL and capture_output and timeout > 0
        assert {"SF_TARGET_ORG", "NODE_OPTIONS", "UNRELATED_ENV"}.isdisjoint(env)
        calls.append(argv[1:-3])
        if argv[1:4] == ["project", "deploy", "start"]:
            assert (cwd / "force-app/main/default/objects/Bench__c").is_dir()
        if argv[1:4] == ["data", "import", "tree"]:
            assert len(json.loads((cwd / "rows.json").read_bytes())["records"]) == 200
        reply = replies.pop(0)
        if isinstance(reply, subprocess.CompletedProcess):
            return reply
        return subprocess.CompletedProcess(argv, 0, json.dumps({"status": 0, "result": reply}))

    monkeypatch.setattr(subprocess, "run", run)
    return calls, replies


@pytest.mark.parametrize("reply", [
    records(), records(ORG, ORG), records(dict(ORG, OrganizationType="Enterprise Edition")),
    records(dict(ORG, Id="00D000000000002EAA")), records(dict(ORG, IsSandbox=True)),
    records(dict(ORG, IsSandbox=0)), records({"Id": ORG_ID}),
    dict(records(ORG), done=False), dict(records(ORG), totalSize=0),
    subprocess.CompletedProcess([], 0, "sensitive-output", "sensitive-output"),
    subprocess.CompletedProcess([], 1, '{"status":0,"result":{}}', "sensitive-output"),
    subprocess.CompletedProcess([], 0, '{"status":1,"result":"sensitive-output"}'),
])
def test_unverified_identity_or_cli_failure_stops_before_writes(stock, reply, capsys, monkeypatch):
    monkeypatch.setattr(seed, "generate", lambda root: None)
    calls, replies = stock
    replies.append(reply)
    assert seed.main(APPLY) == 1
    assert len(calls) == 1 and calls[0][:2] == ["data", "query"]
    captured = capsys.readouterr()
    assert captured.out == "" and captured.err and "sensitive-output" not in captured.err


@pytest.mark.parametrize("preflight", [
    [records({"QualifiedApiName": "Bench__c"})],
    [records(), records({"Id": "already-present"})],
    [dict(records(), done=False)],
    [records(), records(), records(dict(ORG, Id="00D000000000002EAA"))],
])
def test_existing_or_uncertain_metadata_never_deploys(stock, preflight, monkeypatch):
    monkeypatch.setattr(seed, "generate", lambda root: None)
    calls, replies = stock
    replies.extend([records(ORG), *preflight])
    assert seed.main(APPLY) == 1
    assert not replies and all(c[:2] == ["data", "query"] for c in calls)


@pytest.mark.parametrize("after_checks,expected", [
    ([{"status": "InProgress"}], 1),
    ([{"status": "Succeeded"}, records(dict(ORG, Id="00D000000000002EAA"))], 1),
    ([{"status": "Succeeded"}, records(ORG), {}, records(dict(ORG, IsSandbox=True))], 2),
])
def test_partial_deploy_or_retargeting_stops_next_write(stock, after_checks, expected):
    calls, replies = stock
    replies.extend([records(ORG), records(), records(), records(ORG), *after_checks])
    assert seed.main(APPLY) == 1
    assert not replies and sum(c[:2] != ["data", "query"] for c in calls) == expected


@pytest.mark.parametrize("count", [199, 200])
def test_simulated_creation_and_count_verification(stock, count, capsys):
    calls, replies = stock
    replies.extend([
        records(ORG), records(), records(), records(ORG), {"status": "Succeeded"},
        records(ORG), {}, records(ORG), [], records(*[{"Id": str(i)} for i in range(count)]),
    ])
    assert seed.main(APPLY) == (0 if count == 200 else 1)
    assert not replies
    assert "FROM EntityDefinition WHERE QualifiedApiName = 'Bench__c'" in calls[1][-1]
    assert "FROM PermissionSet" in calls[2][-1]
    assert calls[0] == calls[3] == calls[5] == calls[7]
    assert "FROM Organization" in calls[0][-1]
    assert calls[4] == ["project", "deploy", "start", "--source-dir", "force-app", "--wait", "15"]
    assert calls[6] == ["org", "assign", "permset", "--name", seed.PERMISSIONS]
    assert calls[8] == ["data", "import", "tree", "--files", "rows.json"]
    assert "FROM Bench__c" in calls[9][-1]
    if count == 200:
        assert json.loads(capsys.readouterr().out)["applied"] is True
