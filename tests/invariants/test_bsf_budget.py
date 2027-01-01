"""Compact wire ceilings. The executable job also checks exact o200k_base counts."""

import json
import os
from pathlib import Path


GOLDEN = Path(__file__).with_name("bsf-wire.json")


def test_agent_context_budget():
    tools, ctx, query = json.loads(GOLDEN.read_text())
    assert len(tools) == 7 == len({tool["name"] for tool in tools})
    for tool in tools:
        writes = tool["name"] in {"bsf_code", "bsf_apex", "bsf_data"}
        assert tool["annotations"] == dict(
            readOnlyHint=not writes, idempotentHint=not writes, destructiveHint=writes
        )
        assert tool["inputSchema"]["additionalProperties"] is False
    assert ctx["v"] == query["v"] == "bsf/1"
    assert query["meta"]["rows"] == len(query["data"]["rows"]) == 2
    for obj, max_bytes, max_tokens in [(tools, 2700, 640), (ctx, 500, 150), (query, 400, 125)]:
        compact = json.dumps(obj, separators=(",", ":"))
        assert len(compact.encode()) <= max_bytes
        if os.environ.get("BSF_BIN"):
            import tiktoken

            assert len(tiktoken.get_encoding("o200k_base").encode(compact)) <= max_tokens
