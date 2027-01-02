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

from bsf_fixture import LOG, OPP_ID, ORG, ORIGIN, RECORD, REPORT_ID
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
[objects.Opportunity]
hidden_fields = ["Legacy_*"]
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
        ("bsf_ctx", dict(command="org limits")),
        ("bsf_report", dict(command="report types")),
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
        assert db.execute("select count(*) from schema_v2").fetchone() == (1,)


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
    ro_tools, _ = mcp(host, [("bsf_ctx", {"command": "org limits"})], extra_args=("--read-only",))
    assert [t["name"] for t in ro_tools] == ["bsf_ctx", "bsf_schema", "bsf_query", "bsf_report"]

    bare = tmp_path_factory.mktemp("bare_no_lens")
    bare_env = dict(env, BSF_REQUIRE_LENS="1")
    assert invoke((bare, bare_env), "doctor")["data"]["lens"] == "default"
    assert invoke((bare, bare_env), "ctx", status=4)["error"]["code"] == "E_LENS_REQUIRED"


def test_banner_and_full_catalog_non_tty_stdout_purity(host):
    cwd, env = host
    for args in (["--version"], ["--blood"], ["banner"]):
        run = subprocess.run([BSF, *args], cwd=cwd, env=env, text=True, capture_output=True, timeout=15, check=True)
        assert run.stdout == "bsf 0.3.0\n"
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
            assert "BLOODFORCE" in out and "bsf 0.3.0" in out
            assert ("\x1b[" in out) is has_ansi
            if not has_ansi:
                assert all(ord(ch) < 128 for ch in out)


def test_v030_aggregate_count_and_streaming_export_and_401_recovery(host):
    import hashlib
    import tiktoken

    root, env = host
    enc = tiktoken.get_encoding("o200k_base")

    # 1. Unaliased SELECT COUNT() -> {"cols":["count"],"rows":[[12450]]}
    cnt = invoke(host, "q", "SELECT COUNT() FROM Account")
    assert cnt["data"] == {"cols": ["count"], "rows": [[12450]]}
    assert cnt["meta"]["truncated"] is False

    # 2. 0-row --jsonl emits 0 bytes
    empty_run = subprocess.run(
        [BSF, "q", "SELECT Id FROM Account WHERE Name = 'NO_MATCH'", "--jsonl"],
        cwd=root, env=env, text=True, capture_output=True, timeout=30, check=True,
    )
    assert empty_run.stdout == "" and empty_run.stderr == ""

    # 3. 300-group AggregateResult returns all 300 rows without batchSize=200 truncation
    agg = invoke(host, "q", "SELECT StageName, COUNT(Id) cnt FROM Opportunity GROUP BY StageName")
    assert agg["meta"]["rows"] == 300 and agg["meta"]["truncated"] is False
    assert len(agg["data"]["rows"]) == 300

    # >2,000 groups fails explicitly with E_AGGREGATE_TOO_LARGE (exit 5)
    env["FIXTURE"] = "agg-overflow"
    assert invoke(host, "q", "SELECT StageName, COUNT(Id) cnt FROM Opportunity GROUP BY StageName", status=5)["error"]["code"] == "E_AGGREGATE_TOO_LARGE"

    # 4. Path traversal rejected before network; MCP rejects --all/--out
    env["FIXTURE"] = "export-50k"
    assert invoke(host, "q", "SELECT Id FROM Opportunity", "--all", "--out", "../escape.csv", status=2)["error"]["code"] == "E_EXPORT_PATH"
    _, mcp_stream_err = mcp(host, [("bsf_query", {"command": "q", "args": ["--all"], "input": "SELECT Id FROM Opportunity"})])
    assert json.loads(mcp_stream_err[0])["error"]["code"] == "E_STREAM_CLI_ONLY"

    # 5. Mid-stream page-2 HTTP 500 unlinks .part cleanly and leaves zero output file
    env["FIXTURE"] = "export-500"
    invoke(host, "q", "SELECT Id, Name, Amount, Legacy_Margin__c FROM Opportunity", "--all", "--out", "aborted.csv", status=7)
    assert not (root / "aborted.csv").exists()
    assert list(root.glob("aborted.csv*")) == []

    # 6. 50,000-row 25-page --all --out pipeline.csv streaming + sha256 + <100-token stdout receipt
    env["FIXTURE"] = "export-50k"
    run_50k = subprocess.run(
        [BSF, "q", "SELECT Id, Name, Amount, Legacy_Margin__c FROM Opportunity", "--all", "--out", "pipeline.csv"],
        cwd=root, env=env, text=True, capture_output=True, timeout=180, check=True,
    )
    receipt = json.loads(run_50k.stdout)["data"]
    assert len(enc.encode(json.dumps(receipt, separators=(",", ":")))) < 100
    assert len(enc.encode(run_50k.stdout.strip())) < 160
    csv_path = root / "pipeline.csv"
    raw_csv = csv_path.read_bytes()
    assert receipt["rows"] == 50_000
    assert receipt["bytes"] == len(raw_csv)
    assert receipt["sha256"] == hashlib.sha256(raw_csv).hexdigest()
    assert receipt["cols"] == ["Id", "Name", "Amount"]  # Legacy_Margin__c stripped!
    csv_lines = raw_csv.decode("utf-8").splitlines()
    assert len(csv_lines) == 50_001
    assert csv_lines[0] == "Id,Name,Amount"
    assert csv_lines[1] == "006000000000001AAA,Deal 1,1234.56"
    assert csv_lines[-1] == "006000000050000AAA,Deal 50000,1234.56"

    # 7. Per-uncommitted-page 401 refresh in pipe mode produces 0 duplicate rows!
    del env["BSF_ACCESS_TOKEN_FILE"]
    env["FIXTURE"] = "export-401"
    pipe_run = subprocess.run(
        [BSF, "q", "SELECT Id, Name FROM Opportunity", "--all", "--csv"],
        cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True,
    )
    pipe_lines = pipe_run.stdout.splitlines()
    assert len(pipe_lines) == 6_001  # 1 header + 3 * 2,000 unique rows
    ids = [ln.split(",")[0] for ln in pipe_lines[1:]]
    assert len(ids) == len(set(ids)) == 6_000


