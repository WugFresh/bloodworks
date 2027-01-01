"""Exercise the installed executable, not a test-only bypass of the firewall."""

import concurrent.futures
import json
import os
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys

import pytest

from bsf_fixture import LOG, ORG, ORIGIN, RECORD

BSF = Path(os.environ.get("BSF_BIN", "./bsf")).resolve()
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


def invoke(host, *args, stdin="", status=0):
    cwd, env = host
    run = subprocess.run([BSF, *args], cwd=cwd, env=env, input=stdin, text=True,
                         capture_output=True, timeout=45)
    assert "synthetic-" not in run.stdout + run.stderr
    assert not run.stderr and run.returncode == status, (args, run.returncode, run.stdout, run.stderr)
    assert len(run.stdout.splitlines()) == 1 or "--json" in args
    obj = json.loads(run.stdout)
    assert obj["ok"] == (status == 0) and obj["v"] == "bsf/1"
    return obj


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
    assert "GET queryAll" in (root / "requests").read_text()
    assert invoke(host, "doctor")["data"]["cache"] == "wal"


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
               PYTHONPATH=os.getenv("PYTHONPATH", ""))
    (root / "runtime").mkdir(mode=0o700)
    # Use an isolated Secret Service and HOME, never the user's desktop bus.
    subprocess.run(["dbus-run-session", "--", sys.executable, str(Path(__file__).resolve()), str(BSF)],
                   cwd=root, env=env, timeout=120, check=True)
    assert not (root / ".sf").exists() and not (root / ".sfdx").exists()
    with sqlite3.connect(root / "cache/bloodforce/cache.db") as db:
        assert db.execute("pragma integrity_check").fetchone() == ("ok",)
        assert db.execute("select count(*) from schema_v1").fetchone() == (1,)


if __name__ == "__main__":
    BSF = Path(sys.argv[1])
    home = Path.cwd()
    local = (home, os.environ.copy())
    subprocess.run(["gnome-keyring-daemon", "--unlock", "--components=secrets"],
                   input=b"temporary", check=True, stdout=subprocess.DEVNULL)
    with concurrent.futures.ThreadPoolExecutor(max_workers=32) as pool:
        futures = [pool.submit(invoke, local, "schema", "fields", "Account") for _ in range(32)]
        results = [f.result() for f in futures]
        assert all(result == results[0] for result in results)
        assert (home / "requests").read_text().splitlines().count("sf") == 1
        # All initial sessions now receive 401. Exactly one process may
        # refresh, even if others have already read the rejected generation.
        local[1]["FIXTURE"] = "renew"
        futures = [pool.submit(invoke, local, "ctx") for _ in range(32)]
        assert all(f.result()["org"]["id"] == ORG for f in futures)
        del local[1]["FIXTURE"]
    events = (home / "requests").read_text().splitlines()
    assert "expired" in events and events.count("sf") == 2
    subprocess.run(["openssl", "genpkey", "-algorithm", "RSA", "-out", "key.pem"],
                   stderr=subprocess.DEVNULL, check=True)
    subprocess.run(["openssl", "pkcs8", "-topk8", "-nocrypt", "-in", "key.pem",
                    "-outform", "DER", "-out", "key.der"], check=True)
    login = ["org", "login", "jwt", "--username", "demo@example.test", "--client-id", "example",
             "--instance-url", "https://test.salesforce.com", "--alias", "jwt", "--jwt-key-file", "key.der"]
    (home / "key.der").chmod(0o644)
    assert invoke(local, *login, status=3)["error"]["code"] == "E_JWT_KEY"
    (home / "key.der").chmod(0o600)
    invoke(local, *login)
    invoke(local, "ctx", "--target-org", "jwt")
    assert (home / "requests").read_text().splitlines().count("sf") == 2
