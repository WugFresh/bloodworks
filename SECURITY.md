# Bloodforce security boundaries

Bloodforce (`bsf`) transmits zero telemetry and connects exclusively to your
configured Salesforce org over HTTPS. Native transport uses TLS 1.3 through
`crypto.awslc` and `tls.awslc` (AWS-LC). When TLS 1.2 or an HTTPS proxy is
required, set `BSF_TRANSPORT=curl` to use your system `curl` executable and OS
trust store. Both paths validate Salesforce origins, reject HTTP redirects, and
keep credentials out of command-line arguments.

Run `bsf`, `sf`, `curl`, and any OS credential helper only on a trusted host.
Keep the project directory, local cache, `PATH`, and environment variables
under your control. Never place credentials in command-line arguments,
`bloodforce.toml`, SQLite, or bug reports. Explicit file inputs require a
private regular file (`0600` on POSIX). Credential buffers are zeroized after
use; this does not guarantee erasure of copies held by child processes, OS
buffers, or crash dumps.

## Session delegation & MCP boundary

`bsf` never edits or reads `sf` credential files directly. The session bridge
delegates authentication to `sf`, which owns its refresh lifecycle. When
`sf org display` redacts the access token, the fallback lookup targets the
validated username rather than a mutable alias or default. Both subprocess
calls capture `stdout` in memory under an OS lock, discard `stderr`, and fail
closed on timeouts or ambiguous output. Optional Linux Secret Service caching
(`BSF_SESSION_CACHE=keyring`) reuses short-lived access sessions for up to 90
minutes.

Treat the host environment as the security authority. `bsf mcp` never accepts
target overrides, credential flags, file-input flags, or config-path overrides
from MCP tool callers. It can read project-relative Apex source files inside
the workspace. Only connect `bsf mcp` to trusted local MCP hosts, and prefer
least-privileged Salesforce principals or `read_only = true` org policies when
appropriate.

## Local caches & the org write firewall

Identity verification metadata is stored separately from credentials and holds
no bearer tokens. On POSIX hosts with private `0700` / single-link `0600`
modes, the CLI caches HMAC-SHA-256-sealed `(origin, org, tier, user, version)`
bindings for up to five minutes; `bsf mcp` keeps the binding in memory only.
Use `--refresh` to force live re-verification; `401` and `403` responses evict
cached bindings.

Cached metadata never authorizes a mutation. Before every write, Tooling
compile check, or anonymous Apex call, `bsf` verifies the target org's
`Organization` record (`Id` and `IsSandbox`) live against Salesforce:

- **Sandboxes & Scratch Orgs (`IsSandbox = true`):** Writes are permitted unless
  vetoed by `read_only = true` in `bloodforce.toml`.
- **Production & Developer Edition (`IsSandbox = false`):** Reads work by
  default; writes are blocked (`E_PROD_WRITE_BLOCKED`) unless the host
  environment explicitly sets `BSF_PROD_WRITES=allow:<18-char-org-id>` for that
  exact 18-character Org ID. Neither flags nor `BSF_PROD_WRITES` can override
  `read_only = true` or `allow_anonymous_apex = false` in `bloodforce.toml`.

The write firewall prevents accidental agent or human writes; it is not an OS
sandbox against a local process that can modify environment variables, edit
local config files, or invoke `sf` directly. Treat org records, debug logs, and
schema metadata as untrusted data. Only `error.next` contains template-built
command suggestions; `HANDOFF_TO_SF` commands are never executed automatically
by `bsf`. Savepoint rollback (`--rollback`) does not undo external callouts or
platform side effects outside database transactions. On `OUTCOME_UNKNOWN` (exit
`77`), reconcile the recorded `intentId` in the local `intents` directory
against the org rather than replaying a mutation blindly.

## Private vulnerability reporting

[Report a vulnerability privately](https://github.com/WugFresh/bloodworks/security/advisories/new)
through GitHub Security Advisories. Do not open public issues for suspected
security vulnerabilities. Include the platform, `bsf` version, and a minimal
synthetic reproducer — never include live credentials, session tokens, or
customer PII in a report.
