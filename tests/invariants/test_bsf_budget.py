"""Compact wire ceilings and effect-pure MCP partitioning invariants."""

import json
import os
from pathlib import Path
import subprocess


GOLDEN = Path(__file__).with_name("bsf-wire.json")

READ_ONLY_TOOLS = {"bsf_ctx", "bsf_schema", "bsf_query", "bsf_report"}
DESTRUCTIVE_TOOLS = {"bsf_data", "bsf_code", "bsf_apex"}

EXPECTED_READ_COMMANDS = {
    "bsf_ctx": {
        "help",
        "ctx",
        "org list",
        "org display",
        "org limits",
        "apex logs",
        "apex log",
        "org map",
    },
    "bsf_schema": {
        "schema objects",
        "schema fields",
        "schema field",
        "schema rels",
        "schema path",
        "schema contract",
        "schema rules",
    },
    "bsf_query": {"q", "data get", "find", "record plan"},
    "bsf_report": {
        "report list",
        "report types",
        "report columns",
        "report describe",
        "report plan",
        "report run",
    },
}

EXPECTED_WRITE_COMMANDS = {
    "bsf_data": {
        "data create",
        "data update",
        "data upsert",
        "data delete",
        "record apply",
        "record reconcile",
        "report clone",
        "report create",
    },
    "bsf_code": {"code check", "code push", "code status"},
    "bsf_apex": {"apex run", "apex test"},
}


def test_agent_context_budget():
    tools, ctx, query = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(tools) == 7 == len({tool["name"] for tool in tools})
    assert {tool["name"] for tool in tools} == READ_ONLY_TOOLS | DESTRUCTIVE_TOOLS
    for tool in tools:
        writes = tool["name"] in DESTRUCTIVE_TOOLS
        assert tool["annotations"] == dict(
            readOnlyHint=not writes, idempotentHint=not writes, destructiveHint=writes
        )
        assert tool["inputSchema"]["additionalProperties"] is False
    code_tool = next(t for t in tools if t["name"] == "bsf_code")
    assert "code status" in code_tool["inputSchema"]["properties"]["command"]["enum"]
    assert ctx["v"] == query["v"] == "bsf/1"
    assert query["meta"]["rows"] == len(query["data"]["rows"]) == 2
    for obj, max_bytes, max_tokens in [
        (tools, 2900, 700),
        (ctx, 500, 150),
        (query, 400, 125),
    ]:
        compact = json.dumps(obj, separators=(",", ":"))
        assert len(compact.encode()) <= max_bytes
        if os.environ.get("BSF_BIN"):
            import tiktoken

            assert len(tiktoken.get_encoding("o200k_base").encode(compact)) <= max_tokens


def test_zero_read_commands_in_destructive_mcp_tools():
    tools, _, _ = json.loads(GOLDEN.read_text(encoding="utf-8"))
    all_read_cmds = set().union(*EXPECTED_READ_COMMANDS.values())

    for tool in tools:
        tname = tool["name"]
        cmds = set(tool["inputSchema"]["properties"]["command"]["enum"])
        if tool["annotations"]["destructiveHint"] is True:
            assert tname in DESTRUCTIVE_TOOLS
            # Zero EffectClass.Read commands inside any destructiveHint: true MCP tool!
            assert cmds.isdisjoint(all_read_cmds), (
                f"Destructive MCP tool {tname} contains read command(s): {cmds & all_read_cmds}"
            )
            assert cmds == EXPECTED_WRITE_COMMANDS[tname]
        else:
            assert tname in READ_ONLY_TOOLS
            assert cmds == EXPECTED_READ_COMMANDS[tname]

    if bsf_bin := os.environ.get("BSF_BIN"):
        catalog = json.loads(
            subprocess.check_output([bsf_bin, "help", "--json"], text=True, timeout=15)
        )["data"]
        by_name = {entry["name"]: entry for entry in catalog}
        for tool in tools:
            is_destructive = tool["annotations"]["destructiveHint"]
            for cmd_name in tool["inputSchema"]["properties"]["command"]["enum"]:
                effect = by_name[cmd_name]["effect"]
                if is_destructive:
                    assert effect != "Read", (
                        f"Destructive tool {tool['name']} advertises EffectClass.Read command {cmd_name!r}"
                    )
                else:
                    assert effect == "Read", (
                        f"Read-only tool {tool['name']} advertises non-Read command {cmd_name!r} ({effect})"
                    )


def test_tuples_and_log_slice_session_token_budgets():
    if not os.environ.get("BSF_BIN"):
        return
    import tiktoken

    enc = tiktoken.get_encoding("o200k_base")
    # 200-row parent + child projection in --shape tuples (cols=["Id","Name","Contacts(Id)"]):
    rows_tuples = [
        [f"001{i:012d}AAA", f"Sample {i:03d}", [f"003{i:012d}AAA"]]
        for i in range(1, 201)
    ]
    tuples_envelope = json.dumps(
        dict(
            ok=True,
            v="bsf/1",
            org=dict(id="00D000000000001AAA", tier="sandbox", readOnly=False),
            data=dict(
                cols=["Id", "Name", "Contacts(Id)"],
                rows=rows_tuples,
            ),
            meta=dict(
                rows=200,
                total=200,
                truncated=False,
                next_cursor=None,
                elapsed_ms=4,
                truncatedSubqueries=False,
            ),
        ),
        separators=(",", ":"),
    )
    query_tokens = len(enc.encode(tuples_envelope))
    assert query_tokens <= 4_300, query_tokens
    # Modeled 50-step CLI session mix using ops/bench per-task non-query medians:
    # 1 ctx (104) + 4 schema (4*170) + 15 query + 15 code (15*77) + 10 apex (10*147) + 5 data (5*59)
    non_query_cli_tokens = 104 + 4 * 170 + 15 * 77 + 10 * 147 + 5 * 59
    projected_50_step_cli_tokens = non_query_cli_tokens + 15 * query_tokens
    assert projected_50_step_cli_tokens < 68_500, projected_50_step_cli_tokens
    # Default 960B ApexLog slice budget: strictly < 300 o200k_base tokens
    sample_slice = (
        "EXCEPTION_THROWN|[3]|HandledException\n"
        + "".join(f"[L{i}] value={i * 7}\n" for i in range(1, 20))
        + "LIMIT_USAGE_FOR_NS|(default)|\n"
        + "Number of SOQL queries: 1 out of 100\n"
        + "DML=1 SOQL=1"
    )
    assert len(sample_slice.encode("utf-8")) <= 960
    assert len(enc.encode(sample_slice)) < 300
