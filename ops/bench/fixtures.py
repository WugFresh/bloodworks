"""Original synthetic data only. No proxy, upstream URL or credential parameters."""

import asyncio
import json
import re
import threading
from contextlib import contextmanager
from urllib.parse import parse_qs, urlsplit

import tiktoken

ORG = "00D000000000001AAA"
USER = "005000000000001AAA"
LOG = "07L000000000001AAA"
CLASS = "01p000000000001AAA"
DEPLOY = "0Af000000000001AAA"
BASE = "/services/data/v63.0"
IDENTITY = dict(Id=ORG, IsSandbox=True, OrganizationType="Developer Edition")
LIMITS = {"DailyApiRequests": dict(Max=15000, Remaining=14991)}
SOQL = "SELECT Id,Name,(SELECT Id FROM Contacts) FROM Account ORDER BY Id LIMIT 200"
SOURCE = "public class Bench { public static Integer value() { return 42; } }"
APEX = "System.debug('value=42');"
SIGNALS = ["USER_DEBUG|[2]|DEBUG|value=42", "EXCEPTION_THROWN|[3]|HandledException",
           "LIMIT_USAGE_FOR_NS|(default)|", "Number of SOQL queries: 1 out of 100"]


def tokens(text):
    return len(tiktoken.get_encoding("o200k_base").encode_ordinary(text))


def describe(name):
    fields = []
    for i in range(500):
        prefix = "Deprecated_" if i >= 400 else "Metric_"
        field = {0: "Id", 1: "Name", 2: "OwnerId"}.get(i, f"{prefix}{i:03d}__c")
        kind = {0: "id", 1: "string", 2: "reference"}.get(i, "picklist" if i % 5 == 0 else "string")
        choices = [dict(label=v, value=v, active=True, defaultValue=False)
                   for v in ("Draft", "Open", "Closed")] if kind == "picklist" else []
        fields.append(dict(name=field, label=field.replace("_", " "), type=kind,
                           length=18 if i in (0, 2) else 80, calculated=False, custom=i >= 3,
                           createable=i != 0, updateable=i != 0, nillable=i >= 3,
                           filterable=True, sortable=True, unique=i == 0, picklistValues=choices,
                           relationshipName="Owner" if i == 2 else None,
                           referenceTo=["User"] if i == 2 else []))
    children = [dict(relationshipName="Contacts", childSObject="Contact", field="AccountId")]
    return dict(name=name, fields=fields, queryable=True, childRelationships=children)


def record(i):
    rid = f"001{i:012d}AAA"
    child = f"003{i:012d}AAA"
    return dict(attributes=dict(type="Account", url=f"{BASE}/sobjects/Account/{rid}"),
                Id=rid, Name=f"Sample {i:03d}", Contacts=dict(totalSize=1, done=True, records=[
                    dict(attributes=dict(type="Contact", url=f"{BASE}/sobjects/Contact/{child}"), Id=child)]))


ROWS = [record(i) for i in range(1, 201)]
SINGLE = {k: v for k, v in ROWS[0].items() if k != "Contacts"}


def page(rows):
    return dict(done=True, totalSize=len(rows), records=rows)


def log_template():
    stamp = "12:00:00.123 (123456)"
    noise = (f"{stamp}|CODE_UNIT_STARTED|[EXTERNAL]|Bench.value\n"
             f"{stamp}|HEAP_ALLOCATE|[1]|Bytes:16\n"
             f"{stamp}|STATEMENT_EXECUTE|[1]\n")
    body = (noise * 90 + f"{stamp}|{SIGNALS[0]}\n{stamp}|{SIGNALS[1]}\n"
            + noise * 90 + f"{stamp}|{SIGNALS[2]}\n  {SIGNALS[3]}\n")
    while tokens(body + noise) < 14950:
        body += noise
    # A varying correlation line is mandatory for bsf. Compensate in the
    # final noise line, keeping the complete wire log exactly 15,000 tokens.
    body += stamp + "|HEAP_ALLOCATE|[1]|"
    spare = 15000 - tokens(body)

    def render(marker=""):
        lead = f"{stamp}|USER_DEBUG|[1]|ERROR|{marker}\n" if marker else ""
        return lead + body + " x" * (spare - tokens(lead))

    if any(tokens(render(key)) != 15000 for key in ("", "bsf_" + "a" * 24)):
        raise ValueError("Incorrect log size")
    return render


