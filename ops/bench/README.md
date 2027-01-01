# Bloodforce client benchmarks

**No org, login, user config or live timing.** All workflow requests go to an
ephemeral `127.0.0.1` asyncio server with original synthetic responses. This
measures client work, not Salesforce service performance, network latency,
TLS, authentication, or actual compile times. Run on a quiet Linux x86-64-v3
host with the release prerequisites, Node 22.24.0, npm 10.9.9, Python 3.12,
`jq` 1.7, `hyperfine` **1.20.0** (v1 JSON format) and `ldd`. No sudo required.

From the repository root, with a trusted PATH:

```sh
set -eu
stage=$(mktemp -d)
export PATH="$(bash ops/toolchain/install-blood.sh):$PATH"
python3 -m venv "$stage/venv"
py="$stage/venv/bin/python"
"$py" -m pip install tiktoken==0.14.0 psutil==7.2.2 pytest==9.2.0
"$py" -c 'import tiktoken; tiktoken.get_encoding("o200k_base")'
npm install --prefix "$stage/sf" --save-exact --no-fund --no-audit @salesforce/cli@2.162.7
"$py" -m pytest ops/bench
bash ops/release/build-unix.sh bsf
tar -xzf "dist/bsf-$(cat apps/bsf/VERSION)-linux-x64.tar.gz" -C "$stage" bsf
"$py" ops/bench/startup.py --bsf "$stage/bsf" --sf-prefix "$stage/sf" --runs 50 --out "$stage/startup.json"
"$py" ops/bench/run.py --sf-prefix "$stage/sf" --runs 50 --out "$stage/workflows.json"
```

Installation, toolchain package fetch, tokenizer priming and `npm audit` need
public distribution/registry access. There is no Salesforce service dependency.
Keep the generated npm lock and raw JSON outside the checkout. Audit counts
reflect the registry on that run; affected package names and unique advisory
source IDs are **not** CVE counts. Installed package instances are counted
from the filesystem, including bundled modules. Node itself is separate.
The native executable has no runtime npm/Python packages; linked and bundled
native code still needs independent security review.

## What gets measured

- `startup.py` uses the **unmodified** release. `--version` runs in a fresh
  process with no shell, three warmups in the warm series. The cold series
  evicts only a private, SHA-verified copy of the executable (Node for `sf`)
  with `POSIX_FADV_DONTNEED` and refuses nonzero `mincore` residency before
  each run. No global cache flush. JS files and shared libraries stay warm.
- `run.py` builds a **disposable** thin-LTO client from the current sources.
  The release rejects loopback origins. In a temporary copy, `adapter.py`
  pins final URLs to the numeric fixture address and configures the same
  HTTP reactor to accept private HTTP. There is no release bypass,
  environment switch or source-tree edit. The synthetic Salesforce
  hostname is an identity/cache key and CLI project metadata only. The
  official CLI gets its own temporary home, synthetic opaque target and
  `SF_ORG_INSTANCE_URL` set to the fixture. `loopback.cjs` guards Node TCP
  connects, allowing only that numeric address and port. It supplies no
  replies. Both clients use HTTP, API 63.0 and fake inputs only. The native
  arms use a private synthetic token file and never invoke the `sf` bridge.
- First discard a full parity sweep; then capture three separate RSS profiles
  and 50 paired sweeps, shuffling arms and warm tasks with seed 42. Every
  result is checked against fixture truth **outside** the timed interval.
  A failed command, partial answer or unexpected schema-cache hit/miss aborts.
  Wall time covers spawn through captured stdout and exit, including real
  concurrent `jq -ce` where applicable. For MCP it covers stdio round trips;
  each native arm starts with `first` (cold identity `ctx`) then `miss`
  (first schema lookup). CLI resets its private identity DB; MCP `first`
  includes spawn, initialize and discovery. The extra warm `ctx` is measured
  but not charged in the model. Warm schema must issue zero HTTP requests.
  One process per MCP sweep, with actual TCP connection counts recorded.
  `rss` is the largest sampled sum of descendant RSS in bytes (0.5 ms sleep
  between polls, Python parent/server excluded); short peaks may be missed,
  shared pages double counted. This is not private memory or kernel peak RSS.
- `workloads.py` defines the exact commands, filters and answer projections.
  `ctx` checks ID, sandbox flag and daily remainder using two stock commands;
  schema selects ten name/type pairs from 500 fields (100 deprecated) with a
  project lens; `miss` removes the schema database first. Queries check
  all 200 ordered IDs, names and nested child IDs across two pages, comparing
  native child arrays to the original REST records. Data is a
  single record read. Code is **check only**: an `sf` Metadata SOAP dry run
  versus the Tooling container/member/check/poll/cleanup path for the same
  existing class. Apex uses a savepoint and `finally` rollback in both arms;
  `sf` receives SOAP logs and Bloodforce uses Tooling plus a correlation marker.
  Noise padding compensates for that marker in the 15,000-token trace. Parity
  means the requested answer, not identical wire protocols or raw output.
- Exact `o200k_base` per stdout (including newline) or MCP text block, plus
  the compact seven-tool array once per session. Count each custom jq
  expression on each invocation, not shell quoting, common prompts, transport
  framing or hidden client-side data. Random intent IDs can vary token counts.
  `rows` reports medians and nearest-rank p95; `samples` retains observations.
  `session` sums medians: 1 orientation, 4 lookups (1 miss + 3 hits for native),
  15 full queries, 15 checks, 10 rollback/log runs and 5 reads. It is a model,
  not an observed agent transcript. `--native-only` repeats changed arms
  against unchanged stock baselines. Use the same isolated npm prefix.

## Separate functional setup

`seed_personal_de.py` is **not imported or invoked by the benchmark**.
`python3 ops/bench/seed_personal_de.py --out /new/path` generates a new offline
SFDX project, sample lens, 320 custom fields including 100 deprecated names,
permission set and 200 rows. See `--help` for the separate, explicit personal
Developer Edition opt-in. It requires an existing stock CLI login, username
and confirmed 18-character ID. It creates real metadata, assigns permissions
and inserts data, without rollback. Use only a fresh personal DE with enough
field capacity. Never benchmark it or use employer accounts or credentials.
