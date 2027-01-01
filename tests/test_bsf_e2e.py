"""Exercise the installed executable, not a test-only bypass of the firewall."""

import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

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


@pytest.fixture
def host(tmp_path):
    for exe in ("sf", "curl"):
        path = tmp_path / exe
        shutil.copyfile(Path(__file__).with_name("bsf_fixture.py"), path)
        path.chmod(0o700)
    (tmp_path / "bloodforce.toml").write_text(LENS)
    (tmp_path / "sfdx-project.json").write_text('{"packageDirectories":[{"path":"force-app"}]}')
    (tmp_path / "Demo.cls").write_text("public class Demo {}")
    (tmp_path / "session").write_text("synthetic-only\n")
    (tmp_path / "session").chmod(0o600)
    return tmp_path, dict(
        PATH=str(tmp_path) + os.pathsep + os.environ["PATH"], HOME=str(tmp_path),
        XDG_CACHE_HOME=str(tmp_path / "cache"), BSF_TRANSPORT="curl", BSF_TARGET_ORG="dev",
        BSF_ACCESS_TOKEN_FILE=str(tmp_path / "session"), BSF_INSTANCE_URL=ORIGIN,
    )


def mcp(host, calls):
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
    run = subprocess.run([BSF, "mcp"], cwd=cwd, env=env, text=True, capture_output=True,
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
    assert invoke(host, "doctor")["data"]["cache"] == "cold"
    assert not (root / "cache").exists()
    assert len(invoke(host, "help", "--json")["data"]) >= 24
    ctx = invoke(host, "ctx")
    assert ctx["org"]["id"] == ORG
    assert ctx["data"]["dailyApiRemaining"] == 14991
    assert ctx["data"]["presets"] == 1 and ctx["data"]["packageDirs"] == ["force-app"]
    assert invoke(host, "org", "limits")["data"]["DailyApiRequests"] == [14991, 15000]
    assert invoke(host, "org", "display")["data"]["alias"] == "dev"
    assert invoke(host, "org", "list")["data"][0]["orgId"] == ORG
    (root / "session").chmod(0o644)
    assert invoke(host, "ctx", status=3)["error"]["code"] == "E_TOKEN_FILE_PERMISSIONS"
    del env["BSF_ACCESS_TOKEN_FILE"]
    assert invoke(host, "ctx", "--token-stdin", stdin="synthetic-only\n") == ctx
    env["FIXTURE"] = "expired"
    assert invoke(host, "ctx") == ctx
    assert (root / "requests").read_text().splitlines().count("sf") == 2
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
    assert trace.read_text().splitlines() == ["identity", "GET limits", "GET limits"]
    call = ("bsf_ctx", dict(command="ctx"))
    _, results = mcp(host, [call, call])
    assert [json.loads(r) for r in results] == [ctx, ctx]
    assert trace.read_text().splitlines()[3:] == ["sf", "auth", "identity", "GET limits", "GET limits"]


@pytest.mark.parametrize("mode", ["invalid", "failed"])
def test_redacted_display_fails_closed(host, mode):
    root, env = host
    del env["BSF_ACCESS_TOKEN_FILE"]
    env["FIXTURE"] = mode
    error = invoke(host, "ctx", status=3)
    assert "synthetic-warning" not in str(error)
    assert (root / "requests").read_text().splitlines() == ["sf", "auth"]


def test_no_transmission_or_secret_echo(host):
    root, env = host
    assert invoke(host, "ctx", "--token", "synthetic-only", status=2)["error"]["code"] == "E_SECRET_IN_ARGV"
    env["BSF_INSTANCE_URL"] = "https://evil.test"
    assert invoke(host, "ctx", status=3)["error"]["code"] == "E_ORIGIN_OR_ORG"
    (root / "bloodforce.toml").write_text('schema_version = 1\npassword = "synthetic-only"')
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
    assert (root / "requests").read_text().count("/describe") == 1
    invoke(host, "schema", "fields", "Account", "--refresh")
    # A different principal necessarily has a different access session.
    (root / "session").write_text("synthetic-rotated\n")
    env["FIXTURE"] = "rotated"
    env["PRINCIPAL"] = "005000000000002AAA"
    invoke(host, "schema", "fields", "Account")
    assert (root / "requests").read_text().count("/describe") == 3
    assert invoke(host, "q", "Account")["meta"]["rows"] == 2
    page = invoke(host, "q", "Account", "--preset", "named", "--select-defaults", "--limit", "1")
    assert page["data"] == {"cols": ["Id", "Name"], "rows": [[RECORD, "one"]]}
    assert page["meta"]["truncated"]
    second = invoke(host, "q", "Account", "--preset", "named", "--cursor", page["meta"]["next_cursor"])
    assert second["data"]["rows"] == [[RECORD, "two"]]
    (root / "query").write_text("SELECT Id,(SELECT Id FROM Contacts) FROM Account")
    flagged = invoke(host, "q", "--file", "query", "--include-deleted")
    assert flagged["meta"]["truncatedSubqueries"]
    children = flagged["data"]["cols"].index("Contacts")
    assert flagged["data"]["rows"][0][children] == {
        "totalSize": 2, "done": False, "truncated": True, "nextRecordsUrl": "/services/data/v63.0/query/kids",
        "records": [{"Id": "c1"}],
    }
    assert flagged["data"]["rows"][1][children] == [{"Id": "c2", "Owner": {"Name": None}}]
    assert "attributes" not in str(flagged) and not flagged["meta"]["truncated"]
    assert "GET queryAll" in (root / "requests").read_text()
    assert invoke(host, "doctor")["data"]["cache"] == "wal"


def test_verified_cli_binding_and_private_state(host):
    root, env = host
    trace = root / "requests"
    db = root / "cache/bloodforce/verified/state.db"
    fields = ("schema", "fields", "Account")
    answer = invoke(host, *fields)
    cold = trace.read_text()
    assert cold.splitlines() == ["identity", "GET /services/oauth2/userinfo", "GET sobjects/Account/describe"]
    assert invoke(host, *fields) == answer and trace.read_text() == cold
    assert db.stat().st_mode & 0o7777 == 0o600
    assert db.parent.stat().st_mode & 0o7777 == 0o700
    assert all(b"synthetic-only" not in p.read_bytes() for p in db.parent.iterdir() if p.is_file())
    assert invoke(host, *fields, "--refresh") == answer
    assert trace.read_text() == cold * 2
    # An authenticated row cannot be relabeled to select another user's projection.
    with sqlite3.connect(db) as conn:
        row, = conn.execute("select org_id,user_id,api_version,length(binding),length(seal) from verified_v1")
        assert row == (ORG, "005000000000001AAA", "63.0", 64, 64)
        conn.execute("update verified_v1 set user_id='005000000000002AAA'")
    assert invoke(host, *fields) == answer
    assert trace.read_text().splitlines().count("identity") == 3
    assert trace.read_text().count("userinfo") == 3
    env["BSF_ORG_ID"] = "00D000000000002AAA"
    assert invoke(host, *fields, status=3)["error"]["code"] == "E_ORIGIN_OR_ORG"
    del env["BSF_ORG_ID"]
    env["BSF_API_VERSION"] = "64.0"
    invoke(host, *fields)
    env["BSF_INSTANCE_URL"] = "https://other.sandbox.my.salesforce.com"
    invoke(host, *fields)
    assert trace.read_text().splitlines().count("identity") == 5
    db.chmod(0o644)
    invoke(host, *fields)
    invoke(host, *fields)
    assert trace.read_text().splitlines().count("identity") == 7
    assert db.stat().st_mode & 0o7777 == 0o644


@pytest.mark.parametrize("mode,status", [("401", 3), ("403", 4), ("quota", 7)])
def test_identity_denial_invalidates_without_replaying_explicit_input(host, mode, status):
    root, env = host
    env["FIXTURE"] = mode
    invoke(host, "org", "display")
    invoke(host, "ctx", status=status)
    invoke(host, "org", "display")
    assert (root / "requests").read_text().splitlines() == ["identity", "GET limits", "identity"]


def test_mcp_identity_is_memory_only_and_rechecks_on_refresh_and_denial(host):
    root, env = host
    env["FIXTURE"] = "403"
    fields = ("bsf_schema", dict(command="schema fields", args=["Account"]))
    refresh = ("bsf_schema", dict(command="schema fields", args=["Account", "--refresh"]))
    _, results = mcp(host, [fields, fields, refresh, ("bsf_ctx", dict(command="ctx")), fields])
    assert results[0] == results[1] == results[2] == results[4]
    assert json.loads(results[3])["error"]["code"] == "E_ACCESS"
    assert not (root / "cache/bloodforce/verified").exists()
    cold = ["identity", "GET /services/oauth2/userinfo", "GET sobjects/Account/describe"]
    assert (root / "requests").read_text().splitlines() == cold * 2 + ["GET limits"] + cold[:2]


def test_optional_userinfo_denial_evicts_even_when_describe_succeeds(host):
    root, env = host
    invoke(host, "ctx")
    env["FIXTURE"] = "no-scope"
    invoke(host, "schema", "fields", "Account")
    invoke(host, "ctx")
    assert (root / "requests").read_text().splitlines().count("identity") == 2


def test_cached_sandbox_never_authorizes_a_write(host):
    root, env = host
    assert invoke(host, "ctx")["org"]["tier"] == "sandbox"
    env["FIXTURE"] = "production"
    command = ("data", "delete", "Account", RECORD)
    assert invoke(host, *command, status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    assert invoke(host, "ctx")["org"]["tier"] == "production"
    env["BSF_PROD_WRITES"] = "allow:" + ORG
    (root / "bloodforce.toml").write_text(LENS + f'[orgs."{ORG}"]\nread_only=true\n')
    assert invoke(host, *command, status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    assert "DELETE" not in (root / "requests").read_text()


def test_crud_and_ambiguous_send(host):
    root, env = host
    assert invoke(host, "data", "get", "Account", RECORD)["data"] == {"Id": RECORD, "Name": "one"}
    for op, args in [("create", []), ("update", [RECORD]), ("upsert", ["Key__c", "abc"])]:
        assert invoke(host, "data", op, "Account", *args, "--stdin", stdin='{"Name":"one"}')["data"]["success"]
    invoke(host, "data", "delete", "Account", RECORD)
    (root / "batch").write_text('{"Name":"one"}\n{"Name":"two"}\n')
    error = invoke(host, "data", "create", "Account", "--file", "batch", status=8)["error"]
    assert error["code"] == "PARTIAL_FAILURE" and not error["details"][1]["success"]
    assert "do not reflect" not in str(error)
    env["FIXTURE"] = "drop"
    error = invoke(host, "data", "create", "Account", "--stdin", stdin='{"Name":"private"}', status=77)["error"]
    assert error["code"] == "OUTCOME_UNKNOWN" and not error["retryable"]
    intent = root / "cache/bloodforce/intents" / (error["details"]["intentId"] + ".json")
    assert "private" not in intent.read_text() and json.loads(intent.read_text())["org_id"] == ORG
    assert (root / "requests").read_text().count("POST sobjects/Account") == 2


def test_tooling_and_apex(host):
    root, env = host
    xml = "objects/Account/fields/Example__c.field-meta.xml"
    error = invoke(host, "code", "push", xml, status=10)["error"]
    assert error["code"] == "HANDOFF_TO_SF"
    assert error["next"] == [f"sf project deploy start --source-dir {xml}"]
    assert not (root / "requests").exists()
    invoke(host, "code", "check", "Demo.cls")
    env["FIXTURE"] = "compile"
    span = invoke(host, "code", "push", "Demo.cls", status=8)["error"]["span"]
    assert span == dict(file="Demo.cls", line=2, col=3)
    trace = (root / "requests").read_text()
    assert "check=True" in trace and "check=False" in trace
    data = invoke(host, "apex", "run", "--rollback", "--stdin", stdin="System.debug('done');")["data"]
    assert "USER_DEBUG" in data["log"] and "NOISE" not in data["log"]
    assert invoke(host, "apex", "test", "--tests", "Demo", status=8)["error"]["span"]["line"] == 8
    assert invoke(host, "apex", "logs")["data"][0]["id"] == LOG
    assert "USER_DEBUG" in invoke(host, "apex", "log", LOG)["data"]["slice"]


def test_production_and_lens_veto(host):
    root, env = host
    for tier in ("unknown", "production"):
        env["FIXTURE"] = tier
        for command in [("code", "push", "Demo.cls"), ("apex", "run", "--rollback", "--stdin"),
                        ("data", "delete", "Account", RECORD)]:
            assert invoke(host, *command, status=4)["error"]["code"] == "E_PROD_WRITE_BLOCKED"
    assert set((root / "requests").read_text().splitlines()) == {"identity"}
    env["BSF_PROD_WRITES"] = "allow:" + ORG
    invoke(host, "data", "delete", "Account", RECORD)
    policy = f'[orgs."{ORG}"]\nallow_anonymous_apex=false\n'
    (root / "bloodforce.toml").write_text(LENS + policy)
    invoke(host, "apex", "run", "--stdin", stdin="System.debug(1);", status=4)
    (root / "bloodforce.toml").write_text(LENS + policy + "read_only=true\n")
    (root / "other.toml").write_text("schema_version=1")
    invoke(host, "data", "delete", "Account", RECORD, "--config", "other.toml", status=4)
    assert (root / "requests").read_text().count("DELETE") == 1


def test_wire_budget_fixtures_match_executable(host):
    from invariants.test_bsf_budget import GOLDEN

    tools, responses = mcp(host, [
        ("bsf_ctx", {"command": "ctx"}),
        ("bsf_query", {"command": "q", "input": "SELECT Id,Name FROM Account"}),
    ])
    actual = [tools, *map(json.loads, responses)]
    assert json.dumps(actual, separators=(",", ":")) + "\n" == GOLDEN.read_text()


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
    assert (root / "requests").read_text().splitlines().count("sf") == 1
    for i, (_, params) in enumerate(calls):
        args = params["command"].split() + params.get("args", [])
        if "input" in params:
            args.append("--stdin")
        response = invoke(host, *args, stdin=params.get("input", ""), status=4 if i in (2, 3, 5) else 0)
        assert result[i] == json.dumps(response, separators=(",", ":"))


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
    cache = root / "cache/bloodforce/cache.db"
    with sqlite3.connect(f"{cache.as_uri()}?mode=ro", uri=True) as db:
        assert db.execute("pragma journal_mode").fetchone() == ("wal",)
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from schema_v1").fetchone() == (1,)
