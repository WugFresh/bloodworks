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
OPP_ID = "006000000000001AAA"
REPORT_ID = "00O000000000001AAA"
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


def describe_payload(obj_name, mode):
    if obj_name == "Account":
        fields = [
            dict(name="Id", type="id", createable=False, updateable=False, nillable=False, defaultedOnCreate=True),
            dict(name="Name", type="string", length=255, createable=True, updateable=True, nillable=False, defaultedOnCreate=False),
            dict(name="BillingCity", type="string", length=40, createable=True, updateable=True, nillable=True),
            dict(name="BillingState", type="string", length=80, createable=True, updateable=True, nillable=True),
            dict(name="BillingStreet", type="textarea", length=255, createable=True, updateable=True, nillable=True),
            dict(name="Phone", type="phone", length=40, createable=True, updateable=True, nillable=True),
            dict(name="Site", type="string", length=80, createable=True, updateable=True, nillable=True),
            dict(name="Legacy_Secret__c", type="string", createable=True, updateable=True, nillable=True),
            dict(name="Legacy__c", type="string", createable=True, updateable=True, nillable=True),
            dict(name="OwnerId", type="reference", referenceTo=["User"], relationshipName="Owner", createable=True, updateable=True, nillable=False, defaultedOnCreate=True),
        ]
        if mode == "schema-evolved":
            fields.append(dict(name="FreshField__c", type="string", createable=True, updateable=True, nillable=True))
        return dict(name="Account", label="Account", labelPlural="Accounts", keyPrefix="001", custom=False, fields=fields)

    if obj_name == "Opportunity":
        # validFor Base64: "gAAA" -> bit 0 (Proposal), "QAAA" -> bit 1 (Closed Won)
        return dict(
            name="Opportunity", label="Opportunity", labelPlural="Opportunities", keyPrefix="006", custom=False, layoutable=True,
            recordTypeInfos=[
                dict(recordTypeId="012000000000001AAA", name="Enterprise", developerName="Enterprise", active=True, available=True, defaultRecordTypeMapping=True, master=False),
            ],
            fields=[
                dict(name="Id", type="id", createable=False, updateable=False, nillable=False, defaultedOnCreate=True),
                dict(name="Name", type="string", length=120, createable=True, updateable=True, nillable=False, defaultedOnCreate=False),
                dict(name="AccountId", type="reference", referenceTo=["Account"], relationshipName="Account", createable=True, updateable=True, nillable=True),
                dict(name="StageName", type="picklist", createable=True, updateable=True, nillable=False, defaultedOnCreate=False, restrictedPicklist=True,
                     picklistValues=[dict(value="Proposal", label="Proposal", active=True), dict(value="Closed Won", label="Closed Won", active=True)]),
                dict(name="Loss_Reason__c", type="picklist", controllerName="StageName", createable=True, updateable=True, nillable=True, defaultedOnCreate=False, restrictedPicklist=True,
                     picklistValues=[dict(value="Price", label="Price", active=True, validFor="gAAA"), dict(value="None", label="None", active=True, validFor="QAAA")]),
                dict(name="CloseDate", type="date", createable=True, updateable=True, nillable=False, defaultedOnCreate=False),
                dict(name="Amount", type="currency", createable=True, updateable=True, nillable=True, defaultedOnCreate=False),
                dict(name="IsPrivate", type="boolean", createable=True, updateable=True, nillable=False, defaultedOnCreate=True),
                dict(name="Legacy_Margin__c", type="currency", createable=True, updateable=True, nillable=True),
            ],
        )

    if obj_name == "Task":
        return dict(
            name="Task", label="Task", labelPlural="Tasks", keyPrefix="00T", custom=False,
            fields=[
                dict(name="Id", type="id", createable=False, updateable=False, nillable=False, defaultedOnCreate=True),
                dict(name="Subject", type="combobox", length=255, createable=True, updateable=True, nillable=False, defaultedOnCreate=False),
                dict(name="Status", type="picklist", createable=True, updateable=True, nillable=False, defaultedOnCreate=True,
                     picklistValues=[dict(value="Not Started", active=True), dict(value="Completed", active=True)]),
                dict(name="Priority", type="picklist", createable=True, updateable=True, nillable=False, defaultedOnCreate=True,
                     picklistValues=[dict(value="Normal", active=True), dict(value="High", active=True)]),
                dict(name="IsReminderSet", type="boolean", createable=True, updateable=True, nillable=False, defaultedOnCreate=True),
                dict(name="WhoId", type="reference", referenceTo=["Contact", "Lead"], relationshipName="Who", createable=True, updateable=True, nillable=True),
                dict(name="WhatId", type="reference", referenceTo=["Account", "Opportunity"], relationshipName="What", createable=True, updateable=True, nillable=True),
            ],
        )

    if obj_name == "Custom_Deal__c":
        return dict(
            name="Custom_Deal__c", label="Custom Deal", labelPlural="Custom Deals", keyPrefix="a01", custom=True,
            fields=[
                dict(name="Id", type="id", createable=False, updateable=False, nillable=False, defaultedOnCreate=True),
                dict(name="Name", type="string", length=80, createable=True, updateable=True, nillable=False, defaultedOnCreate=False),
                dict(name="Account__c", type="reference", referenceTo=["Account"], relationshipName="Account__r", relationshipOrder=1, createable=True, updateable=False, nillable=False, defaultedOnCreate=False),
                dict(name="Auto_Flag__c", type="boolean", createable=True, updateable=True, nillable=False, defaultedOnCreate=True),
            ],
        )

    return dict(
        name=obj_name, label=obj_name, labelPlural=obj_name + "s", keyPrefix="a99", custom=obj_name.endswith("__c"),
        fields=[
            dict(name="Id", type="id", createable=False, updateable=False, nillable=False, defaultedOnCreate=True),
            dict(name="Name", type="string", length=80, createable=True, updateable=True, nillable=True, defaultedOnCreate=False),
        ],
    )