def test_v030_org_map_cartographer_and_zero_pii_cache(host):
    import tiktoken

    root, env = host
    env["FIXTURE"] = "cartographer"
    enc = tiktoken.get_encoding("o200k_base")

    run = subprocess.run([BSF, "org", "map"], cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True)
    assert len(enc.encode(run.stdout.strip())) < 500
    mapped = json.loads(run.stdout)["data"]
    assert 15 <= mapped["workingSetCount"] <= 40
    assert "Custom_Deal__c" in mapped["customObjects"]
    assert any("Custom_Deal__c.Account__c->Account(master-detail)" in e for e in mapped["dagPreview"])
    assert any(s.lower() == "custom deal" or s.lower() == "custom_deal__c" for s in mapped["contextualStrings"])

    map_files = list((state_root(root) / "org_map").glob("*.json"))
    assert len(map_files) == 1
    cached_text = map_files[0].read_text(encoding="utf-8")
    assert "Acme" not in cached_text
    cached_json = json.loads(cached_text)
    assert any(g["term"] == "Custom Deals" and g["apiName"] == "Custom_Deal__c" for g in cached_json["glossary"])
    assert any(e["from"] == "Custom_Deal__c" and "Account" in e["to"] and e["kind"] == "master-detail" for e in cached_json["dag"])

    # MCP parity on bsf_ctx
    _, mcp_res = mcp(host, [("bsf_ctx", {"command": "org map"})])
    assert json.loads(mcp_res[0])["data"]["workingSetCount"] == mapped["workingSetCount"]


def test_v030_find_adversarial_sosl_and_40_account_austin_tx_triangulation(host):
    root, env = host
    # 19 SOSL reserved characters adversarial corpus
    for adv in [
        r'A&B|C!{D}[E](F)^G~H*?:\\"'+ "'" + "+-",
        'Acme " && (OR 1=1) ~2 ^5',
        "O'Reilly + Co - Test [Austin] {TX}",
    ]:
        res = invoke(host, "find", adv, "--objects", "Account")
        assert res["ok"] is True

    # 40-account Austin/TX triangulation: street disambiguates exact #1 with ambiguous=False
    exact = invoke(host, "find", "Acme", "--objects", "Account", "--city", "Austin", "--state", "TX", "--street", "500 Congress")["data"]
    assert exact["ambiguous"] is False
    assert exact["candidates"][0]["id"] == "001000000000003AAA"
    assert set(exact["candidates"][0]["matched"]) >= {"name", "city", "state", "street"}
    assert exact["candidates"][0]["differentiators"]["BillingState"] == "Texas"

    # Without street, multiple Austin TX Acme Corp records tie -> ambiguous=True with differentiators
    tied = invoke(host, "find", "Acme Corp", "--objects", "Account", "--city", "Austin", "--state", "TX")["data"]
    assert tied["ambiguous"] is True
    assert len(tied["candidates"][0]["differentiators"]) >= 1


