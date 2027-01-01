"""Compact wire ceilings. The executable job also checks exact o200k_base counts."""

import json
import os
from pathlib import Path


GOLDEN = Path(__file__).with_name("bsf-wire.json")


def test_agent_context_budget():
    tools, ctx, query = json.loads(GOLDEN.read_text(encoding="utf-8"))
    assert len(tools) == 7 == len({tool["name"] for tool in tools})
    for tool in tools:
        writes = tool["name"] in {"bsf_code", "bsf_apex", "bsf_data"}
        assert tool["annotations"] == dict(
            readOnlyHint=not writes, idempotentHint=not writes, destructiveHint=writes
        )
        assert tool["inputSchema"]["additionalProperties"] is False
    code_tool = next(t for t in tools if t["name"] == "bsf_code")
    assert "code status" in code_tool["inputSchema"]["properties"]["command"]["enum"]
    assert ctx["v"] == query["v"] == "bsf/1"
    assert query["meta"]["rows"] == len(query["data"]["rows"]) == 2
    for obj, max_bytes, max_tokens in [
        (tools, 2700, 640),
        (ctx, 500, 150),
        (query, 400, 125),
    ]:
        compact = json.dumps(obj, separators=(",", ":"))
        assert len(compact.encode()) <= max_bytes
        if os.environ.get("BSF_BIN"):
            import tiktoken

            assert len(tiktoken.get_encoding("o200k_base").encode(compact)) <= max_tokens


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
