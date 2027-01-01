"""One task definition per workflow, including the exact jq text charged to the agent."""

import json
import os
from pathlib import Path

from fixtures import APEX, IDENTITY, ORG, ROWS, SIGNALS, SINGLE, SOQL, SOURCE, describe

SF_VERSION = "2.162.7"
CLS = "force-app/main/default/classes/Bench.cls"
SCHEMA = ["Account", "--match", "Metric_01"]
COMMANDS = {
    "ctx": ("ctx", "ctx", []),
    "schema": ("schema", "schema fields", SCHEMA),
    "query": ("query", "q", ["--limit", "200"]),
    "code": ("code", "code check", [CLS]),
    "apex": ("apex", "apex run", ["--rollback"]),
    "data": ("data", "data get", ["Account", SINGLE["Id"]]),
}
SF = {
    "ctx": [
        (["data", "query", "-q", "SELECT Id,IsSandbox FROM Organization LIMIT 1"],
         ".result.records[0]|[.Id,.IsSandbox]"),
        (["limits", "api", "display"], '.result[]|select(.name=="DailyApiRequests")|.remaining'),
    ],
    "schema": [(["sobject", "describe", "-s", "Account"],
                '[.result.fields[]|select(.name|startswith("Metric_01"))|[.name,.type]]')],
    "query": [(["data", "query", "-q", SOQL],
               "[.result.records[]|[.Id,.Name,[.Contacts.records[].Id]]]")],
    "code": [(["project", "deploy", "start", "--dry-run", "--source-dir", CLS, "--test-level", "NoTestRun"],
              ".result|[.checkOnly,.success,.status]")],
    "apex": [(["apex", "run", "--file", "rollback.apex"],
              r'.result|[.success,(.logs|split("\n")[]|select(test("USER_DEBUG|EXCEPTION_THROWN|LIMIT_USAGE_FOR_NS|Number of SOQL queries")))]')],
    "data": [(["data", "get", "record", "-s", "Account", "-i", SINGLE["Id"]], ".result|[.Id,.Name]")],
}


def setup(root, port):
    path = root / CLS
    path.parent.mkdir(parents=True)
    path.write_text(SOURCE)
    path.with_suffix(".cls-meta.xml").write_text(
        '<ApexClass xmlns="http://soap.sforce.com/2006/04/metadata">'
        '<apiVersion>63.0</apiVersion><status>Active</status></ApexClass>')
    (root / "sfdx-project.json").write_text(json.dumps(dict(
        # Project metadata only: sf rejects a loopback OAuth login URL. No login occurs.
        sfdcLoginUrl="https://bench.sandbox.my.salesforce.com",
        packageDirectories=[dict(path="force-app", default=True)], sourceApiVersion="63.0", namespace="")))
    (root / "bloodforce.toml").write_text(
        'schema_version = 1\n[objects.Account]\ndefault_fields = ["Id","Name"]\nhidden_fields = ["Deprecated_*"]\n')
    (root / "rollback.apex").write_text(
        "Savepoint sp = Database.setSavepoint();\ntry {\n" + APEX + "\n} finally { Database.rollback(sp); }")
    (root / "snippet.apex").write_text(APEX)
    fake = ORG[:15] + "!" + "synthetic"
    session = root / "session"
    session.write_text(fake)
    session.chmod(0o600)
    base = {k: os.environ[k] for k in ("PATH", "SystemRoot", "COMSPEC") if k in os.environ}
    base.update(HOME=str(root), USERPROFILE=str(root), XDG_CACHE_HOME=str(root / "cache"),
                XDG_CONFIG_HOME=str(root / "config"), XDG_DATA_HOME=str(root / "data"),
                TEMP=str(root), TMP=str(root), CI="true")
    guard = Path(__file__).resolve().with_name("loopback.cjs")
    sf = dict(base, SF_TARGET_ORG=fake, SF_ACCESS_TOKEN=fake, SF_ORG_INSTANCE_URL=f"http://127.0.0.1:{port}",
              SF_ORG_METADATA_REST_DEPLOY="false",
              SF_ORG_API_VERSION="63.0", SF_DISABLE_TELEMETRY="true", SF_AUTOUPDATE_DISABLE="true",
              SF_DISABLE_AUTOUPDATE="true", SF_DISABLE_LOG_FILE="true", SF_USE_PROGRESS_BAR="false",
              BENCH_PORT=str(port), NODE_OPTIONS=f'--require="{guard.as_posix()}"')
    bsf = dict(base, BSF_ACCESS_TOKEN_FILE=str(session), BSF_INSTANCE_URL="https://bench.sandbox.my.salesforce.com")
    return sf, bsf


