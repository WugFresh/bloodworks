"""Offline guardrails for the measurement contract. No org or installed CLI."""

import http.client
import json
from pathlib import Path
import subprocess
import shutil
import socket

import pytest

import adapter
import startup
from fixtures import BASE, ROWS, SIGNALS, SOQL, describe, log_template, serve, tokens
from run import ARMS, MIX, summarize
from workloads import EXPECTED, ORG, answer, setup


def test_disposable_adapter_only_changes_temporary_copy(tmp_path, monkeypatch):
    transport = Path("pkg/sfdc_core/src/transport.blood")
    original = Path(adapter.__file__).resolve().parents[2] / transport
    before = original.read_bytes()
    calls = []
    monkeypatch.setattr(subprocess, "run", lambda args, **kwargs: calls.append(kwargs["cwd"]))
    adapter.build(tmp_path, 54321)
    assert calls == [tmp_path / "build"]
    changed = (calls[0] / transport).read_text()
    assert changed.count("http://127.0.0.1:54321/services/") == 3
    assert "${session.instance_url}/" not in changed and "${claims.aud}/" not in changed
    assert original.read_bytes() == before
    assert "allow_private_ips: true" in (calls[0] / "apps/bsf/src/main.blood").read_text()
    assert "allow_private_ips: true" not in (original.parents[3] / "apps/bsf/src/main.blood").read_text()


def test_fixture_sizes_and_log_budget():
    for obj in ("Account", "Bench__c"):
        data = describe(obj)
        names = {f["name"] for f in data["fields"]}
        assert len(names) == 500
        assert sum(n.startswith("Deprecated_") for n in names) == 100
        assert any(f["picklistValues"] for f in data["fields"])
        assert any(f["referenceTo"] for f in data["fields"]) and data["childRelationships"]
    log = log_template()
    for marker in ("", "bsf_" + "0123456789abcdef01234567", "bsf_" + "f" * 24):
        output = log(marker)
        assert tokens(output) == 15000
        assert all(signal in output for signal in SIGNALS)
        assert all(event in output for event in ("HEAP_ALLOCATE", "STATEMENT_EXECUTE", "CODE_UNIT_STARTED"))


def test_real_loopback_paging_and_oracle_rejects_lost_children():
    with serve() as (host, port):
        for probe in (b"HEAD / HTTP/1.1\r\n\r\n", b"\x16\x03\n"):
            with socket.create_connection(("127.0.0.1", port), timeout=3) as client:
                client.sendall(probe)
                assert not client.recv(1)
        assert not host.events and host.connections == 0
        conn = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
        try:
            conn.request("GET", BASE + "/query?q=" + SOQL.replace(" ", "+"))
            first = json.load(conn.getresponse())
            assert not first["done"]
            conn.request("GET", first["nextRecordsUrl"])
            second = json.load(conn.getresponse())
            assert second["done"] and first["records"] + second["records"] == ROWS
            assert len(host.events) == 2 and host.connections == 1
            conn.request("GET", "/unknown")
            assert conn.getresponse().status == 400
        finally:
            conn.close()
    rows = first["records"] + second["records"]

    def value():
        return answer("query", "sf", [json.dumps(dict(status=0, result=dict(records=rows)))])

    assert value() == EXPECTED["query"]
    rows[147]["Contacts"]["records"].clear()
    assert value() != EXPECTED["query"]


@pytest.mark.parametrize("arm", ["cli", "mcp"])
def test_native_oracle_checks_every_projected_child(arm):
    rows = [[r["Name"], [{"Id": c["Id"]} for c in r["Contacts"]["records"]], r["Id"]] for r in ROWS]
    doc = dict(v="bsf/1", ok=True, org=dict(id=ORG),
               meta=dict(truncated=False, truncatedSubqueries=False),
               data=dict(cols=["Name", "Contacts", "Id"], rows=rows))

    def value():
        return answer("query", arm, [json.dumps(doc)])

    assert value() == EXPECTED["query"]
    doc["meta"]["truncatedSubqueries"] = True
    with pytest.raises(ValueError, match="Missing child"):
        value()
    doc["meta"]["truncatedSubqueries"] = False
    rows[147][1] = []
    assert value() != EXPECTED["query"]
    rows[147][1] = ROWS[147]["Contacts"]
    with pytest.raises(ValueError, match="projected child"):
        value()


def test_environment_and_socket_fence(tmp_path, monkeypatch):
    for key in ("SF_TARGET_ORG", "SF_ACCESS_TOKEN", "BSF_PROD_WRITES", "NODE_OPTIONS", "HTTPS_PROXY"):
        monkeypatch.setenv(key, "do-not-inherit")
    sf, bsf = setup(tmp_path, 54321)
    assert "do-not-inherit" not in [*sf.values(), *bsf.values()]
    assert sf["SF_ORG_INSTANCE_URL"] == "http://127.0.0.1:54321"
    if shutil.which("node"):
        # Wrong loopback port only: even a broken guard can't contact a real org.
        child = subprocess.run(["node", "-e", "require('net').connect(54320,'127.0.0.1')"],
                               env=sf, capture_output=True)
        assert child.returncode and b"Non-fixture connection blocked" in child.stderr


def test_session_charges_cold_and_discovery_once():
    assert sum(MIX.values()) == 50
    samples = {}
    for arm in ARMS:
        for task in [*MIX, "first", "miss"]:
            ms = {"first": 11, "miss": 5}.get(task, 1)
            samples[arm + "." + task] = [dict(ms=ms, output=10, filter=int(arm == "jq"),
                                                requests=1, connections=int(task == "first"))]
    peaks = {k: [0, 42, 39] for k in samples}
    result = summarize(samples, peaks, 123)["session"]
    assert [result[arm]["p50"] for arm in ARMS] == [50, 50, 64, 64]
    assert [result[arm]["connections"] for arm in ARMS] == [0, 0, 1, 1]
    assert [result[arm]["tokens"] for arm in ARMS] == [500, 550, 500, 623]
    peaks["cli.ctx"] = [0, 0, 0]
    with pytest.raises(ValueError, match="No RSS observation"):
        summarize(samples, peaks, 123)


def test_startup_rejects_failed_runs_and_uses_nearest_rank():
    data = dict(times=list(range(1, 51)), exit_codes=[0] * 50)
    result = startup.summarize(data, 50)
    assert result["median_ms"] == 25500 and result["p95_ms"] == 48000
    data["exit_codes"][4] = 1
    with pytest.raises(startup.BenchmarkError):
        startup.summarize(data, 50)


def test_audit_distinguishes_affected_names_from_advisory_ids():
    counts = dict(info=0, low=0, moderate=2, high=0, critical=0, total=2)
    report = dict(metadata=dict(vulnerabilities=counts), vulnerabilities={
        "a": dict(via=[{"source": 17}]), "b": dict(via=["a", {"source": 17}]),
    })
    result = startup.audit_summary(subprocess.CompletedProcess([], 1, json.dumps(report)))
    assert result["vulnerabilities"] == counts
    assert result["unique_advisories"] == 1
    assert startup.audit_summary(subprocess.CompletedProcess([], 1, '{"error":{}}'))["error"]
