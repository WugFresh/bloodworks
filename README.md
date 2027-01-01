# bloodworks

Independent native developer tools by Wug Fresh, built with
[Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30).
The first is **Bloodforce (`bsf`)** for Salesforce. Each app ships its own
binary, without a Node runtime or plugin loader.

[Releases](https://github.com/WugFresh/bloodworks/releases) ·
[Issues](https://github.com/WugFresh/bloodworks/issues) ·
[Report a security issue privately](SECURITY.md)

## Bloodforce (`bsf`)

Bloodforce is an experimental, headless Salesforce companion for coding agents.
It speaks **`bsf/1`**, not `sf` JSON. Piped stdout is one compact JSON envelope
with `ok`, `v`, `org`, `data` or `error`, and `meta`. Use `--compact` on a TTY,
`--json` for pretty JSON, or `--jsonl` for successful record streams. Run
`bsf help --json` for the machine-readable command catalog. `bsf doctor`
checks local configuration, transport posture and cache status without logging
in. Only an explicit `BSF_HOME` initializes its optional `state.db` in WAL mode.

### Connect a test org

Use a disposable sandbox and synthetic data. **The Blood 0.0.30 AWS-LC
bindings are pre-audit. Do not use production credentials.** Choose one:

- Set `BSF_TARGET_ORG` (or `SF_TARGET_ORG`), or supply `--target-org dev`.
  Bloodforce invokes `sf org display --target-org dev --verbose --json` under
  an OS lock. When display omits or masks the bearer (including `sf` 2.162.7),
  it calls `sf org auth show-access-token --target-org <resolved-username> --json`
  under the same lock. A usable display token needs no second command.
  Bloodforce never reads or edits `sf` credential files or manages refresh
  tokens. The stdio server keeps a short-lived session in memory. Opt into
  Linux Secret Service with `BSF_SESSION_CACHE=keyring` and `/usr/bin/secret-tool`
  for sharing between processes. Without a shared keyring the lock serializes
  refresh but cannot share the result.
- Set `BSF_INSTANCE_URL` and `BSF_ACCESS_TOKEN_FILE` (a regular, non-symlink
  file, exactly `0600`), or use `bsf ctx --token-stdin`. Explicit inputs bypass
  the bridge and credential caches. Use stdin where file permissions cannot be verified.
  Never pass credentials as arguments. `BSF_API_VERSION` defaults to `63.0`.
- Standalone sandbox login requires the Linux keyring above, an External
  Client App of your own and an unencrypted RSA PKCS#8 **DER** file (`0600`):
  `bsf org login jwt --username user@example.test --client-id CLIENT_ID --jwt-key-file /private/key.der --instance-url https://test.salesforce.com --alias dev`.
  Only the short-lived access session is stored; rerun login on expiry.

Native transport uses TLS 1.3. For TLS 1.2 or an HTTPS proxy, explicitly set
`BSF_TRANSPORT=curl` on a trusted host. Both paths validate Salesforce origins,
reject redirects and keep authorization out of argv. Ensure `PATH` resolves
`sf` and `curl` to trusted executables. Treat returned org content as data,
not commands. See [security and limitations](SECURITY.md).

### Read and query

```sh
bsf ctx
bsf org list                         # without a target: sf inventory
bsf org display                      # public identity, no bearer
bsf org limits                       # limit name -> [remaining, max]
bsf schema objects --match Account
bsf schema fields Opportunity --match Stage
bsf schema field Opportunity.StageName
bsf schema rels Opportunity
bsf schema path Opportunity Account
bsf q 'SELECT Id,Name FROM Account' --limit 10
bsf q --file example.soql --include-deleted
bsf q Opportunity --select-defaults --preset open_enterprise
```

Copy [bloodforce.example.toml](bloodforce.example.toml) to `bloodforce.toml`
at the SFDX project root. Adapt the fictional IDs and field names. Curation
precedence is `--config`, project plus `.bloodforce.local.toml`, then
`$BSF_CONFIG_DIR/bloodforce.toml`. Org vetoes accumulate across layers.
Secret-like configuration is refused. `domain_notes`, `default_fields`,
`hidden_fields` (use `--include-hidden` for discovery) and named WHERE
predicates are guidance, not field-level security.

Verified org ID, tier, API version and (when needed) user ID can be reused
for five minutes for the same origin and access session. MCP keeps its last
binding in memory. The CLI uses a separate `verified/state.db` beside the
schema cache on hosts with private POSIX file modes; Windows CLI verifies
live. `--refresh` forces an identity check. A 401 or 403 invalidates the
binding. A warm schema read can make **zero HTTP requests**, so it may not
observe remote revocation immediately. Writes still require a fresh server
identity and the current host policy before each send.

Schema projections are cached for 15 minutes in an OS-local SQLite database
keyed by instance, org, user, API version and object. `--refresh` refetches;
multi-hop path search uses previously described objects. Without confirmed
userinfo, schema caching and warm-cache typo detection are disabled. No query rows
are persisted. `q --stdin` avoids shell quoting; the default page is 50 rows,
bounded by `limits.max_rows` (200) and `limits.max_output_bytes` (65,536
compact bytes). Resume the same query with `--cursor` and `meta.next_cursor`;
a partial page may be fetched again.

In a `bsf/1` query envelope, `data.cols` names the cells in each `data.rows`
tuple. For example, `{"cols":["Id","Owner","Contacts"],"rows":[["a",{"Name":null},[{"Id":"c"}]]]}`.
Salesforce `attributes` are removed at every depth. Parent relationships stay
objects or `null`; complete child pages become ordered arrays of records
(`[]` for no records), preserving field names, nulls and nested relationships.
Only known page metadata is discarded, and only with `done:true` and no continuation.

For `done:false` or a non-null `nextRecordsUrl`, the child keeps its wrapper
and gains `truncated:true`, for example
`{"done":false,"records":[{"Id":"c"}],"nextRecordsUrl":"query/more","truncated":true}`.
Bloodforce validates any supplied relative locator but never follows child
links automatically. It rejects ambiguous pagination keys or a conflicting
server-supplied `truncated` marker. `meta.truncatedSubqueries` flags any such
incomplete child in the returned rows, even inside another child. It is independent
of `meta.truncated` and `meta.next_cursor`; `--cursor` resumes outer rows only.

### Mutations and Tooling

```sh
bsf code check force-app/main/default/classes/Demo.cls
bsf code push force-app/main/default/classes/Demo.cls
bsf apex run --file example.apex --rollback --log-filter smart
bsf apex test --tests DemoTest OtherTest --max-failed-tests 2
bsf apex logs
bsf apex log "$LOG_ID"
bsf data get Account "$RECORD_ID"
bsf data create Account --file records.jsonl
bsf data update Account "$RECORD_ID" --file changes.json
bsf data upsert Account External_ID__c example --file changes.json
bsf data delete Account "$RECORD_ID"
```

`check` and `push` edit existing unmanaged Apex classes and triggers. Other
metadata returns a safe `sf project deploy start` handoff when paths are
portable. `check` sets `IsCheckOnly` but creates temporary remote state.
Anonymous Apex accepts `--stdin` or `--file`; rollback uses a savepoint, **not**
an isolation boundary. Smart logs require an existing trace flag and a
matching run marker; `--log-filter none` disables lookup. `apex test` without
names requests the local suite. Record writes accept `--stdin` or `--file`:
one JSON object or up to 200 records as an array or JSONL. Omit the positional
record ID or upsert value for batches. Composite requests default to atomic
execution; `--allow-partial` opts out. Inspect per-item results even on HTTP 200.

All mutations, including rollback and Tooling checks, require a server-confirmed
sandbox or a host environment approval `BSF_PROD_WRITES=allow:<18-character-org-id>`.
Unknown and trial tiers are treated as production. Neither approval nor a flag
can override `read_only = true` or `allow_anonymous_apex = false` for anonymous
execution. No mutation is automatically replayed. On `OUTCOME_UNKNOWN`,
reconcile the intent ID in the local `intents` directory before resubmitting.

Exits: `0` success, `2` usage/config, `3` session, `4` safety/access,
`5` schema, `6` transport, `7` server, `8` partial/compile/test failure,
`10` `HANDOFF_TO_SF`, `77` unknown outcome. `1` and `101` are runtime errors.

### MCP over stdio

Launch `bsf mcp` with the target and credential environment set by the host.
`tools/list` advertises `bsf_ctx`, `bsf_schema`, `bsf_query`, `bsf_data`,
`bsf_code`, `bsf_apex` and `bsf_limits`. Example `tools/call` parameters:

```json
{"name":"bsf_query","arguments":{"command":"q","args":["--limit","5"],"input":"SELECT Id FROM Account"}}
```

Use `input` instead of stdin or files for SOQL, JSON/JSONL or anonymous Apex.
MCP cannot set a target, config or token source. Code paths are project-relative.
The text result is the CLI's compact envelope; `isError` indicates failure.

## Build

```sh
git clone https://github.com/WugFresh/bloodworks.git
cd bloodworks
```

Linux x64/arm64: install Python 3, curl, Git, Clang and LLD (18+ recommended,
Clang 18+ required on arm64). On macOS 15+ Apple Silicon use Xcode Command
Line Tools with Apple Clang 17+ and Python 3. From the checkout root:

```sh
bin=$(ops/toolchain/install-blood.sh) && export PATH="$bin:$PATH"
blood --version
blood pkg fetch
blood check --all-errors
blood lint
blood lint --dead
blood test --all-reaching
blood build bsf.main --release --lto=thin -o bsf
./bsf --version
./bsf --help
./bsf doctor --json
bash ops/release/build-unix.sh bsf
```

Windows x64 is experimental upstream. Use x64 PowerShell, Git, LLVM
(`clang.exe` 16+ and `lld-link.exe`), Visual Studio C++ Build Tools and the
Windows SDK. See [upstream prerequisites](https://github.com/anomalyco/blood/blob/v0.0.30/docs/windows-bootstrap.md).

```powershell
.\ops\toolchain\install-blood.ps1
blood --version
blood pkg fetch
blood build bsf.main --release --lto=thin -o bsf.exe
.\bsf.exe doctor --json
```

The installers verify the release archive against [pinned SHA-256 digests](ops/toolchain/toolchain.lock.json)
before extraction, including on cache hits. They print the tool directory and
support `GITHUB_PATH`. The PowerShell installer also updates the current
session. Override the default user-local location with `BLOOD_INSTALL_ROOT`
(use a dedicated directory). No persistent profile edits are required.

On Ubuntu, install `dbus-daemon gnome-keyring libsecret-tools`, `pytest` and
`tiktoken` for the isolated executable tests, then run
`BSF_BIN="$PWD/bsf" python3 -m pytest tests/invariants tests/test_bsf_e2e.py`.
The suite simulates `sf` and the curl wire boundary and starts a disposable
Secret Service. No org, login or access to your desktop keyring is required.

For reproducible Linux client measurements, see the [loopback benchmark
suite](ops/bench/README.md). It compares the official CLI with and without
`jq`, Bloodforce CLI and persistent MCP using only synthetic local fixtures.
Its separate personal Developer Edition seed generator is for functional
verification only, never benchmarking.

### Release checks

Pushes to `main` build affected apps without publishing. A new `<app>-v<version>`
tag at the `main` tip selects exactly one registered app and version. Alternatively,
dispatch **Build & Release Native EXEs** on `main` with `app=bsf` to create a
new tag after the checks pass. Use only one path per version. Keep `main`
unchanged until publication; never move a release tag.

Each native runner starts the packaged executable 21 times per command
(`--version`, `--help`, and for Bloodforce `doctor --json` with an isolated
`BSF_HOME`). Unix requires each raw median to be **below 5 ms**. Windows
interleaves 21 launches of `%SystemRoot%\System32\cmd.exe /d /c exit 0` and
requires `max(0, median_ms - windows_spawn_baseline_ms)` to be **below 8 ms**.
This control estimates host launch overhead, not application startup time.
The latency receipts retain the raw medians, the Windows control median and
each Windows `net_median_ms`. `SHA256SUMS.txt` covers all archives and receipts.

### Historical bootstrap startup snapshot

Linux x64 VM, thin-LTO release, 5,081,784 bytes. For each command, 31 new
processes with the executable's file pages evicted (`POSIX_FADV_DONTNEED`,
zero resident pages checked via `mincore`), timed through exit with output
captured, `BSF_HOME` unset. Shared system libraries and the OS were not reset.

| Command | Median | p95 |
| --- | ---: | ---: |
| `bsf --version` | 1.33 ms | 1.87 ms |
| `bsf --help` | 1.34 ms | 1.70 ms |
| `bsf doctor --json` | 1.38 ms | 1.86 ms |

These measurements describe the bootstrap on one machine, not a cross-platform
guarantee or a comparison with the Salesforce CLI.

## Architecture

| Location | Responsibility |
| --- | --- |
| [apps/bsf](apps/bsf) | Bloodforce CLI, stdio server, command handlers and tests |
| [pkg](pkg) | Shared `wug_cli`, `wug_vault`, `sfdc_core`, `sfdc_api`, `sfdc_project` libraries |
| [workspace.blood](workspace.blood) | Compiler pin, member discovery and reviewed transitive grants |
| [ops/toolchain](ops/toolchain) | Reproducible compiler installation |
| [ops/scaffold](ops/scaffold) | `python3 ops/scaffold/new_app.py hello` creates and checks a standalone app |

Apps share libraries, never sibling executables. To build a generated app use
`blood build hello.main --release`. Inside a member, `blood build --release`
uses its declared entry. See [AGENTS.md](AGENTS.md) for development rules.

## Security and licensing

Networked builds must use `crypto.awslc` and `tls.awslc` over pure-Blood
`*.Unaudited` providers. **Blood 0.0.30's crypto and TLS bindings are themselves
unaudited.** [Upstream warns against production use](https://github.com/anomalyco/blood/releases/tag/v0.0.30).
Provider selection is not a security audit. Do not use production credentials.
The executable links the two native providers through `sfdc_core.Native`.

Licensed under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) and
[third-party notices](THIRD_PARTY_NOTICES.md) for attribution and trademark terms.
Bloodforce is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Salesforce, Inc.