class Fixture:
    def __init__(self):
        self.events = []
        self.connections = 0
        self.marker = ""
        self.log = log_template()
        self.static = {
            "limits": LIMITS,
            "/services/data": [dict(label="Spring '25", version="63.0", url=BASE)],
            "/services/oauth2/userinfo": dict(organization_id=ORG, user_id=USER),
            "sobjects": dict(sobjects=[dict(name=n, queryable=True) for n in ("Account", "Bench__c")]),
            "sobjects/Account/describe": describe("Account"),
            "sobjects/Bench__c/describe": describe("Bench__c"),
            "sobjects/Account/" + SINGLE["Id"]: SINGLE,
            "query/bench-100": dict(page(ROWS[100:]), totalSize=200),
            "first": dict(page(ROWS[:100]), done=False, totalSize=200, nextRecordsUrl=BASE + "/query/bench-100"),
        }
        self.static = {k: json.dumps(v, separators=(",", ":")).encode() for k, v in self.static.items()}

    def reply(self, method, target, body):
        url = urlsplit(target)
        path = url.path.removeprefix(BASE + "/").rstrip("/")
        params = parse_qs(url.query)
        q = params.get("q", [""])[0]
        if path == "query" and "FROM Organization" in q:
            path = "identity"
        self.events.append((method, path))
        if method == "GET":
            if path in self.static:
                return 200, self.static[path]
            if path == "tooling/sobjects/SourceMember/describe":
                # An org without source tracking. sf checks this exact message.
                return 404, [dict(errorCode="NOT_FOUND", message="The requested resource does not exist")]
            if path == "identity":
                return 200, page([IDENTITY])
            if path == "query" and q == SOQL:
                return 200, self.static["first"]
            if path == "tooling/query":
                if "FROM ApexLog" in q:
                    return 200, page([dict(Id=LOG)])
                if "FROM ApexClass" in q and "Bench" in q:
                    return 200, page([dict(Id=CLASS)])
            if path == "tooling/sobjects/ContainerAsyncRequest/1dr000000000001AAA":
                return 200, dict(State="Completed")
            if path == "tooling/executeAnonymous":
                source = params["anonymousBody"][0]
                self.require_rollback(source)
                self.marker = re.search(r"bsf_[0-9a-f]{24}", source)[0]
                return 200, dict(success=True, compiled=True)
            if path == f"tooling/sobjects/ApexLog/{LOG}/Body":
                return 200, self.log(self.marker)
        if method == "POST" and path.startswith("tooling/sobjects/"):
            kind = path.split("/")[-1]
            data = json.loads(body)
            if kind == "ApexClassMember" and (data["Body"].strip() != SOURCE or data["ContentEntityId"] != CLASS):
                raise ValueError("Unexpected edit")
            if kind == "ContainerAsyncRequest" and data["IsCheckOnly"] is not True:
                raise ValueError("Not a check")
            prefix = {"MetadataContainer": "1dc", "ApexClassMember": "1dm", "ContainerAsyncRequest": "1dr"}[kind]
            return 201, dict(id=prefix + "000000000001AAA", success=True, errors=[])
        if method == "DELETE" and path == "tooling/sobjects/MetadataContainer/1dc000000000001AAA":
            return 204, b""
        if method == "POST" and path.startswith("/services/Soap/s/"):
            self.require_rollback(body.decode())
            return 200, soap("executeAnonymous", "<compiled>true</compiled><success>true</success>", self.log())
        if method == "POST" and path.startswith("/services/Soap/m/"):
            if b"checkDeployStatus" in body:
                return 200, soap("checkDeployStatus", f"<id>{DEPLOY}</id><done>true</done>"
                                 "<checkOnly>true</checkOnly><success>true</success><status>Succeeded</status>"
                                 "<numberComponentsDeployed>1</numberComponentsDeployed><numberComponentsTotal>1</numberComponentsTotal>"
                                 "<details><componentSuccesses><componentType>ApexClass</componentType>"
                                 "<fullName>Bench</fullName><success>true</success><changed>true</changed>"
                                 "<fileName>classes/Bench.cls</fileName></componentSuccesses></details>")
            if b"checkOnly>true" in body:
                return 200, soap("deploy", f"<id>{DEPLOY}</id><done>false</done><state>Queued</state>")
        raise ValueError(f"Unsupported request: {method} {path}")

    @staticmethod
    def require_rollback(source):
        if not all(part in source for part in ("Database.setSavepoint()", "Database.rollback(", "value=42")):
            raise ValueError("Rollback or source missing")

    async def handle(self, reader, writer):
        counted = False
        try:
            while line := await reader.readline():
                # Some VM hosts probe listening ports with HEAD / and TLS.
                # Neither is fixture traffic. Count only actual client sockets.
                if line.startswith((b"HEAD / HTTP/", b"\x16\x03")):
                    return
                method, target, _ = line.decode().split()
                if not counted:
                    self.connections += 1
                    counted = True
                headers = {}
                while (line := await reader.readline()) != b"\r\n":
                    key, value = line.decode().split(":", 1)
                    headers[key.lower()] = value.strip()
                body = await reader.readexactly(int(headers.get("content-length", 0)))
                try:
                    status, result = self.reply(method, target, body)
                except (ValueError, KeyError, TypeError):
                    self.events.append(("error", urlsplit(target).path))
                    status, result = 400, [{"errorCode": "FIXTURE_MISMATCH", "message": "Unmatched request"}]
                mime = "application/json"
                if isinstance(result, str):
                    mime = "text/xml" if result.startswith("<") else "text/plain"
                    result = result.encode()
                elif not isinstance(result, bytes):
                    result = json.dumps(result).encode()
                writer.write((f"HTTP/1.1 {status} OK\r\nContent-Type: {mime}; charset=utf-8\r\n"
                              f"Content-Length: {len(result)}\r\n\r\n").encode() + result)
                await writer.drain()
                if headers.get("connection", "").lower() == "close":
                    break
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            writer.close()


def soap(op, result, log=""):
    ns = "http://soap.sforce.com/2006/08/apex" if log else "http://soap.sforce.com/2006/04/metadata"
    header = f'<DebuggingInfo xmlns="{ns}"><debugLog>{log}</debugLog></DebuggingInfo>' if log else ""
    return ('<soapenv:Envelope xmlns:soapenv="http://schemas.xmlsoap.org/soap/envelope/">'
            f'<soapenv:Header>{header}</soapenv:Header><soapenv:Body><{op}Response xmlns="{ns}">'
            f'<result>{result}</result></{op}Response></soapenv:Body></soapenv:Envelope>')


@contextmanager
def serve():
    host = Fixture()
    loop = asyncio.new_event_loop()
    server = loop.run_until_complete(asyncio.start_server(host.handle, "127.0.0.1", 0))
    thread = threading.Thread(target=loop.run_forever, daemon=True)
    thread.start()
    try:
        yield host, server.sockets[0].getsockname()[1]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        thread.join()
        server.close()
        loop.run_until_complete(server.wait_closed())
        loop.close()