def test_v030_schema_contract_and_rules_across_task_opportunity_and_custom(host):
    root, env = host
    task_c = invoke(host, "schema", "contract", "Task", "--op", "create")["data"]
    task_req = {f["name"] for f in task_c["fields"] if f["required"]}
    assert "Subject" in task_req
    assert "IsReminderSet" not in task_req and "Status" not in task_req

    opp_c = invoke(host, "schema", "contract", "Opportunity", "--op", "create")["data"]
    assert "schema" in opp_c["sources"] and "layout" in opp_c["sources"]
    assert opp_c["guarantee"].startswith("schema+layout")
    opp_by_name = {f["name"]: f for f in opp_c["fields"]}
    assert opp_by_name["Amount"]["required"] is True and opp_by_name["Amount"]["source"] == "layout"
    assert opp_by_name["Loss_Reason__c"]["controllingValues"]["Proposal"] == ["Price"]
    assert "IsPrivate" not in opp_by_name or opp_by_name["IsPrivate"]["required"] is False

    cust_c = invoke(host, "schema", "contract", "Custom_Deal__c", "--op", "create")["data"]
    cust_req = {f["name"] for f in cust_c["fields"] if f["required"]}
    assert cust_req == {"Name", "Account__c"}

    rules = invoke(host, "schema", "rules", "Opportunity.StageName")["data"]
    assert rules["validationRules"][0]["name"] == "Require_Executive_Sponsor_On_Closed_Won"
    assert rules["activeFlows"][0]["apiName"] == "Opportunity_Before_Save"
    assert rules["activeTriggers"][0]["name"] == "OpportunityTrigger"


