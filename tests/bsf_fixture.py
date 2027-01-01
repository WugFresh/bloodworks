#!/usr/bin/env python3
"""Synthetic sf and curl executables. No network, system orgs or auth files."""

import base64
import json
import os
from pathlib import Path
import re
import sys
from urllib.parse import parse_qs, unquote, urlsplit

ORG = "00D000000000001AAA"
USER = "005000000000001AAA"
RECORD = "001000000000001AAA"
LOG = "07L000000000001AAA"
ORIGIN = "https://unit.sandbox.my.salesforce.com"


def respond(body, status=200):
    payload = body if isinstance(body, str) else json.dumps(body)
    sys.stdout.buffer.write(payload.encode("utf-8") + f"\n{status}".encode("ascii"))
    sys.stdout.buffer.flush()
    sys.exit()


def trace(event):
    with Path("requests").open("a", encoding="utf-8") as out:
        print(event, file=out)


def main():
    mode = os.getenv("FIXTURE", "sandbox")
    role = os.getenv("BSF_ROLE") or Path(sys.argv[0]).stem.lower()
    if role == "sf":
        if sys.argv[1:4] == ["org", "login", "web"]:
            trace("sf_login:" + " ".join(sys.argv[4:]))
            sys.exit(0)
        if sys.argv[1:3] == ["org", "logout"]:
            trace("sf_logout:" + " ".join(sys.argv[3:]))
            sys.exit(0)
        if mode == "unauth":
            trace("sf")
            print(json.dumps(dict(status=1, name="NoOrgFound", message="No authorization information found")))
            sys.exit(1)
        if sys.argv[1:4] == ["org", "auth", "show-access-token"]:
            assert mode in ("masked", "missing", "invalid", "failed")
            assert sys.argv[4:] == ["--target-org", "example@unit.test", "--json"]
            trace("auth")
            value = "***" if mode == "invalid" else "synthetic-only"
            print(json.dumps(dict(status=0, result=dict(accessToken=value), warnings=["synthetic-warning"])))
            sys.exit(1 if mode == "failed" else 0)
        trace("sf")
        org = dict(alias="dev", orgId=ORG, id=ORG, instanceUrl=ORIGIN, apiVersion="63.0",
                   username="example@unit.test", accessToken="synthetic-only")
        if mode == "renew":
            org["accessToken"] = "synthetic-renewed"
        if mode in ("masked", "invalid", "failed"):
            org["accessToken"] = "[REDACTED] Use 'sf org auth show-access-token' to view"
        if mode == "missing":
            del org["accessToken"]
        if sys.argv[1:3] == ["org", "list"]:
            org = {"nonScratchOrgs": [org]}
        else:
            assert sys.argv[1:] in (["org", "display", "--target-org", "dev", "--verbose", "--json"],
                                    ["org", "display", "--verbose", "--json"])
        print(json.dumps(dict(status=0, result=org)))
        return

    assert sys.argv[-2:] == ["--config", "-"] and sys.argv[1] == "-q"
    assert "synthetic-only" not in str(sys.argv)
    headers = []
    cfg = {}
    for line in sys.stdin:
        k, v = line.split(" = ", 1)
        parsed = json.loads(v)
        if k == "header":
            headers.append(parsed)
        cfg[k] = parsed
    url = urlsplit(cfg["url"])
    assert url.scheme == "https"
    if url.path == "/services/oauth2/token":
        assert url.netloc == "test.salesforce.com"
        assert cfg["header"] == "Content-Type: application/x-www-form-urlencoded"
        fields = parse_qs(cfg["data-raw"])
        assert fields["grant_type"] == ["urn:ietf:params:oauth:grant-type:jwt-bearer"]
        header, claims, _ = fields["assertion"][0].split(".")
        assert json.loads(base64.urlsafe_b64decode(header + "=="))["alg"] == "RS256"
        assert json.loads(base64.urlsafe_b64decode(claims + "=="))["aud"] == "https://test.salesforce.com"
        trace("login")
        respond(dict(instance_url=ORIGIN, access_token="synthetic-only"))
    assert url.netloc == urlsplit(os.getenv("BSF_INSTANCE_URL", ORIGIN)).netloc
    assert "Sforce-Call-Options: client=bloodforce/0.2.0" in headers
    if mode == "renew":
        if cfg["header"] == "Authorization: Bearer synthetic-only":
            trace("expired")
            respond({}, 401)
        assert cfg["header"] == "Authorization: Bearer synthetic-renewed"
    else:
        token = "synthetic-rotated" if mode == "rotated" else "synthetic-only"
        assert cfg["header"] == "Authorization: Bearer " + token
    path = url.path.removeprefix("/services/data/v" + os.getenv("BSF_API_VERSION", "63.0") + "/").rstrip("/")
    method = cfg["request"]
    text = unquote(url.query)
    if mode == "expired" and not Path("expired").exists():
        Path("expired").touch()
        trace("expired")
        respond({}, 401)
    if "FROM Organization LIMIT" in text:
        trace("identity")
        org = {"Id": ORG}
        if mode != "unknown":
            is_prod = mode in ("production", "dml-prod-validation", "de-validation")
            org["IsSandbox"] = not is_prod
            if mode == "dml-prod-validation":
                org["OrganizationType"] = "Enterprise Edition"
            elif mode == "de-validation":
                org["OrganizationType"] = "Developer Edition"
        respond({"records": [org]})
    trace(f"{method} {path}")
    if path == "/services/oauth2/userinfo":
        if mode == "no-scope":
            respond({}, 403)
        respond(dict(organization_id=ORG, user_id=os.getenv("PRINCIPAL", USER)))
    if path == "limits":
        if mode == "server-500":
            respond([{"errorCode": "UNKNOWN_EXCEPTION", "message": "Server fault"}], 500)
        if mode in ("401", "403", "quota") and not Path("denied").exists():
            Path("denied").touch()
            if mode == "quota":
                respond({"errorCode": "REQUEST_LIMIT_EXCEEDED"}, 403)
            respond({}, int(mode))
        respond({"DailyApiRequests": {"Max": 15000, "Remaining": 14991}})
    if path == "sobjects":
        respond({"sobjects": [dict(name="Account", queryable=True)]})
    if path == "sobjects/Account/describe":
        fields = [
            dict(name="Id", type="id"), dict(name="Name", type="string"),
            dict(name="Legacy__c", type="string"),
            dict(name="OwnerId", type="reference", referenceTo=["User"], relationshipName="Owner"),
        ]
        if mode == "schema-evolved":
            fields.append(dict(name="FreshField__c", type="string"))
        respond(dict(name="Account", fields=fields))
    if path in ("query", "queryAll"):
        assert text.startswith("q=SELECT ")
        assert "Sforce-Query-Options: batchSize=200" in headers
        rows = [dict(Id=RECORD, Name=name, attributes={"url": "unused"}) for name in ("one", "two")]
        if "FreshField__c" in text:
            rows = [dict(Id=RECORD, FreshField__c="fresh", attributes={"url": "unused"}) for _ in range(2)]
        if "Opportunities" in text:
            for idx, r in enumerate(rows, start=1):
                r["Opportunities"] = dict(totalSize=1, done=True, records=[
                    dict(Id=f"00600000000000{idx}AAA", attributes={"url": "unused"})
                ])
        if "Contacts" in text:
            rows[0]["Contacts"] = dict(totalSize=2, done=False, nextRecordsUrl="/services/data/v63.0/query/kids",
                                       records=[dict(Id="c1", attributes={"url": "unused"})])
            rows[1]["Contacts"] = dict(totalSize=1, done=True, records=[
                dict(Id="c2", attributes={}, Owner=dict(Name=None, attributes={"type": "User"}))])
        if "WHERE" in text and "Account" in text and "Name != null" in text:
            assert "WHERE Name != null" in text
        respond(dict(done=True, totalSize=2, records=rows))
    if path == "tooling/query":
        if "FROM ApexLog" in text:
            respond({"records": [dict(Id=LOG, StartTime="now", LogLength=100)]})
        if "FROM ApexTestRunResult" in text:
            if mode == "async-test-queued":
                respond({"records": [{"Status": "Queued", "MethodsFailed": 0}]})
            respond({"records": [{"Status": "Failed", "MethodsFailed": 1}]})
        if "FROM ApexTestResult" in text:
            respond({"records": [{
                "ApexClass": {"Name": "Demo"}, "MethodName": "broken",
                "Message": "Assert failed", "StackTrace": "Class.Demo.broken: line 12, column 5",
            }]})
        if "WHERE Name IN" in text:
            respond({"done": True, "records": [
                {"Id": "01p000000000001AAA", "Name": "Demo"},
                {"Id": "01p000000000002AAA", "Name": "Second"},
            ]})
        respond({"done": True, "records": [{"Id": "01p000000000001AAA"}]})
    if path.endswith("/Body"):
        marker = Path("marker").read_text(encoding="utf-8") if Path("marker").exists() else ""
        respond(f"0|USER_DEBUG|[1]|ERROR|{marker}\n0|NOISE|ignore\n0|USER_DEBUG|[2]|INFO|done\n")
    if path == "tooling/executeAnonymous":
        assert "Database.setSavepoint()" in text and "Database.rollback(" in text
        Path("marker").write_text(re.search(r"bsf_[0-9a-f]+", text)[0], encoding="utf-8")
        respond(dict(success=True, compiled=True))
    if path == "tooling/runTestsSynchronous":
        respond(dict(numFailures=1, failures=[
            dict(name="Demo", methodName="fails", message="expected assertion",
                 stackTrace="Class.Demo.fails: line 8, column 4")]))
    if path == "tooling/runTestsAsynchronous":
        respond('"707000000000001AAA"')
    if path == "tooling/composite/sobjects":
        body = json.loads(cfg["data-raw"])
        assert body["allOrNone"] is True
        respond([dict(id=f"1dm00000000000{i+1}AAA", success=True) for i in range(len(body["records"]))])
    if path.startswith("tooling/sobjects/"):
        if method == "GET":
            if mode == "pending-deploy":
                respond(dict(State="Queued"))
            if mode == "compile":
                respond(dict(State="Failed", DeployDetails=dict(componentFailures=[
                    dict(fileName="Demo.cls", lineNumber=2, columnNumber=3, problem="invalid")])))
            respond(dict(State="Completed"))
        if method == "DELETE":
            respond("", 204)
        if mode == "server-500":
            respond([{"errorCode": "UNKNOWN_EXCEPTION", "message": "Server fault"}], 500)
        kind = path.split("/")[-1]
        if kind == "ContainerAsyncRequest":
            trace("check=" + str(json.loads(cfg["data-raw"])["IsCheckOnly"]))
        prefix = "1dc" if kind == "MetadataContainer" else "1dr"
        respond(dict(id=prefix + "000000000001AAA", success=True), 201)
    if path == "composite/sobjects":
        body = json.loads(cfg["data-raw"])
        assert body["allOrNone"] and len(body["records"]) == 2
        respond([dict(success=True, id=RECORD), dict(success=False, errors=[
            dict(statusCode="INVALID_FIELD", fields=["Name"], message="do not reflect")])])
    if path.startswith("sobjects/Account"):
        if method == "GET":
            respond(dict(Id=RECORD, Name="one", attributes={}, Legacy__c="hidden"))
        if mode == "drop":
            sys.exit(56)
        if mode == "dns-fail":
            sys.exit(6)
        if mode == "server-500":
            respond([{"errorCode": "UNKNOWN_EXCEPTION", "message": "Server fault"}], 500)
        if mode in ("dml-validation", "de-validation"):
            respond([{
                "errorCode": "FIELD_CUSTOM_VALIDATION_EXCEPTION",
                "fields": ["Name"],
                "message": "Account Name must start with ACME",
            }], 400)
        if mode == "dml-prod-validation":
            respond([{
                "errorCode": "FIELD_CUSTOM_VALIDATION_EXCEPTION",
                "fields": ["Name"],
                "message": "Secret internal customer name XYZ",
            }], 400)
        if method == "POST":
            respond(dict(id=RECORD, success=True), 201)
        respond("", 204)
    respond({}, 404)


if __name__ == "__main__":
    main()