def tool(task):
    name, command, args = COMMANDS[task]
    params = dict(command=command, args=args)
    if task in ("apex", "query"):
        params["input"] = APEX if task == "apex" else SOQL
    return dict(name="bsf_" + name, arguments=params)


def cli(task):
    _, command, args = COMMANDS[task]
    extra = {"apex": ["--file", "snippet.apex"], "query": [SOQL]}
    return command.split() + args + extra.get(task, [])


def tuples(rows):
    return [[r["Id"], r["Name"], [child["Id"] for child in r["Contacts"]["records"]]] for r in rows]


def native_query(data):
    # Compare every ordered parent/name/child tuple to EXPECTED from the
    # original REST fixtures. A raw child wrapper is not a native result.
    cols = data["cols"]
    if sorted(cols) != ["Contacts", "Id", "Name"]:
        raise ValueError("Unexpected native query columns")
    result = []
    for row in data["rows"]:
        record = dict(zip(cols, row, strict=True))
        children = record["Contacts"]
        if not isinstance(children, list) or any(
                not isinstance(child, dict) or child.keys() != {"Id"} for child in children):
            raise ValueError("Expected projected child records")
        result.append([record["Id"], record["Name"], [child["Id"] for child in children]])
    return result


def fields(data):
    return [[f["name"], f["type"]] for f in data["fields"] if f["name"].startswith("Metric_01")]


EXPECTED = {
    "ctx": [[IDENTITY["Id"], True], 14991],
    "schema": fields(describe("Account")),
    "query": tuples(ROWS),
    "code": [True, True, "Succeeded"],
    "apex": [True, *SIGNALS],
    "data": [SINGLE["Id"], SINGLE["Name"]],
}


def answer(task, arm, outputs):
    docs = [json.loads(s) for s in outputs]
    if arm == "jq":
        if task == "ctx":
            return docs
        result = docs[0]
        if task == "apex":
            return [result[0], *signals("\n".join(result[1:]))]
        return result
    if arm == "sf":
        if any(doc["status"] != 0 for doc in docs):
            raise ValueError("Unsuccessful sf command")
        data = docs[0]["result"]
        if task == "ctx":
            org = data["records"][0]
            remaining = next(v["remaining"] for v in docs[1]["result"] if v["name"] == "DailyApiRequests")
            return [[org["Id"], org["IsSandbox"]], remaining]
        if task == "schema":
            return fields(data)
        if task == "query":
            return tuples(data["records"])
        if task == "code":
            return [data["checkOnly"], data["success"], data["status"]]
        if task == "apex":
            return [data["success"], *signals(data["logs"])]
    else:
        doc = docs[0]
        if not doc["ok"] or doc["v"] != "bsf/1" or doc["org"]["id"] != ORG or doc["meta"]["truncated"]:
            raise ValueError("Unsuccessful, truncated or wrong-org bsf response")
        data = doc["data"]
        if task == "ctx":
            return [[doc["org"]["id"], doc["org"]["tier"] == "sandbox"], data["dailyApiRemaining"]]
        if task == "schema":
            return data["rows"]
        if task == "query":
            if doc["meta"]["truncatedSubqueries"]:
                raise ValueError("Missing child rows")
            return native_query(data)
        if task == "code":
            return [not data.get("cleanupError"), data["state"] == "Completed", "Succeeded"]
        if task == "apex":
            return [data["state"] == "Completed", *signals(data["log"])]
    return [data["Id"], data["Name"]]


COMPACT_SIGNALS = {
    "USER_DEBUG|[2]|DEBUG|value=42": "[L2] value=42",
}


def signals(log):
    return [
        line
        for line in SIGNALS
        if line in log or COMPACT_SIGNALS.get(line, line) in log
    ]