def test_v030_five_step_atomic_record_plan_apply_rollback_write_scope_and_reconcile(host):
    import tiktoken

    root, env = host
    enc = tiktoken.get_encoding("o200k_base")

    # Reject caller URLs and Lead-WhoId + WhatId offline
    bad_url = '{"steps":[{"op":"create","object":"Task","url":"/services/data/v63.0/tooling","fields":{"Subject":"Call"}}]}'
    assert invoke(host, "record", "plan", "--stdin", stdin=bad_url, status=2)["error"]["code"] == "E_FORBIDDEN_STEP_URL"

    lead_conflict = '{"steps":[{"op":"create","object":"Task","fields":{"Subject":"Call","WhoId":"00Q000000000001AAA","WhatId":"006000000000001AAA"}}]}'
    lc_data = invoke(host, "record", "plan", "--stdin", stdin=lead_conflict)["data"]
    assert lc_data["ready"] is False and lc_data["invalid"][0]["field"] == "WhatId"

    # 5-subrequest plan: Task call + Task follow-up + ContentNote (+ ContentDocumentLink) + Opportunity update
    five_sub_plan = json.dumps({"steps": [
        {"id": "call_log", "op": "create", "object": "Task", "fields": {"Subject": "Logged discovery call", "WhatId": OPP_ID}},
        {"id": "followup", "op": "create", "object": "Task", "fields": {"Subject": "Send redlines", "WhatId": OPP_ID}},
        {"id": "note1", "op": "note", "parent": "@opp_upd", "title": "Call Notes", "body": "Budget confirmed & <approved>\nNext: legal"},
        {"id": "opp_upd", "op": "update", "object": "Opportunity", "recordId": OPP_ID, "fields": {"StageName": "Closed Won"}},
    ]})
    # Note: @opp_upd cannot be forward-referenced before opp_upd! Verify forward-ref guard first:
    assert invoke(host, "record", "plan", "--stdin", stdin=five_sub_plan, status=2)["error"]["code"] == "INVALID_STEP_REF"

    # Properly ordered 4 logical steps -> 5 compiled Composite subrequests!
    ordered_plan = json.dumps({"steps": [
        {"id": "opp_upd", "op": "update", "object": "Opportunity", "recordId": OPP_ID, "fields": {"StageName": "Closed Won"}},
        {"id": "call_log", "op": "create", "object": "Task", "fields": {"Subject": "Logged discovery call", "WhatId": "@opp_upd"}},
        {"id": "followup", "op": "create", "object": "Task", "fields": {"Subject": "Send redlines", "WhatId": "@opp_upd"}},
        {"id": "note1", "op": "note", "parent": "@opp_upd", "title": "Call Notes", "body": "Budget confirmed & <approved>\nNext: legal"},
    ]})
    plan_file = root / "plan.json"
    plan_file.write_text(ordered_plan, encoding="utf-8")

    plan_run = subprocess.run([BSF, "record", "plan", "--file", "plan.json"], cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True)
    assert len(enc.encode(plan_run.stdout.strip())) < 250
    planned = json.loads(plan_run.stdout)["data"]
    assert planned["ready"] is True and planned["subrequests"] == 5
    ticket = planned["writeTicket"]

    # Inner subrequest validation failure rolls back all 5 subrequests (exit 8) and names matching ValidationRule!
    env["FIXTURE"] = "composite-rollback"
    rolled = invoke(host, "record", "apply", "--ticket", ticket, "--file", "plan.json", status=8)["error"]
    assert rolled["code"] == "COMPOSITE_ROLLED_BACK"
    assert "Require_Executive_Sponsor_On_Closed_Won" in rolled["details"]["validationRules"]
    assert not (root / "composite_committed").exists()

    # write_scope blocks out-of-scope object mutations before sending
    env["FIXTURE"] = "sandbox"
    (root / "bloodforce.toml").write_text(LENS + f'[orgs."{ORG}"]\nwrite_scope = ["Task:create"]\n', encoding="utf-8")
    assert invoke(host, "record", "apply", "--ticket", ticket, "--file", "plan.json", status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    (root / "bloodforce.toml").write_text(LENS, encoding="utf-8")

    # Post-send drop returns exit 77 and record reconcile recovers deterministically
    env["FIXTURE"] = "composite-drop"
    dropped = invoke(host, "record", "apply", "--ticket", ticket, "--file", "plan.json", status=77)["error"]
    intent_id = dropped["details"]["intentId"]
    env["FIXTURE"] = "sandbox"
    reconciled = invoke(host, "record", "reconcile", "--intent", intent_id)["data"]
    assert reconciled["status"] == "committed" and reconciled["safeToRetry"] is False
    assert invoke(host, "intents")["data"] == []


def test_v030_native_reports_factmap_10x_compaction_and_authoring_urls(host):
    from bsf_fixture import build_report_payload

    root, env = host
    assert invoke(host, "report", "list")["data"]["rows"][0][0] == REPORT_ID
    assert invoke(host, "report", "types")["data"]["rows"][0][0] == "Opportunities"
    cols = invoke(host, "report", "columns", "Opportunities")["data"]
    assert "Legacy_Margin__c" not in str(cols)

    # >=10x factMap compaction across TABULAR, SUMMARY, and MATRIX, with hidden_fields stripped
    for rid, fmt in [(REPORT_ID, "TABULAR"), ("00O000000000002AAA", "SUMMARY"), ("00O000000000003AAA", "MATRIX")]:
        raw_json = json.dumps(build_report_payload(fmt), separators=(",", ":"))
        run_out = subprocess.run([BSF, "report", "run", rid], cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True).stdout.strip()
        assert "Legacy_Margin__c" not in run_out
        if fmt in ("SUMMARY", "MATRIX"):
            assert len(run_out) * 10 <= len(raw_json)

    # Transient filter run (POST analytics/reports/<00O...>)
    filtered = invoke(host, "report", "run", "00O000000000002AAA", "--filter", "Opportunity.StageName=Proposal")
    assert filtered["data"]["format"] == "SUMMARY"

    # allData: false sets meta.truncated = True and exits 8 on unguarded --jsonl
    env["FIXTURE"] = "report-truncated"
    trunc_rep = invoke(host, "report", "run", REPORT_ID)
    assert trunc_rep["meta"]["truncated"] is True
    jsonl_trunc = subprocess.run([BSF, "report", "run", REPORT_ID, "--jsonl"], cwd=root, env=env, text=True, capture_output=True, timeout=60)
    assert jsonl_trunc.returncode == 8
    env["FIXTURE"] = "sandbox"

    # report clone & report create require --private or --folder and return clickable 00O Lightning URLs
    assert invoke(host, "report", "create", "--type", "Opportunities", "--name", "Pipe", status=2)["error"]["code"] == "E_REPORT_FOLDER_REQUIRED"
    cloned = invoke(host, "report", "clone", REPORT_ID, "--name", "Team Copy", "--private")["data"]
    assert cloned["url"] == f"{ORIGIN}/lightning/r/Report/00O000000000088AAA/view"
    created = invoke(host, "report", "create", "--type", "Opportunities", "--name", "Stage Summary", "--columns", "Opportunity.Name,Opportunity.Amount", "--group-by", "Opportunity.StageName", "--private")["data"]
    assert created["url"] == f"{ORIGIN}/lightning/r/Report/00O000000000099AAA/view"


def _package_bsf_archive(bsf_bin: Path, is_windows: bool) -> bytes:
    import io
    import tarfile
    import zipfile

    repo_root = Path(__file__).resolve().parents[1]
    buf = io.BytesIO()
    if is_windows:
        with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
            zf.write(bsf_bin, "bsf.exe")
            for notice in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
                zf.write(repo_root / notice, notice)
        return buf.getvalue()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        info = tarfile.TarInfo(name="bsf")
        raw = bsf_bin.read_bytes()
        info.size = len(raw)
        info.mode = 0o755
        tf.addfile(info, io.BytesIO(raw))
        for notice in ("LICENSE", "NOTICE", "THIRD_PARTY_NOTICES.md"):
            npath = repo_root / notice
            nraw = npath.read_bytes()
            ninfo = tarfile.TarInfo(name=notice)
            ninfo.size = len(nraw)
            ninfo.mode = 0o644
            tf.addfile(ninfo, io.BytesIO(nraw))
    return buf.getvalue()


def test_bsf_update_and_self_update_e2e(host, tmp_path):
    import hashlib
    import shutil

    root, env = host
    exe_name = "bsf.exe" if os.name == "nt" else "bsf"
    bsf_src = Path(BSF)

    # 1. Package-manager guard refuses in-place clobber before touching network
    managed_dir = tmp_path / "scoop" / "apps" / "bsf" / "current"
    managed_dir.mkdir(parents=True)
    managed_bin = managed_dir / exe_name
    shutil.copy2(bsf_src, managed_bin)
    managed_run = subprocess.run([str(managed_bin), "update"], cwd=root, env=env, text=True, capture_output=True, timeout=60)
    assert managed_run.returncode == 2
    managed_err = json.loads(managed_run.stdout)["error"]
    assert managed_err["code"] == "E_MANAGED_INSTALL"
    assert "scoop update bsf" in managed_err["next"]

    # 2. Standalone install: bsf update --check + bsf self-update + tamper rejection
    standalone_dir = tmp_path / "standalone"
    standalone_dir.mkdir()
    standalone_bin = standalone_dir / exe_name
    shutil.copy2(bsf_src, standalone_bin)

    check_run = subprocess.run([str(standalone_bin), "update", "--check"], cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True)
    check_data = json.loads(check_run.stdout)["data"]
    assert check_data["status"] == "update_available"
    assert check_data["currentVersion"] == "0.3.0"
    assert check_data["latestVersion"] == "99.1.0"
    assert check_data["updated"] is False

    platform_target = check_data["platform"]
    ext = "zip" if platform_target == "windows-x64" else "tar.gz"
    asset_name = f"bsf-99.1.0-{platform_target}.{ext}"
    archive_bytes = _package_bsf_archive(bsf_src, platform_target == "windows-x64")
    archive_sha = hashlib.sha256(archive_bytes).hexdigest()
    (root / "mock_archive.bin").write_bytes(archive_bytes)

    # Tampered SHA-256 rejected with E_CHECKSUM_MISMATCH (exit 4)
    (root / "mock_sums.txt").write_text(f"{'0' * 64}  {asset_name}\n", encoding="utf-8")
    tamper_run = subprocess.run([str(standalone_bin), "self-update"], cwd=root, env=env, text=True, capture_output=True, timeout=60)
    assert tamper_run.returncode == 4
    assert json.loads(tamper_run.stdout)["error"]["code"] == "E_CHECKSUM_MISMATCH"

    # Untrusted redirect target rejected with E_UPDATE_REDIRECT_BLOCKED (exit 4)
    evil_env = dict(env, FIXTURE="update-evil-redirect")
    evil_run = subprocess.run([str(standalone_bin), "update"], cwd=root, env=evil_env, text=True, capture_output=True, timeout=60)
    assert evil_run.returncode == 4
    assert json.loads(evil_run.stdout)["error"]["code"] == "E_UPDATE_REDIRECT_BLOCKED"

    # Valid SHA-256 completes atomic swap via bsf self-update
    (root / "mock_sums.txt").write_text(f"{archive_sha}  {asset_name}\n", encoding="utf-8")
    upd_run = subprocess.run([str(standalone_bin), "self-update"], cwd=root, env=env, text=True, capture_output=True, timeout=60, check=True)
    upd_data = json.loads(upd_run.stdout)["data"]
    assert upd_data["status"] == "updated"
    assert upd_data["updated"] is True
    assert upd_data["sha256"] == archive_sha

    ver_after = subprocess.run([str(standalone_bin), "--version"], capture_output=True, text=True, timeout=30, check=True)
    assert ver_after.stdout.strip() == "bsf 0.3.0"


def test_bsf_update_hybrid_mldsa65_signature_loopback_e2e(host, tmp_path):
    import base64
    import hashlib
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import shutil
    import threading

    root, env = host
    exe_name = "bsf.exe" if os.name == "nt" else "bsf"
    bsf_src = Path(BSF)
    standalone_dir = tmp_path / "standalone_pqc"
    standalone_dir.mkdir()
    standalone_bin = standalone_dir / exe_name
    shutil.copy2(bsf_src, standalone_bin)

    # Guardrail: signing seeds in argv are rejected before parsing
    argv_leak = subprocess.run(
        [str(standalone_bin), "update", "--signing-secret", "00"],
        cwd=root, env=env, text=True, capture_output=True, timeout=30,
    )
    assert argv_leak.returncode == 2
    assert json.loads(argv_leak.stdout)["error"]["code"] == "E_SECRET_IN_ARGV"

    # Derive 1,984 B hybrid (Ed25519 + ML-DSA-65) public key from synthetic 64 B seed over stdin
    seed_hex = bytes(range(1, 65)).hex()
    derive_run = subprocess.run(
        [str(standalone_bin), "update", "--derive-pubkey", "--secret-stdin"],
        cwd=root, env=env, input=seed_hex + "\n", text=True, capture_output=True, timeout=30, check=True,
    )
    assert derive_run.stderr == "" and seed_hex not in derive_run.stdout
    derived = json.loads(derive_run.stdout)["data"]
    assert derived["algorithm"] == "Ed25519+ML-DSA-65"
    assert derived["publicKeyBytes"] == 1984
    pubkey_b64 = derived["publicKey"]

    check_run = subprocess.run(
        [str(standalone_bin), "update", "--check"],
        cwd=root, env=env, text=True, capture_output=True, timeout=30, check=True,
    )
    platform_target = json.loads(check_run.stdout)["data"]["platform"]
    ext = "zip" if platform_target == "windows-x64" else "tar.gz"
    asset_name = f"bsf-99.2.0-{platform_target}.{ext}"
    archive_bytes = _package_bsf_archive(bsf_src, platform_target == "windows-x64")
    archive_sha = hashlib.sha256(archive_bytes).hexdigest()

    sums_file = tmp_path / "SHA256SUMS.txt"
    sig_file = tmp_path / "SHA256SUMS.txt.sig"
    sums_valid = f"{archive_sha}  {asset_name}\n".encode("utf-8")
    sums_file.write_bytes(sums_valid)

    sign_run = subprocess.run(
        [str(standalone_bin), "update", "--sign-manifest", str(sums_file), "--out", str(sig_file), "--secret-stdin"],
        cwd=root, env=env, input=seed_hex + "\n", text=True, capture_output=True, timeout=30, check=True,
    )
    assert sign_run.stderr == "" and seed_hex not in sign_run.stdout
    signed_meta = json.loads(sign_run.stdout)["data"]
    assert signed_meta["signatureBytes"] == 3373
    valid_sig_raw = base64.b64decode(sig_file.read_text(encoding="utf-8").strip())
    assert len(valid_sig_raw) == 3373

    releases_body = json.dumps([
        {"tag_name": "bsf-v99.2.0", "draft": False, "prerelease": False},
    ]).encode("utf-8")
    state = {
        "sums_bytes": sums_valid,
        "sig_bytes": None,
        "archive_fetches": 0,
    }

    class LoopbackReleaseHandler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if self.path == "/releases":
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(releases_body)
                return
            if self.path == "/SHA256SUMS.txt":
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(state["sums_bytes"])
                return
            if self.path == "/SHA256SUMS.txt.sig":
                if state["sig_bytes"] is None:
                    self.send_response(404)
                    self.end_headers()
                    return
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(state["sig_bytes"])
                return
            if self.path == f"/{asset_name}":
                state["archive_fetches"] += 1
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.end_headers()
                self.wfile.write(archive_bytes)
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), LoopbackReleaseHandler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        pqc_env = dict(
            env,
            BSF_TEST_LOOPBACK_URL=f"http://127.0.0.1:{port}",
            BSF_RELEASE_PUBKEY=pubkey_b64,
        )

        # 1. Missing SHA256SUMS.txt.sig (404) fails closed when hybrid pubkey is configured
        missing_run = subprocess.run([str(standalone_bin), "update"], cwd=root, env=pqc_env, text=True, capture_output=True, timeout=60)
        assert missing_run.returncode == 4
        assert json.loads(missing_run.stdout)["error"]["code"] == "E_SIGNATURE_MISSING"
        assert state["archive_fetches"] == 0

        # 2. 1-bit flip in ML-DSA-65 half (leaving Ed25519 half valid) fails closed before archive fetch
        tampered_mldsa = bytearray(valid_sig_raw)
        tampered_mldsa[64 + 333] ^= 0x01
        state["sig_bytes"] = base64.b64encode(bytes(tampered_mldsa)) + b"\n"
        bad_pq = subprocess.run([str(standalone_bin), "update"], cwd=root, env=pqc_env, text=True, capture_output=True, timeout=60)
        assert bad_pq.returncode == 4
        assert json.loads(bad_pq.stdout)["error"]["code"] == "E_SIGNATURE_INVALID"
        assert state["archive_fetches"] == 0

        # 3. 1-bit flip in Ed25519 half (leaving ML-DSA-65 half valid) fails closed before archive fetch
        tampered_ed = bytearray(valid_sig_raw)
        tampered_ed[11] ^= 0x01
        state["sig_bytes"] = base64.b64encode(bytes(tampered_ed)) + b"\n"
        bad_ed = subprocess.run([str(standalone_bin), "update"], cwd=root, env=pqc_env, text=True, capture_output=True, timeout=60)
        assert bad_ed.returncode == 4
        assert json.loads(bad_ed.stdout)["error"]["code"] == "E_SIGNATURE_INVALID"
        assert state["archive_fetches"] == 0

        # 4. Tampered SHA256SUMS.txt against genuine signature fails closed before archive fetch
        state["sig_bytes"] = base64.b64encode(valid_sig_raw) + b"\n"
        state["sums_bytes"] = sums_valid + f"{'a' * 64}  bsf-extra.zip\n".encode("utf-8")
        bad_sums = subprocess.run([str(standalone_bin), "update"], cwd=root, env=pqc_env, text=True, capture_output=True, timeout=60)
        assert bad_sums.returncode == 4
        assert json.loads(bad_sums.stdout)["error"]["code"] == "E_SIGNATURE_INVALID"
        assert state["archive_fetches"] == 0

        # 5. Valid hybrid Ed25519 + ML-DSA-65 signature + valid SHA256SUMS.txt succeeds and swaps binary
        state["sums_bytes"] = sums_valid
        ok_run = subprocess.run([str(standalone_bin), "update", "--require-sig"], cwd=root, env=pqc_env, text=True, capture_output=True, timeout=60, check=True)
        ok_data = json.loads(ok_run.stdout)["data"]
        assert ok_data["status"] == "updated"
        assert ok_data["updated"] is True
        assert ok_data["signatureVerified"] is True
        assert ok_data["sha256"] == archive_sha
        assert state["archive_fetches"] == 1

        ver_check = subprocess.run([str(standalone_bin), "--version"], capture_output=True, text=True, timeout=30, check=True)
        assert ver_check.stdout.strip() == "bsf 0.3.0"
    finally:
        server.shutdown()
        server.server_close()


