"""Exercise the installed executable, not a test-only bypass of the firewall."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import time

import pytest

from bsf_fixture import LOG, ORG, ORIGIN, RECORD
from bsf_process import BSF, invoke

LENS = """schema_version = 1
[context]
domain_notes = "Example project"
[objects.Account]
default_fields = ["Id", "Name"]
hidden_fields = ["Legacy_*"]
domain_notes = "Use Name"
[objects.Account.presets]
named = "Name != null"
"""

WIN_CURL_CS = r"""
using System;
using System.Diagnostics;

class Program {
    static int Main(string[] args) {
        var psi = new ProcessStartInfo();
        psi.FileName = Environment.GetEnvironmentVariable("BSF_TEST_PYTHON");
        psi.UseShellExecute = false;
        psi.RedirectStandardInput = true;
        psi.RedirectStandardOutput = true;
        var quoted = "\"" + Environment.GetEnvironmentVariable("BSF_TEST_FIXTURE") + "\"";
        foreach (var a in args) {
            quoted += " \"" + a.Replace("\"", "\\\"") + "\"";
        }
        psi.Arguments = quoted;
        psi.EnvironmentVariables["BSF_ROLE"] = "curl";
        using (var p = Process.Start(psi)) {
            Console.OpenStandardInput().CopyTo(p.StandardInput.BaseStream);
            p.StandardInput.Close();
            p.StandardOutput.BaseStream.CopyTo(Console.OpenStandardOutput());
            p.WaitForExit();
            return p.ExitCode;
        }
    }
}
"""


def state_root(root: Path) -> Path:
    if os.name == "nt":
        return root / "localappdata/Bloodforce"
    if sys.platform == "darwin":
        return root / "Library/Caches/Bloodforce"
    return root / "cache/bloodforce"


def lock_private_file(path: Path) -> None:
    if os.name == "nt":
        sid = subprocess.check_output(
            ["whoami.exe", "/user", "/fo", "csv", "/nh"], text=True
        ).strip().split('","')[1].rstrip('"')
        subprocess.run(
            [
                "icacls.exe", str(path), "/inheritance:r", "/grant:r",
                "*S-1-5-18:F", "*S-1-5-32-544:F", f"*{sid}:F",
            ],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        path.chmod(0o600)


def loosen_private_file(path: Path) -> None:
    if os.name == "nt":
        subprocess.run(
            ["icacls.exe", str(path), "/grant", "*S-1-1-0:(R)"],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
    else:
        path.chmod(0o644)


@pytest.fixture(scope="session")
def win_curl_template(tmp_path_factory):
    if os.name != "nt":
        return None
    work = tmp_path_factory.mktemp("win_curl")
    src = work / "curl.cs"
    exe = work / "curl.exe"
    src.write_text(WIN_CURL_CS, encoding="utf-8")
    csc = Path(os.environ.get("SystemRoot", r"C:\Windows")) / r"Microsoft.NET\Framework64\v4.0.30319\csc.exe"
    subprocess.run([str(csc), "/nologo", f"/out:{exe}", str(src)], check=True, stdout=subprocess.DEVNULL)
    return exe


@pytest.fixture
def host(tmp_path, win_curl_template):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir(mode=0o700)
    fixture_py = Path(__file__).with_name("bsf_fixture.py").resolve()
    if os.name == "nt":
        (bin_dir / "sf.cmd").write_text(
            f'@echo off\r\nset BSF_ROLE=sf\r\n"{sys.executable}" "{fixture_py}" %*\r\n',
            encoding="utf-8",
        )
        shutil.copyfile(win_curl_template, bin_dir / "curl.exe")
        (tmp_path / "localappdata").mkdir()
        (tmp_path / "appdata").mkdir()
    else:
        for exe in ("sf", "curl"):
            path = bin_dir / exe
            shutil.copyfile(fixture_py, path)
            path.chmod(0o700)
    (tmp_path / "bloodforce.toml").write_text(LENS, encoding="utf-8")
    (tmp_path / "sfdx-project.json").write_text('{"packageDirectories":[{"path":"force-app"}]}', encoding="utf-8")
    (tmp_path / "Demo.cls").write_text("public class Demo {}", encoding="utf-8")
    session = tmp_path / "session"
    session.write_text("synthetic-only\n", encoding="utf-8")
    lock_private_file(session)
    env = dict(
        PATH=str(bin_dir) + os.pathsep + os.environ["PATH"],
        HOME=str(tmp_path),
        USERPROFILE=str(tmp_path),
        XDG_CACHE_HOME=str(tmp_path / "cache"),
        BSF_TRANSPORT="curl",
        BSF_TARGET_ORG="dev",
        BSF_ACCESS_TOKEN_FILE=str(session),
        BSF_INSTANCE_URL=ORIGIN,
        BSF_TEST_PYTHON=sys.executable,
        BSF_TEST_FIXTURE=str(fixture_py),
    )
    if os.name == "nt":
        for key in ("SystemRoot", "WINDIR", "COMSPEC", "PATHEXT", "TEMP", "TMP"):
            if key in os.environ:
                env[key] = os.environ[key]
        env["LOCALAPPDATA"] = str(tmp_path / "localappdata")
        env["APPDATA"] = str(tmp_path / "appdata")
    return tmp_path, env


def mcp(host, calls, extra_args=()):
    cwd, env = host
    frames = [
        ("initialize", dict(protocolVersion="2025-11-25", capabilities={},
                            clientInfo=dict(name="test", version="1"))),
        ("notifications/initialized", {}), ("ping", {}), ("tools/list", {}),
    ] + [("tools/call", dict(name=name, arguments=arguments)) for name, arguments in calls]
    messages = []
    for method, params in frames:
        msg = dict(jsonrpc="2.0", method=method, params=params)
        if not method.startswith("notifications/"):
            msg["id"] = len(messages)
        messages.append(json.dumps(msg))
    run = subprocess.run([BSF, "mcp", *extra_args], cwd=cwd, env=env, text=True, capture_output=True,
                         input="\n".join(messages) + "\n", timeout=60, check=True)
    assert not run.stderr and "synthetic-only" not in run.stdout
    results = [json.loads(line) for line in run.stdout.splitlines()]
    assert [r["id"] for r in results] == [0, *range(2, len(messages))]
    assert results[1]["result"] == {}
    responses = []
    for frame in results[3:]:
        result = frame["result"]
        text = result["content"][0]["text"]
        assert json.loads(text)["ok"] != result.get("isError", False)
        responses.append(text)
    return results[2]["result"]["tools"], responses


def test_context_and_session_sources(host):
    root, env = host
    doc = invoke(host, "doctor")
    assert doc["data"]["cache"] == "cold"
    assert doc["data"]["security"] == "zero-telemetry; production writes guarded by E_PROD_WRITE_BLOCKED"
    assert not state_root(root).exists()
    assert len(invoke(host, "help", "--json")["data"]) >= 24
    ctx = invoke(host, "ctx")
    assert ctx["org"]["id"] == ORG
    assert ctx["data"]["dailyApiRemaining"] == 14991
    assert ctx["data"]["presets"] == 1 and ctx["data"]["packageDirs"] == ["force-app"]
    assert invoke(host, "org", "limits")["data"]["DailyApiRequests"] == [14991, 15000]
    assert invoke(host, "org", "display")["data"]["alias"] == "dev"
    assert invoke(host, "org", "list")["data"][0]["orgId"] == ORG
    loosen_private_file(root / "session")
    assert invoke(host, "ctx", status=3)["error"]["code"] == "E_TOKEN_FILE_PERMISSIONS"
    del env["BSF_ACCESS_TOKEN_FILE"]
    assert invoke(host, "ctx", "--token-stdin", stdin="synthetic-only\n") == ctx
    env["FIXTURE"] = "expired"
    assert invoke(host, "ctx") == ctx
    assert (root / "requests").read_text(encoding="utf-8").splitlines().count("sf") == 2
    del env["BSF_TARGET_ORG"]
    assert invoke(host, "ctx") == ctx
    assert invoke(host, "org", "list")["data"][0]["alias"] == "dev"


@pytest.mark.parametrize("mode", ["masked", "missing"])
def test_redacted_display_resolves_once_without_touching_explicit_inputs(host, mode):
    root, env = host
    env["FIXTURE"] = mode
    ctx = invoke(host, "ctx")
    del env["BSF_ACCESS_TOKEN_FILE"]
    assert invoke(host, "ctx", "--token-stdin", stdin="synthetic-only\n") == ctx
    trace = root / "requests"
    assert trace.read_text(encoding="utf-8").splitlines() == ["identity", "GET limits", "GET limits"]
    call = ("bsf_ctx", dict(command="ctx"))
    _, results = mcp(host, [call, call])
    assert [json.loads(r) for r in results] == [ctx, ctx]
    assert trace.read_text(encoding="utf-8").splitlines()[3:] == ["sf", "auth", "identity", "GET limits", "GET limits"]


@pytest.mark.parametrize("mode", ["invalid", "failed"])
def test_redacted_display_fails_closed(host, mode):
    root, env = host
    del env["BSF_ACCESS_TOKEN_FILE"]
    env["FIXTURE"] = mode
    error = invoke(host, "ctx", status=3)
    assert "synthetic-warning" not in str(error)
    assert (root / "requests").read_text(encoding="utf-8").splitlines() == ["sf", "auth"]


def test_no_transmission_or_secret_echo(host):
    root, env = host
    assert invoke(host, "ctx", "--token", "synthetic-only", status=2)["error"]["code"] == "E_SECRET_IN_ARGV"
    env["BSF_INSTANCE_URL"] = "https://evil.test"
    assert invoke(host, "ctx", status=3)["error"]["code"] == "E_ORIGIN_OR_ORG"
    (root / "bloodforce.toml").write_text('schema_version = 1\npassword = "synthetic-only"', encoding="utf-8")
    assert invoke(host, "doctor", status=2)["error"]["code"] == "E_SECRET_IN_CONFIG"
    assert not (root / "requests").exists()


def test_schema_query_cache_and_paging(host):
    root, env = host
    assert invoke(host, "schema", "objects", "--match", "acc")["data"]["rows"] == [["Account", True]]
    fields = invoke(host, "schema", "fields", "Account")
    assert fields["data"]["domainNotes"] == "Use Name"
    assert "Legacy" not in str(fields)
    assert invoke(host, "schema", "field", "Account.Name")["data"]["type"] == "string"
    assert "Legacy" in str(invoke(host, "schema", "fields", "Account", "--include-hidden"))
    assert "Owner" in str(invoke(host, "schema", "rels", "Account"))
    assert "Owner" in str(invoke(host, "schema", "path", "Account", "User"))
    typo = invoke(host, "q", "SELECT Nme FROM Account", status=5)["error"]
    assert typo["didYouMean"][0] == "Name" and typo["next"] == ["bsf schema fields Account --match Name"]
    assert (root / "requests").read_text(encoding="utf-8").count("/describe") == 1
    invoke(host, "schema", "fields", "Account", "--refresh")
    # A different principal necessarily has a different access session.
    (root / "session").write_text("synthetic-rotated\n", encoding="utf-8")
    lock_private_file(root / "session")
    env["FIXTURE"] = "rotated"
    env["PRINCIPAL"] = "005000000000002AAA"
    invoke(host, "schema", "fields", "Account")
    assert (root / "requests").read_text(encoding="utf-8").count("/describe") == 3
    assert invoke(host, "q", "Account")["meta"]["rows"] == 2
    page = invoke(host, "q", "Account", "--preset", "named", "--select-defaults", "--limit", "1")
    assert page["data"] == {"cols": ["Id", "Name"], "rows": [[RECORD, "one"]]}
    assert page["meta"]["truncated"]
    second = invoke(host, "q", "Account", "--preset", "named", "--cursor", page["meta"]["next_cursor"])
    assert second["data"]["rows"] == [[RECORD, "two"]]
    (root / "query").write_text("SELECT Id,(SELECT Id FROM Contacts) FROM Account", encoding="utf-8")
    flagged = invoke(host, "q", "--file", "query", "--include-deleted")
    assert flagged["meta"]["truncatedSubqueries"]
    children = flagged["data"]["cols"].index("Contacts")
    assert flagged["data"]["rows"][0][children] == {
        "totalSize": 2, "done": False, "truncated": True, "nextRecordsUrl": "/services/data/v63.0/query/kids",
        "records": [{"Id": "c1"}],
    }
    assert flagged["data"]["rows"][1][children] == [{"Id": "c2", "Owner": {"Name": None}}]
    assert "attributes" not in str(flagged) and not flagged["meta"]["truncated"]
    assert "GET queryAll" in (root / "requests").read_text(encoding="utf-8")
    assert invoke(host, "doctor")["data"]["cache"] == "wal"


def test_verified_cli_binding_and_private_state(host):
    root, env = host
    trace = root / "requests"
    verified_dir = state_root(root) / "verified"
    fields = ("schema", "fields", "Account")
    answer = invoke(host, *fields)
    cold = trace.read_text(encoding="utf-8")
    assert cold.splitlines() == ["identity", "GET /services/oauth2/userinfo", "GET sobjects/Account/describe"]
    t0 = time.perf_counter()
    assert invoke(host, *fields) == answer and trace.read_text(encoding="utf-8") == cold
    warm_ms = (time.perf_counter() - t0) * 1000
    assert warm_ms < 250  # Zero HTTP round-trips on both POSIX and Windows!
    entries = [p for p in verified_dir.glob("*.json") if p.is_file()]
    assert len(entries) == 1
    sealed_file = entries[0]
    assert len(sealed_file.stem) == 32
    assert not (verified_dir / "state.db").exists()
    if os.name == "nt":
        acl = subprocess.check_output(["icacls.exe", str(verified_dir)], text=True)
        assert "(I)" not in acl
    else:
        assert sealed_file.stat().st_mode & 0o7777 == 0o600
        assert (state_root(root) / "cache.db").stat().st_mode & 0o7777 == 0o600
        assert verified_dir.stat().st_mode & 0o7777 == 0o700
        assert state_root(root).stat().st_mode & 0o7777 == 0o700
    assert all(b"synthetic-only" not in p.read_bytes() for p in verified_dir.iterdir() if p.is_file())
    assert invoke(host, *fields, "--refresh") == answer
    assert trace.read_text(encoding="utf-8") == cold * 2
    # An authenticated record cannot be relabeled to select another user's projection.
    row = json.loads(sealed_file.read_text(encoding="utf-8"))
    assert (row["org_id"], row["user_id"], row["api_version"], len(row["binding"]), len(row["seal"])) == (
        ORG, "005000000000001AAA", "63.0", 64, 64,
    )
    row["user_id"] = "005000000000002AAA"
    sealed_file.write_text(json.dumps(row), encoding="utf-8")
    lock_private_file(sealed_file)
    assert invoke(host, *fields) == answer
    assert trace.read_text(encoding="utf-8").splitlines().count("identity") == 3
    assert trace.read_text(encoding="utf-8").count("userinfo") == 3
    env["BSF_ORG_ID"] = "00D000000000002AAA"
    assert invoke(host, *fields, status=3)["error"]["code"] == "E_ORIGIN_OR_ORG"
    del env["BSF_ORG_ID"]
    env["BSF_API_VERSION"] = "64.0"
    invoke(host, *fields)
    env["BSF_INSTANCE_URL"] = "https://other.sandbox.my.salesforce.com"
    invoke(host, *fields)
    assert trace.read_text(encoding="utf-8").splitlines().count("identity") == 5
    if os.name != "nt":
        env["BSF_API_VERSION"] = "63.0"
        env["BSF_INSTANCE_URL"] = ORIGIN
        sealed_file.chmod(0o644)
        invoke(host, *fields)
        invoke(host, *fields)
        assert trace.read_text(encoding="utf-8").splitlines().count("identity") == 7
        assert sealed_file.stat().st_mode & 0o7777 == 0o644


@pytest.mark.parametrize("mode,status", [("401", 3), ("403", 4), ("quota", 7)])
def test_identity_denial_invalidates_without_replaying_explicit_input(host, mode, status):
    root, env = host
    env["FIXTURE"] = mode
    invoke(host, "org", "display")
    invoke(host, "ctx", status=status)
    invoke(host, "org", "display")
    assert (root / "requests").read_text(encoding="utf-8").splitlines() == ["identity", "GET limits", "identity"]


def test_mcp_identity_is_memory_only_and_rechecks_on_refresh_and_denial(host):
    root, env = host
    env["FIXTURE"] = "403"
    fields = ("bsf_schema", dict(command="schema fields", args=["Account"]))
    refresh = ("bsf_schema", dict(command="schema fields", args=["Account", "--refresh"]))
    _, results = mcp(host, [fields, fields, refresh, ("bsf_ctx", dict(command="ctx")), fields])
    assert results[0] == results[1] == results[2] == results[4]
    assert json.loads(results[3])["error"]["code"] == "E_ACCESS"
    assert not (state_root(root) / "verified").exists()
    cold = ["identity", "GET /services/oauth2/userinfo", "GET sobjects/Account/describe"]
    assert (root / "requests").read_text(encoding="utf-8").splitlines() == cold * 2 + ["GET limits"] + cold[:2]


def test_optional_userinfo_denial_evicts_even_when_describe_succeeds(host):
    root, env = host
    invoke(host, "ctx")
    env["FIXTURE"] = "no-scope"
    invoke(host, "schema", "fields", "Account")
    invoke(host, "ctx")
    assert (root / "requests").read_text(encoding="utf-8").splitlines().count("identity") == 2


def test_cached_sandbox_never_authorizes_a_write(host):
    root, env = host
    assert invoke(host, "ctx")["org"]["tier"] == "sandbox"
    env["FIXTURE"] = "production"
    command = ("data", "delete", "Account", RECORD)
    blocked = invoke(host, *command, status=4)["error"]
    assert blocked["code"] == "E_PROD_WRITE_BLOCKED"
    assert f"BSF_PROD_WRITES=allow:{ORG}" in " ".join(blocked["next"])
    assert invoke(host, "ctx")["org"]["tier"] == "production"
    env["BSF_PROD_WRITES"] = "allow:" + ORG
    (root / "bloodforce.toml").write_text(LENS + f'[orgs."{ORG}"]\nread_only=true\n', encoding="utf-8")
    assert invoke(host, *command, status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    assert "DELETE" not in (root / "requests").read_text(encoding="utf-8")


def test_crud_and_ambiguous_send(host):
    root, env = host
    assert invoke(host, "data", "get", "Account", RECORD)["data"] == {"Id": RECORD, "Name": "one"}
    for op, args in [("create", []), ("update", [RECORD]), ("upsert", ["Key__c", "abc"])]:
        assert invoke(host, "data", op, "Account", *args, "--stdin", stdin='{"Name":"one"}')["data"]["success"]
    # Single WriteTicket per mutating CLI call: 4 mutating calls above (create, update, upsert) -> 1 identity GET each!
    invoke(host, "data", "delete", "Account", RECORD)
    lines = (root / "requests").read_text(encoding="utf-8").splitlines()
    assert lines.count("identity") == 5  # 1 cold read + 4 mutating commands (never 2x per write!)
    (root / "batch").write_text('{"Name":"one"}\n{"Name":"two"}\n', encoding="utf-8")
    error = invoke(host, "data", "create", "Account", "--file", "batch", status=8)["error"]
    assert error["code"] == "PARTIAL_FAILURE" and not error["details"][1]["success"]
    assert "do not reflect" not in str(error)
    env["FIXTURE"] = "drop"
    error = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"private"}', status=77)["error"]
    assert error["code"] == "OUTCOME_UNKNOWN" and not error["retryable"]
    intent = state_root(root) / "intents" / (error["details"]["intentId"] + ".json")
    assert "private" not in intent.read_text(encoding="utf-8") and json.loads(intent.read_text(encoding="utf-8"))["org_id"] == ORG
    assert (root / "requests").read_text(encoding="utf-8").count("POST sobjects/Account") == 2


def test_tooling_and_apex(host):
    root, env = host
    xml = "objects/Account/fields/Example__c.field-meta.xml"
    error = invoke(host, "code", "push", xml, status=10)["error"]
    assert error["code"] == "HANDOFF_TO_SF"
    assert error["next"] == [f"sf project deploy start --source-dir {xml} --target-org dev"]
    del env["BSF_TARGET_ORG"]
    unbound = invoke(host, "code", "push", xml, status=10)["error"]
    assert unbound["code"] == "HANDOFF_TO_SF" and unbound["next"] == []
    env["BSF_TARGET_ORG"] = "dev"
    assert not (root / "requests").exists()
    invoke(host, "code", "check", "Demo.cls")
    intents_dir = state_root(root) / "intents"
    assert not intents_dir.exists() or list(intents_dir.glob("*.json")) == []
    env["FIXTURE"] = "compile"
    span = invoke(host, "code", "push", "Demo.cls", status=8)["error"]["span"]
    assert span == dict(file="Demo.cls", line=2, col=3)
    trace = (root / "requests").read_text(encoding="utf-8")
    assert "check=True" in trace and "check=False" in trace
    data = invoke(host, "apex", "run", "--rollback", "--stdin", stdin="System.debug('done');")["data"]
    assert "[L2] INFO done" in data["log"] and "NOISE" not in data["log"]
    assert invoke(host, "apex", "test", "--tests", "Demo", status=8)["error"]["span"]["line"] == 8
    assert invoke(host, "apex", "logs")["data"][0]["id"] == LOG
    assert "[L2] INFO done" in invoke(host, "apex", "log", LOG)["data"]["slice"]


def test_production_and_lens_veto(host):
    root, env = host
    for tier in ("unknown", "production"):
        env["FIXTURE"] = tier
        for command in [("code", "push", "Demo.cls"), ("apex", "run", "--rollback", "--stdin"),
                        ("data", "delete", "Account", RECORD)]:
            assert invoke(host, *command, status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    assert set((root / "requests").read_text(encoding="utf-8").splitlines()) == {"identity"}
    env["BSF_PROD_WRITES"] = "allow:" + ORG
    invoke(host, "data", "delete", "Account", RECORD)
    policy = f'[orgs."{ORG}"]\nallow_anonymous_apex=false\n'
    (root / "bloodforce.toml").write_text(LENS + policy, encoding="utf-8")
    invoke(host, "apex", "run", "--stdin", stdin="System.debug(1);", status=4)
    (root / "bloodforce.toml").write_text(LENS + policy + "read_only=true\n", encoding="utf-8")
    (root / "other.toml").write_text("schema_version=1", encoding="utf-8")
    invoke(host, "data", "delete", "Account", RECORD, "--config", "other.toml", status=4)
    assert (root / "requests").read_text(encoding="utf-8").count("DELETE") == 1


def test_wire_budget_fixtures_match_executable(host):
    from invariants.test_bsf_budget import GOLDEN

    tools, responses = mcp(host, [
        ("bsf_ctx", {"command": "ctx"}),
        ("bsf_query", {"command": "q", "input": "SELECT Id,Name FROM Account"}),
    ])
    actual = [tools, *map(json.loads, responses)]
    assert json.dumps(actual, separators=(",", ":")) + "\n" == GOLDEN.read_text(encoding="utf-8")


def test_mcp_parity_and_warm_session(host):
    root, env = host
    env["FIXTURE"] = "production"
    soql = "SELECT Id,Name FROM Account"
    calls = [
        ("bsf_ctx", dict(command="ctx")),
        ("bsf_query", dict(command="q", input=soql)),
        ("bsf_data", dict(command="data delete", args=["Account", RECORD])),
        ("bsf_apex", dict(command="apex run", args=["--rollback"], input="System.debug(1);")),
        ("bsf_schema", dict(command="schema fields", args=["Account"])),
        ("bsf_code", dict(command="code push", args=["Demo.cls"])),
        ("bsf_limits", dict(command="org limits")),
    ]
    del env["BSF_ACCESS_TOKEN_FILE"]
    tools, result = mcp(host, calls)
    assert len(tools) == 7
    assert (root / "requests").read_text(encoding="utf-8").splitlines().count("sf") == 1
    for i, (_, params) in enumerate(calls):
        args = params["command"].split() + params.get("args", [])
        if "input" in params:
            args.append("--stdin")
        response = invoke(host, *args, stdin=params.get("input", ""), status=4 if i in (2, 3, 5) else 0)
        assert result[i] == json.dumps(response, separators=(",", ":"))


@pytest.mark.skipif(shutil.which("dbus-run-session") is None, reason="Linux D-Bus + gnome-keyring probe")
def test_concurrent_refresh_and_cold_schema(host):
    root, env = host
    del env["BSF_ACCESS_TOKEN_FILE"]
    env.update(BSF_SESSION_CACHE="keyring", XDG_RUNTIME_DIR=str(root / "runtime"),
               XDG_DATA_HOME=str(root / "data"), XDG_CONFIG_HOME=str(root / "config"),
               BSF_BIN=str(BSF))
    (root / "runtime").mkdir(mode=0o700)
    # HOME hides user-site packages on CI. Enforce a stdlib-only probe everywhere.
    probe = Path(__file__).resolve().with_name("bsf_process.py")
    subprocess.run(["dbus-run-session", "--", sys.executable, "-S", str(probe)],
                   cwd=root, env=env, timeout=120, check=True)
    assert not (root / ".sf").exists() and not (root / ".sfdx").exists()
    cache = state_root(root) / "cache.db"
    with sqlite3.connect(f"{cache.as_uri()}?mode=ro", uri=True) as db:
        assert db.execute("pragma journal_mode").fetchone() == ("wal",)
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from schema_v1").fetchone() == (1,)


def test_cwd_trojan_binaries_are_never_executed(host):
    root, env = host
    canary = root / "pwned_canary"
    if os.name == "nt":
        for name in ("sf.cmd", "curl.cmd", "curl.bat"):
            (root / name).write_text(f'@echo off\r\necho pwn > "{canary}"\r\nexit /b 1\r\n', encoding="utf-8")
    else:
        for name in ("sf", "curl"):
            trojan = root / name
            trojan.write_text(f'#!/bin/sh\ntouch "{canary}"\nexit 1\n', encoding="utf-8")
            trojan.chmod(0o755)
    del env["BSF_ACCESS_TOKEN_FILE"]
    env["PATH"] = os.pathsep.join(["", ".", "./bin", str(root), env["PATH"]])
    assert invoke(host, "ctx")["org"]["id"] == ORG
    assert not canary.exists()


def test_dml_validation_exit_8_and_redaction_by_edition(host):
    root, env = host
    env["FIXTURE"] = "dml-validation"
    err = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"bad"}', status=8)["error"]
    assert err["code"] == "VALIDATION_FAILED"
    assert err["sfCode"] == "FIELD_CUSTOM_VALIDATION_EXCEPTION"
    assert err["details"]["fields"] == ["Name"]
    assert "ACME" in err["message"]

    env["FIXTURE"] = "de-validation"
    env["BSF_PROD_WRITES"] = "allow:" + ORG
    de_resp = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"bad"}', status=8)
    assert de_resp["org"]["edition"] == "Developer Edition"
    assert "ACME" in de_resp["error"]["message"]

    env["FIXTURE"] = "dml-prod-validation"
    prod_resp = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"bad"}', status=8)
    assert prod_resp["org"]["edition"] == "Enterprise Edition"
    assert "XYZ" not in str(prod_resp)


def test_outcome_unknown_parity_vs_pre_connection_dns(host):
    root, env = host
    env["FIXTURE"] = "dns-fail"
    dns_err = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"one"}', status=6)["error"]
    assert dns_err["code"] == "E_DNS" and dns_err["retryable"] is True

    env["FIXTURE"] = "server-500"
    read_err = invoke(host, "org", "limits", status=7)["error"]
    assert read_err["retryable"] is True
    crud_unk = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"one"}', status=77)["error"]
    assert crud_unk["code"] == "OUTCOME_UNKNOWN" and crud_unk["retryable"] is False
    code_unk = invoke(host, "code", "push", "Demo.cls", status=77)["error"]
    assert code_unk["code"] == "OUTCOME_UNKNOWN" and code_unk["retryable"] is False


def test_async_wait_job_continuations_and_batched_code_check(host):
    root, env = host
    (root / "Second.cls").write_text("public class Second {}", encoding="utf-8")
    batch = invoke(host, "code", "check", "Demo.cls", "Second.cls")
    assert batch["data"]["state"] == "Completed"

    env["FIXTURE"] = "pending-deploy"
    pending = invoke(host, "code", "push", "Demo.cls", "--wait", "0", status=6)["error"]
    assert pending["code"] == "JOB_PENDING" and pending["retryable"] is True
    job_id = pending["details"]["jobId"]
    assert (state_root(root) / "jobs" / f"{job_id}.json").is_file()
    env["FIXTURE"] = "sandbox"
    resumed = invoke(host, "code", "status", job_id, "--wait", "5")
    assert resumed["data"]["state"] == "Completed"
    assert not (state_root(root) / "jobs" / f"{job_id}.json").exists()

    env["FIXTURE"] = "async-test-queued"
    queued = invoke(host, "apex", "test", "--tests", "Demo,Second", "--wait", "0", status=6)["error"]
    assert queued["code"] == "JOB_PENDING" and queued["details"]["jobId"] == "707000000000001AAA"
    env["FIXTURE"] = "async-test-failed"
    failed_test = invoke(host, "apex", "test", "--job", "707000000000001AAA", status=8)["error"]
    assert failed_test["span"] == dict(file="Demo.cls", line=12, col=5)


def test_query_refresh_bypasses_stale_preflight_and_tuples_shape(host):
    root, env = host
    invoke(host, "schema", "fields", "Account")
    env["FIXTURE"] = "schema-evolved"
    assert invoke(host, "q", "SELECT Id, FreshField__c FROM Account", status=5)["error"]["code"] == "SF_INVALID_FIELD"
    refreshed = invoke(host, "q", "SELECT Id, FreshField__c FROM Account", "--refresh", "--shape", "tuples")
    assert refreshed["data"]["cols"] == ["Id", "FreshField__c"]
    assert refreshed["data"]["rows"][0] == [RECORD, "fresh"]

    sub = invoke(host, "q", "SELECT Id,(SELECT Id FROM Opportunities) FROM Account", "--shape", "tuples")
    assert sub["data"]["cols"] == ["Id", "Name", "Opportunities(Id)"]
    assert sub["data"]["rows"][0] == [RECORD, "one", ["006000000000001AAA"]]


def test_doctor_probe_onboarding_auth_and_intents(host, tmp_path_factory):
    root, env = host
    probed = invoke(host, "doctor", "--probe")
    assert probed["data"]["probe"]["orgId"] == ORG and probed["data"]["probe"]["dailyApiRemaining"] == 14991

    fresh = tmp_path_factory.mktemp("onboard_fresh")
    onboard_host = (fresh, dict(env))
    dry = invoke(onboard_host, "init", "--dry-run", "--mcp", "cursor")["data"]
    assert dry["dryRun"] is True and not (fresh / "bloodforce.toml").exists()
    created = invoke(onboard_host, "init", "--mcp", "cursor", "-o", "dev")["data"]
    assert created["dryRun"] is False and (fresh / "bloodforce.toml").is_file()
    assert (fresh / ".cursor/mcp.json").is_file()

    login = invoke(host, "auth", "login", "--alias", "dev", "--instance-url", "https://test.salesforce.com")
    assert login["data"]["alias"] == "dev"
    logout = invoke(host, "auth", "logout", "-o", "dev")
    assert logout["data"]["targetOrg"] == "dev"
    assert invoke(host, "intents")["data"] == []

    del env["BSF_ACCESS_TOKEN_FILE"]
    env["FIXTURE"] = "unauth"
    unauth = invoke(host, "ctx", status=3)["error"]
    assert unauth["code"] == "E_SF_AUTH_REQUIRED"
    assert unauth["next"] == ["bsf auth login --alias dev", "sf org list"]


def test_mcp_read_only_and_require_lens(host, tmp_path_factory):
    root, env = host
    ro_tools, _ = mcp(host, [("bsf_limits", {"command": "org limits"})], extra_args=("--read-only",))
    assert [t["name"] for t in ro_tools] == ["bsf_ctx", "bsf_limits", "bsf_schema", "bsf_query"]

    bare = tmp_path_factory.mktemp("bare_no_lens")
    bare_env = dict(env, BSF_REQUIRE_LENS="1")
    assert invoke((bare, bare_env), "doctor")["data"]["lens"] == "default"
    assert invoke((bare, bare_env), "ctx", status=4)["error"]["code"] == "E_LENS_REQUIRED"


def test_banner_and_full_catalog_non_tty_stdout_purity(host):
    cwd, env = host
    for args in (["--version"], ["--blood"], ["banner"]):
        run = subprocess.run([BSF, *args], cwd=cwd, env=env, text=True, capture_output=True, timeout=15, check=True)
        assert run.stdout == "bsf 0.2.1\n"
        assert run.stderr == "" and "\x1b" not in run.stdout

    for help_args in (["--help"], ["q", "--help"], ["help", "code", "status", "--json"], ["help", "--json"]):
        run = subprocess.run([BSF, *help_args], cwd=cwd, env=env, text=True, capture_output=True, timeout=15, check=True)
        assert run.returncode == 0 and run.stderr == "" and "\x1b" not in run.stdout

    catalog_Matrix = [
        (["doctor"], 0),
        (["intents"], 0),
        (["ctx"], 0),
        (["org", "limits"], 0),
        (["org", "display"], 0),
        (["org", "list"], 0),
        (["schema", "objects"], 0),
        (["schema", "fields", "Account"], 0),
        (["q", "Account"], 0),
        (["data", "get", "Account", RECORD], 0),
        (["apex", "logs"], 0),
        (["apex", "log", LOG], 0),
        (["code", "check", "Demo.cls"], 0),
        (["unknown-subcommand"], 2),
        (["ctx", "--token", "secret-val"], 2),
    ]
    for argv, code in catalog_Matrix:
        run = subprocess.run([BSF, *argv], cwd=cwd, env=env, text=True, capture_output=True, timeout=30)
        assert run.returncode == code, (argv, run.returncode, run.stdout, run.stderr)
        assert run.stderr == "" and "\x1b" not in run.stdout
        doc = json.loads(run.stdout)
        assert doc["v"] == "bsf/1"

    if os.name != "nt":
        import pty

        for extra_env, has_ansi in [({}, True), ({"NO_COLOR": "1"}, False)]:
            master, slave = pty.openpty()
            try:
                proc = subprocess.Popen(
                    [BSF, "--blood"], cwd=cwd, env={**env, **extra_env},
                    stdin=slave, stdout=slave, stderr=subprocess.PIPE,
                )
            finally:
                os.close(slave)
            chunks = []
            while True:
                try:
                    data = os.read(master, 1024)
                    if not data:
                        break
                    chunks.append(data)
                except OSError:
                    break
            os.close(master)
            err = proc.stderr.read()
            proc.stderr.close()
            assert proc.wait(timeout=10) == 0 and err == b""
            out = b"".join(chunks).decode("utf-8")
            assert len(out.encode("utf-8")) <= 550
            assert "BLOODFORCE" in out and "bsf 0.2.1" in out
            assert ("\x1b[" in out) is has_ansi
            if not has_ansi:
                assert all(ord(ch) < 128 for ch in out)