def build_report_payload(fmt, all_data=True):
    rows = [
        dict(dataCells=[
            dict(label=f"Acme Enterprise Expansion Deal #{i:02d}", value=f"0060000000000{i:02d}AAA"),
            dict(label="$125,000.00 USD (Corporate)", value=125000.50),
            dict(label="$45,000.00 Hidden Legacy Margin", value=45000.00),
        ])
        for i in range(1, 26)
    ]
    if fmt == "TABULAR":
        return dict(
            allData=all_data,
            reportMetadata=dict(
                id=REPORT_ID, name="Open Deals Tabular", developerName="Open_Deals_Tabular",
                reportFormat="TABULAR", folderId=USER, reportType=dict(type="Opportunities", label="Opportunities"),
                detailColumns=["OPPORTUNITY_NAME", "AMOUNT", "Opportunity.Legacy_Margin__c"],
                aggregates=["s!AMOUNT", "RowCount"], groupingsDown=[], groupingsAcross=[], reportFilters=[],
            ),
            reportExtendedMetadata=dict(
                detailColumnInfo={
                    "OPPORTUNITY_NAME": dict(label="Opportunity Name", dataType="string", entityColumnName="Opportunity.Name"),
                    "AMOUNT": dict(label="Amount", dataType="currency", entityColumnName="Opportunity.Amount"),
                    "Opportunity.Legacy_Margin__c": dict(label="Legacy Margin", dataType="currency", entityColumnName="Opportunity.Legacy_Margin__c"),
                },
                aggregateColumnInfo={"s!AMOUNT": dict(label="Sum of Amount", dataType="currency"), "RowCount": dict(label="Record Count", dataType="int")},
                groupingColumnInfo={},
            ),
            factMap={"T!T": dict(aggregates=[dict(label="$3,125,012.50 USD", value=3125012.50), dict(label="25", value=25)], rows=rows)},
        )
    if fmt == "MATRIX":
        return dict(
            allData=all_data,
            reportMetadata=dict(
                id="00O000000000003AAA", name="Pipeline Matrix", developerName="Pipeline_Matrix",
                reportFormat="MATRIX", folderId=USER, reportType=dict(type="Opportunities", label="Opportunities"),
                detailColumns=["OPPORTUNITY_NAME", "AMOUNT"],
                aggregates=["s!AMOUNT", "RowCount"],
                groupingsDown=[dict(name="STAGE_NAME")], groupingsAcross=[dict(name="FISCAL_QUARTER")], reportFilters=[],
            ),
            reportExtendedMetadata=dict(
                detailColumnInfo={"OPPORTUNITY_NAME": dict(entityColumnName="Opportunity.Name", dataType="string"), "AMOUNT": dict(entityColumnName="Opportunity.Amount", dataType="currency")},
                aggregateColumnInfo={"s!AMOUNT": dict(label="Sum of Amount"), "RowCount": dict(label="Record Count")},
                groupingColumnInfo={"STAGE_NAME": dict(entityColumnName="Opportunity.StageName"), "FISCAL_QUARTER": dict(entityColumnName="Opportunity.FiscalQuarter")},
            ),
            groupingsDown=dict(groupings=[dict(key="0", label="Proposal", groupings=[]), dict(key="1", label="Closed Won", groupings=[])]),
            groupingsAcross=dict(groupings=[dict(key="0", label="Q1", groupings=[]), dict(key="1", label="Q2", groupings=[])]),
            factMap={
                "0!0": dict(aggregates=[dict(label="$500,000.00 USD", value=500000), dict(label="4", value=4)], rows=rows),
                "0!1": dict(aggregates=[dict(label="$750,000.00 USD", value=750000), dict(label="6", value=6)], rows=rows),
                "1!0": dict(aggregates=[dict(label="$900,000.00 USD", value=900000), dict(label="8", value=8)], rows=rows),
                "1!1": dict(aggregates=[dict(label="$1,100,000.00 USD", value=1100000), dict(label="7", value=7)], rows=rows),
                "0!T": dict(aggregates=[dict(label="$1,250,000.00 USD", value=1250000), dict(label="10", value=10)], rows=[]),
                "1!T": dict(aggregates=[dict(label="$2,000,000.00 USD", value=2000000), dict(label="15", value=15)], rows=[]),
                "T!T": dict(aggregates=[dict(label="$3,250,000.00 USD", value=3250000), dict(label="25", value=25)], rows=[]),
            },
        )
    return dict(
        allData=all_data,
        reportMetadata=dict(
            id="00O000000000002AAA", name="Pipeline Summary", developerName="Pipeline_Summary",
            reportFormat="SUMMARY", folderId=USER, reportType=dict(type="Opportunities", label="Opportunities"),
            detailColumns=["OPPORTUNITY_NAME", "AMOUNT", "Opportunity.Legacy_Margin__c"],
            aggregates=["s!AMOUNT", "s!Opportunity.Legacy_Margin__c", "RowCount"],
            groupingsDown=[dict(name="STAGE_NAME", sortOrder="Asc", dateGranularity="None")],
            groupingsAcross=[], reportFilters=[],
        ),
        reportExtendedMetadata=dict(
            detailColumnInfo={
                "OPPORTUNITY_NAME": dict(label="Opportunity Name", dataType="string", entityColumnName="Opportunity.Name"),
                "AMOUNT": dict(label="Amount", dataType="currency", entityColumnName="Opportunity.Amount"),
                "Opportunity.Legacy_Margin__c": dict(label="Legacy Margin", dataType="currency", entityColumnName="Opportunity.Legacy_Margin__c"),
            },
            aggregateColumnInfo={
                "s!AMOUNT": dict(label="Sum of Amount", dataType="currency"),
                "s!Opportunity.Legacy_Margin__c": dict(label="Sum of Legacy Margin", dataType="currency"),
                "RowCount": dict(label="Record Count", dataType="int"),
            },
            groupingColumnInfo={"STAGE_NAME": dict(label="Stage", dataType="picklist", entityColumnName="Opportunity.StageName")},
        ),
        groupingsDown=dict(groupings=[
            dict(key="0", label="Proposal", value="Proposal", groupings=[]),
            dict(key="1", label="Closed Won", value="Closed Won", groupings=[]),
        ]),
        factMap={
            "0!T": dict(aggregates=[dict(label="$1,500,000.00 USD", value=1500000), dict(label="$400,000.00", value=400000), dict(label="12", value=12)], rows=rows),
            "1!T": dict(aggregates=[dict(label="$2,250,000.00 USD", value=2250000), dict(label="$600,000.00", value=600000), dict(label="13", value=13)], rows=rows),
            "T!T": dict(aggregates=[dict(label="$3,750,000.00 USD", value=3750000), dict(label="$1,000,000.00", value=1000000), dict(label="25", value=25)], rows=[]),
        },
    )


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
        if mode in ("renew", "export-401") and Path("page2_401").exists():
            org["accessToken"] = "synthetic-renewed"
        elif mode == "renew":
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
    if url.netloc in ("api.github.com", "github.com", "objects.githubusercontent.com", "release-assets.githubusercontent.com"):
        def respond_update(raw_bytes, status=200, redirect=""):
            if "output" in cfg and raw_bytes:
                Path(cfg["output"]).write_bytes(raw_bytes)
            sys.stdout.buffer.write(f"\n{redirect}\n{status}".encode("ascii"))
            sys.stdout.buffer.flush()
            sys.exit(0)

        trace(f"github:{url.netloc}{url.path}")
        if loopback_base := os.getenv("BSF_TEST_LOOPBACK_URL"):
            import urllib.error
            import urllib.request

            if url.netloc == "api.github.com" and url.path == "/repos/WugFresh/bloodworks/releases":
                with urllib.request.urlopen(f"{loopback_base}/releases", timeout=10) as resp:
                    respond_update(resp.read(), resp.status)
            if url.netloc == "github.com" and "/releases/download/bsf-v" in url.path:
                leaf = url.path.rsplit("/", 1)[-1]
                cdn_host = "release-assets.githubusercontent.com" if leaf.startswith("SHA256SUMS.txt") else "objects.githubusercontent.com"
                respond_update(b"", 302, f"https://{cdn_host}/loopback/{leaf}")
            if url.netloc in ("release-assets.githubusercontent.com", "objects.githubusercontent.com") and url.path.startswith("/loopback/"):
                leaf = url.path.removeprefix("/loopback/")
                try:
                    with urllib.request.urlopen(f"{loopback_base}/{leaf}", timeout=10) as resp:
                        respond_update(resp.read(), resp.status)
                except urllib.error.HTTPError as exc:
                    respond_update(exc.read(), exc.code)
            respond_update(b"{}", 404)

        if url.netloc == "api.github.com" and url.path == "/repos/WugFresh/bloodworks/releases":
            releases = [
                dict(tag_name="otherapp-v99.9.9", draft=False, prerelease=False),
                dict(tag_name="bsf-v99.1.0", draft=False, prerelease=False),
            ]
            respond_update(json.dumps(releases).encode("utf-8"), 200)
        if url.netloc == "github.com" and url.path.endswith("/SHA256SUMS.txt.sig"):
            if Path("mock_sums.sig").is_file():
                respond_update(b"", 302, "https://release-assets.githubusercontent.com/mock-sums-sig")
            respond_update(b"Not Found", 404)
        if url.netloc == "release-assets.githubusercontent.com" and url.path == "/mock-sums-sig":
            respond_update(Path("mock_sums.sig").read_bytes(), 200)
        if url.netloc == "github.com" and url.path.endswith("/SHA256SUMS.txt"):
            if mode == "update-evil-redirect":
                respond_update(b"", 302, "https://evil.example/SHA256SUMS.txt")
            respond_update(b"", 302, "https://release-assets.githubusercontent.com/mock-sums")
        if url.netloc == "release-assets.githubusercontent.com" and url.path == "/mock-sums":
            sums_bytes = Path("mock_sums.txt").read_bytes()
            respond_update(sums_bytes, 200)
        if url.netloc == "github.com" and "/releases/download/bsf-v" in url.path:
            respond_update(b"", 302, "https://objects.githubusercontent.com/mock-archive")
        if url.netloc == "objects.githubusercontent.com" and url.path == "/mock-archive":
            archive_bytes = Path("mock_archive.bin").read_bytes()
            respond_update(archive_bytes, 200)
        respond_update(b"{}", 404)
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
    assert "Sforce-Call-Options: client=bloodforce/0.3.0" in headers
    if mode == "renew":
        if cfg["header"] == "Authorization: Bearer synthetic-only":
            trace("expired")
            respond({}, 401)
        assert cfg["header"] == "Authorization: Bearer synthetic-renewed"
    elif mode == "export-401":
        assert cfg["header"] in ("Authorization: Bearer synthetic-only", "Authorization: Bearer synthetic-renewed")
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

    # Cartographer endpoints (tabs, AppSwitcher, sobjects)
    if path == "tabs":
        respond([
            dict(sobjectName="Account", label="Accounts", custom=False),
            dict(sobjectName="Opportunity", label="Opportunities", custom=False),
            dict(sobjectName="Custom_Deal__c", label="Custom Deals", custom=True),
        ])
    if path == "appMenu/AppSwitcher":
        respond(dict(appMenuItems=[dict(label="Sales Console", name="Sales")]))
    if path == "sobjects":
        if mode == "cartographer":
            objs = [
                dict(name="Account", label="Account", labelPlural="Accounts", keyPrefix="001", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=True, custom=False),
                dict(name="Contact", label="Contact", labelPlural="Contacts", keyPrefix="003", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=True, custom=False),
                dict(name="Opportunity", label="Opportunity", labelPlural="Opportunities", keyPrefix="006", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=True, custom=False),
                dict(name="Task", label="Task", labelPlural="Tasks", keyPrefix="00T", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=False, custom=False),
                dict(name="Custom_Deal__c", label="Custom Deal", labelPlural="Custom Deals", keyPrefix="a01", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=False, custom=True),
            ]
            for idx in range(1, 16):
                objs.append(dict(
                    name=f"Work_Item_{idx}__c", label=f"Work Item {idx}", labelPlural=f"Work Items {idx}",
                    keyPrefix=f"a{idx:02d}", queryable=True, retrieveable=True, createable=True, updateable=True, layoutable=True, custom=True,
                ))
            respond({"sobjects": objs})
        respond({"sobjects": [dict(name="Account", label="Account", labelPlural="Accounts", keyPrefix="001", queryable=True)]})

    # SObject describes & layouts & UI-API picklist values
    if path.startswith("sobjects/") and path.endswith("/describe"):
        obj_name = path.split("/")[1]
        respond(describe_payload(obj_name, mode))
    if path == "sobjects/Opportunity/describe/layouts/012000000000001AAA":
        respond(dict(editLayoutSections=[dict(layoutRows=[dict(layoutItems=[
            dict(required=True, editableForNew=True, editableForUpdate=False, layoutComponents=[dict(type="Field", value="Amount")]),
        ])])]))
    if path.startswith("sobjects/") and "/describe/layouts" in path:
        respond([dict(errorCode="NOT_FOUND", message="No layout")], 404)
    if path == "ui-api/object-info/Opportunity/picklist-values/012000000000001AAA":
        respond(dict(picklistFieldValues={
            "StageName": dict(values=[dict(value="Proposal"), dict(value="Closed Won")]),
            "Loss_Reason__c": dict(controllerValues={"Proposal": 0, "Closed Won": 1}, values=[
                dict(value="Price", validFor=[0]), dict(value="None", validFor=[1]),
            ]),
        }))
    if path.startswith("ui-api/object-info/"):
        respond([dict(errorCode="NOT_FOUND", message="Unsupported on UI-API")], 404)

    # SOSL parameterizedSearch (40-account Austin/TX triangulation fixture)
    if path == "parameterizedSearch" and method == "POST":
        body = json.loads(cfg["data-raw"])
        q_str = body["q"]
        assert 2 <= len(q_str) <= 80
        recs = []
        for idx in range(1, 41):
            city = "Austin" if idx <= 5 else "Dallas"
            state = "Texas" if idx % 2 == 1 else "TX"
            street = "500 Congress Ave" if idx == 3 else (
                "100 Main St" if idx in (1, 2) else f"{idx * 10} Commerce Blvd"
            )
            recs.append({
                "attributes": {"type": "Account"},
                "Id": f"001000000000{idx:03d}AAA",
                "Name": "Acme Corp" if idx <= 10 else f"Acme Branch {idx}",
                "BillingCity": city,
                "BillingState": state,
                "BillingStreet": street,
                "Phone": f"512-555-{idx:04d}",
                "Site": "HQ-South" if idx == 3 else f"Branch-{idx}",
            })
        respond({"searchRecords": recs})

    # Analytics REST Reports
    if path == "analytics/reportTypes":
        respond([dict(label="Opportunities", reportTypes=[
            dict(type="Opportunities", label="Opportunities"),
        ])])
    if path == "analytics/reportTypes/Opportunities":
        respond(dict(reportTypeMetadata=dict(categories=[dict(label="Opportunity Information", columns={
            "OPPORTUNITY_NAME": dict(label="Opportunity Name", dataType="string", entityColumnName="Opportunity.Name", filterable=True),
            "STAGE_NAME": dict(label="Stage", dataType="picklist", entityColumnName="Opportunity.StageName", filterable=True),
            "AMOUNT": dict(label="Amount", dataType="currency", entityColumnName="Opportunity.Amount", filterable=True),
            "Opportunity.Legacy_Margin__c": dict(label="Legacy Margin", dataType="currency", entityColumnName="Opportunity.Legacy_Margin__c", filterable=True),
        })])))
    if path.startswith("analytics/reports/") and path.endswith("/describe"):
        rid = path.split("/")[2]
        fmt = "MATRIX" if rid.endswith("3AAA") else ("SUMMARY" if rid.endswith("2AAA") else "TABULAR")
        respond(build_report_payload(fmt, all_data=(mode != "report-truncated")))
    if path.startswith("analytics/reports/") and method in ("GET", "POST") and "/describe" not in path:
        rid = path.split("/")[2]
        fmt = "MATRIX" if rid.endswith("3AAA") else ("SUMMARY" if rid.endswith("2AAA") else "TABULAR")
        payload = build_report_payload(fmt, all_data=(mode != "report-truncated"))
        if method == "POST":
            override = json.loads(cfg["data-raw"])
            assert "reportMetadata" in override
            payload["reportMetadata"]["reportFilters"] = override["reportMetadata"].get("reportFilters", [])
        respond(payload)
    if path == "analytics/reports" and method == "POST":
        body = json.loads(cfg["data-raw"])
        rm = body["reportMetadata"]
        new_id = "00O000000000088AAA" if "cloneId=" in text else "00O000000000099AAA"
        rm["id"] = new_id
        respond(dict(reportMetadata=rm), 200)

    # Multi-page query locator streaming (`query/01g...`)
    if path.startswith("query/01g"):
        page_num = int(path.split("page")[1])
        total_pages = 25 if mode == "export-50k" else 3
        if mode == "export-500" and page_num == 2:
            respond([{"errorCode": "UNKNOWN_EXCEPTION", "message": "Mid-stream server fault"}], 500)
        if mode == "export-401" and page_num == 2 and not Path("page2_401").exists():
            Path("page2_401").touch()
            respond([{"errorCode": "INVALID_SESSION_ID", "message": "Session expired"}], 401)
        start_row = (page_num - 1) * 2000 + 1
        rows = [
            dict(
                attributes={"type": "Opportunity"},
                Id=f"006{r:012d}AAA",
                Name=f"Deal {r}",
                Amount=1234.56,
                Legacy_Margin__c=99.99,
            )
            for r in range(start_row, start_row + 2000)
        ]
        done = page_num >= total_pages
        resp = dict(done=done, totalSize=total_pages * 2000, records=rows)
        if not done:
            resp["nextRecordsUrl"] = f"/services/data/v63.0/query/01g00000000page{page_num + 1}"
        respond(resp)

    # Standard / Aggregate / Count / Filtered SOQL queries
    if path in ("query", "queryAll"):
        assert text.startswith("q=SELECT ")
        if "SELECT COUNT() FROM Account" in text:
            assert "Sforce-Query-Options: batchSize=200" not in headers
            respond(dict(done=True, totalSize=12450, records=[]))
        if "GROUP BY Type" in text and "RecentlyViewed" in text:
            assert "Sforce-Query-Options: batchSize=200" not in headers
            respond(dict(done=True, totalSize=4, records=[
                dict(attributes={"type": "AggregateResult"}, Type="Opportunity", cnt=48),
                dict(attributes={"type": "AggregateResult"}, Type="Account", cnt=35),
                dict(attributes={"type": "AggregateResult"}, Type="Task", cnt=22),
                dict(attributes={"type": "AggregateResult"}, Type="Custom_Deal__c", cnt=19),
            ]))
        if "GROUP BY StageName" in text:
            assert "Sforce-Query-Options: batchSize=200" not in headers
            if mode == "agg-overflow":
                respond(dict(done=False, totalSize=2500, nextRecordsUrl="/services/data/v63.0/query/01gagg", records=[
                    dict(attributes={"type": "AggregateResult"}, StageName="S0", cnt=1)
                ]))
            agg_rows = [
                dict(attributes={"type": "AggregateResult"}, StageName=f"Stage_{i:03d}", cnt=i + 1)
                for i in range(300)
            ]
            respond(dict(done=True, totalSize=300, records=agg_rows))
        if "FROM Report" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                attributes={"type": "Report"}, Id=REPORT_ID, Name="Open Deals Tabular",
                DeveloperName="Open_Deals_Tabular", FolderName="Private Reports", Format="Tabular", LastRunDate="2027-01-01",
            )]))
        if "FROM UserRecordAccess" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                attributes={"type": "UserRecordAccess"}, RecordId=OPP_ID, HasEditAccess=(mode != "no-edit-access"),
            )]))
        if "FROM FlowDefinitionView" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                attributes={"type": "FlowDefinitionView"},
                ApiName="Opportunity_Before_Save", Label="Opportunity Before Save",
                ProcessType="AutoLaunchedFlow", TriggerType="RecordBeforeSave",
            )]))
        if "FROM ApexTrigger" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                attributes={"type": "ApexTrigger"},
                Name="OpportunityTrigger", Status="Active",
                UsageBeforeInsert=True, UsageBeforeUpdate=True, UsageAfterInsert=False, UsageAfterUpdate=True,
            )]))
        if "WHERE Name = 'NO_MATCH'" in text:
            respond(dict(done=True, totalSize=0, records=[]))
        if mode in ("export-50k", "export-401", "export-500") and "FROM Opportunity" in text:
            assert "Sforce-Query-Options: batchSize=2000" in headers
            total_pages = 25 if mode == "export-50k" else 3
            rows = [
                dict(
                    attributes={"type": "Opportunity"},
                    Id=f"006{r:012d}AAA",
                    Name=f"Deal {r}",
                    Amount=1234.56,
                    Legacy_Margin__c=99.99,
                )
                for r in range(1, 2001)
            ]
            respond(dict(
                done=False,
                totalSize=total_pages * 2000,
                nextRecordsUrl="/services/data/v63.0/query/01g00000000page2",
                records=rows,
            ))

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

    # Tooling queries (ApexLog, ApexTest*, ValidationRule, FlowDefinitionView, ApexTrigger)
    if path == "tooling/query":
        if "FROM ValidationRule" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                ValidationName="Require_Executive_Sponsor_On_Closed_Won",
                Active=True,
                ErrorDisplayField="StageName",
                ErrorMessage="Executive Sponsor is required when Stage is Closed Won",
            )]))
        if "FROM FlowDefinitionView" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                ApiName="Opportunity_Before_Save", Label="Opportunity Before Save",
                ProcessType="AutoLaunchedFlow", TriggerType="RecordBeforeSave", ActiveVersionId="301000000000001AAA",
            )]))
        if "FROM ApexTrigger" in text:
            respond(dict(done=True, totalSize=1, records=[dict(
                Name="OpportunityTrigger", Status="Active",
                UsageBeforeInsert=True, UsageBeforeUpdate=True, UsageAfterInsert=False, UsageAfterUpdate=True,
            )]))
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

    # Atomic multi-record REST composite (`/services/data/v63.0/composite`)
    if path == "composite" and method == "POST":
        body = json.loads(cfg["data-raw"])
        assert body["allOrNone"] is True
        subs = body["compositeRequest"]
        for s in subs:
            assert s["url"].startswith("/services/data/v63.0/sobjects/")
            if s["url"].endswith("/ContentDocumentLink"):
                assert s["body"]["Visibility"] == "InternalUsers"
                assert s["body"]["ShareType"] == "V"
        if mode == "composite-drop":
            Path("composite_committed").write_text("1", encoding="utf-8")
            sys.exit(56)
        if mode == "composite-rollback":
            out = []
            for idx, s in enumerate(subs):
                if idx == len(subs) - 1:
                    out.append(dict(
                        referenceId=s["referenceId"],
                        httpStatusCode=400,
                        body=[dict(
                            errorCode="FIELD_CUSTOM_VALIDATION_EXCEPTION",
                            message="Executive Sponsor is required when Stage is Closed Won",
                            fields=["StageName"],
                        )],
                    ))
                else:
                    out.append(dict(
                        referenceId=s["referenceId"],
                        httpStatusCode=400,
                        body=[dict(errorCode="PROCESSING_HALTED", message="The transaction was rolled back.", fields=[])],
                    ))
            respond(dict(compositeResponse=out), 200)

        out = []
        for idx, s in enumerate(subs, start=1):
            if s["method"] == "PATCH":
                out.append(dict(referenceId=s["referenceId"], httpStatusCode=204, body=None))
            else:
                prefix = "069" if s["url"].endswith("/ContentNote") else ("06A" if s["url"].endswith("/ContentDocumentLink") else "00T")
                out.append(dict(referenceId=s["referenceId"], httpStatusCode=201, body=dict(id=f"{prefix}00000000000{idx}AAA", success=True)))
        Path("composite_committed").write_text("1", encoding="utf-8")
        respond(dict(compositeResponse=out), 200)

    if path == "composite/sobjects":
        body = json.loads(cfg["data-raw"])
        assert body["allOrNone"] and len(body["records"]) == 2
        respond([dict(success=True, id=RECORD), dict(success=False, errors=[
            dict(statusCode="INVALID_FIELD", fields=["Name"], message="do not reflect")])])

    if path.startswith("sobjects/Opportunity"):
        if method == "GET":
            stage = "Closed Won" if Path("composite_committed").exists() else "Proposal"
            respond(dict(Id=OPP_ID, StageName=stage, Amount=50000, attributes={}))
        respond("", 204)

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