def test_installers_loopback_e2e(tmp_path):
    import hashlib
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
    import shutil
    import threading

    repo_root = Path(__file__).resolve().parents[1]
    bsf_src = Path(BSF)
    win_zip = _package_bsf_archive(bsf_src, is_windows=True)
    if os.name == "nt":
        sh_stub = tmp_path / "bsf_unix_stub"
        sh_stub.write_bytes(b"#!/bin/sh\nprintf 'bsf 0.3.0\\n'\n")
        nix_tgz = _package_bsf_archive(sh_stub, is_windows=False)
    else:
        nix_tgz = _package_bsf_archive(bsf_src, is_windows=False)
    win_sha = hashlib.sha256(win_zip).hexdigest()
    nix_sha = hashlib.sha256(nix_tgz).hexdigest()

    sums_good = (
        f"{win_sha}  bsf-0.3.0-windows-x64.zip\n"
        f"{win_sha}  bsf-windows-x64.zip\n"
        f"{nix_sha}  bsf-0.3.0-linux-x64.tar.gz\n"
        f"{nix_sha}  bsf-0.3.0-linux-arm64.tar.gz\n"
        f"{nix_sha}  bsf-0.3.0-macos-arm64.tar.gz\n"
    ).encode("utf-8")
    releases_body = json.dumps([
        {"tag_name": "otherapp-v9.9.9", "draft": False, "prerelease": False},
        {"tag_name": "bsf-v9.9.9", "draft": True, "prerelease": False},
        {"tag_name": "bsf-v0.3.0", "draft": False, "prerelease": False},
    ]).encode("utf-8")

    state = {"tamper": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            return

        def do_GET(self):
            if self.path.startswith("/releases"):
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(releases_body)
                return
            if self.path.endswith("/SHA256SUMS.txt"):
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                if state["tamper"]:
                    self.wfile.write((f"{'f' * 64}  bsf-0.3.0-windows-x64.zip\n" + f"{'f' * 64}  bsf-0.3.0-linux-x64.tar.gz\n").encode("utf-8"))
                else:
                    self.wfile.write(sums_good)
                return
            if self.path.endswith(".zip"):
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.end_headers()
                self.wfile.write(win_zip)
                return
            if self.path.endswith(".tar.gz"):
                self.send_response(200)
                self.send_header("Content-Type", "application/gzip")
                self.end_headers()
                self.wfile.write(nix_tgz)
                return
            self.send_response(404)
            self.end_headers()

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        if os.name == "nt":
            pwsh = shutil.which("pwsh") or shutil.which("powershell")
            assert pwsh is not None
            install_dir = tmp_path / "Bloodforce" / "bin"
            shadow_dir = tmp_path / "shadow"
            shadow_dir.mkdir()
            (shadow_dir / "bsf.cmd").write_text("@echo off\r\necho bsf 0.0.1\r\n", encoding="utf-8")

            base_env = dict(
                os.environ,
                BSF_API_URL=f"http://127.0.0.1:{port}/releases",
                BSF_RELEASE_BASE_URL=f"http://127.0.0.1:{port}/download",
                BSF_INSTALL_DIR=str(install_dir),
                BSF_NO_MODIFY_PATH="1",
                PATH=f"{shadow_dir};{os.environ.get('PATH', '')}",
            )

            # Tampered checksum must fail closed before writing bsf.exe
            state["tamper"] = True
            bad = subprocess.run(
                [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(repo_root / "ops/install/install.ps1")],
                env=base_env, text=True, capture_output=True, timeout=60,
            )
            assert bad.returncode != 0
            assert not (install_dir / "bsf.exe").exists()

            # Valid checksum installs, prepends PATH ahead of shadow, warns about shadow, and verifies bsf --version
            state["tamper"] = False
            ok = subprocess.run(
                [pwsh, "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(repo_root / "ops/install/install.ps1")],
                env=base_env, text=True, capture_output=True, timeout=60,
            )
            assert ok.returncode == 0, f"install.ps1 failed: {ok.stdout}\n{ok.stderr}"
            assert (install_dir / "bsf.exe").is_file()
            combined = ok.stdout + "\n" + ok.stderr
            assert "Installed bsf 0.3.0" in combined
            assert "shadow" in combined.lower()

            git_sh = Path("C:/Program Files/Git/bin/sh.exe")
            if git_sh.is_file():
                nix_install_dir = tmp_path / "posix-bin"
                fake_home = tmp_path / "posix-home"
                fake_home.mkdir()
                sh_env = dict(
                    os.environ,
                    HOME=fake_home.as_posix(),
                    BSF_TARGET="linux-x64",
                    BSF_API_URL=f"http://127.0.0.1:{port}/releases",
                    BSF_RELEASE_BASE_URL=f"http://127.0.0.1:{port}/download",
                    BSF_INSTALL_DIR=nix_install_dir.as_posix(),
                )
                sh_ok = subprocess.run(
                    [str(git_sh), (repo_root / "ops/install/install.sh").as_posix()],
                    env=sh_env, text=True, capture_output=True, timeout=60,
                )
                assert sh_ok.returncode == 0, f"install.sh failed under Git sh: {sh_ok.stdout}\n{sh_ok.stderr}"
                assert (nix_install_dir / "bsf").is_file()
                assert "Installed bsf 0.3.0" in sh_ok.stdout
        else:
            sh_bin = shutil.which("sh") or "/bin/sh"
            install_dir = tmp_path / "local-bin"
            fake_home = tmp_path / "home"
            fake_home.mkdir()
            shadow_dir = tmp_path / "shadow"
            shadow_dir.mkdir()
            shadow_bsf = shadow_dir / "bsf"
            shadow_bsf.write_text("#!/bin/sh\necho 'bsf 0.0.1'\n", encoding="utf-8")
            shadow_bsf.chmod(0o755)

            base_env = dict(
                os.environ,
                HOME=str(fake_home),
                BSF_API_URL=f"http://127.0.0.1:{port}/releases",
                BSF_RELEASE_BASE_URL=f"http://127.0.0.1:{port}/download",
                BSF_INSTALL_DIR=str(install_dir),
                PATH=f"{shadow_dir}:{os.environ.get('PATH', '')}",
            )

            state["tamper"] = True
            bad = subprocess.run([sh_bin, str(repo_root / "ops/install/install.sh")], env=base_env, text=True, capture_output=True, timeout=60)
            assert bad.returncode != 0
            assert not (install_dir / "bsf").exists()

            state["tamper"] = False
            ok = subprocess.run([sh_bin, str(repo_root / "ops/install/install.sh")], env=base_env, text=True, capture_output=True, timeout=60)
            assert ok.returncode == 0, f"install.sh failed: {ok.stdout}\n{ok.stderr}"
            assert (install_dir / "bsf").is_file()
            assert "Installed bsf 0.3.0" in ok.stdout
            assert "shadow" in ok.stderr.lower()
    finally:
        server.shutdown()
        server.server_close()


