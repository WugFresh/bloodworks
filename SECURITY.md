# Bloodforce security boundaries

Use disposable test orgs and synthetic data. Blood 0.0.30 and its AWS-LC
crypto and TLS bindings are experimental, pre-audit software. Native TLS
requires TLS 1.3. The optional curl backend uses a separate system trust
store and process. Neither path makes this a production credential manager.
Windows support is experimental.

Run the executable, `sf`, `curl`, and the optional Linux Secret Service only
on a trusted host. Keep the project, local cache, PATH and environment under
your control. No secret belongs in arguments, configuration, SQLite or a
report. File inputs require a private regular file for credentials. Explicit
credential buffers are wiped after use; this is not a guarantee that every
copy in a library, child process, OS buffer or crash dump is erased.

`bsf` does not edit Salesforce CLI state. The bridge delegates authentication
to `sf`, which controls its own state. When display redacts the token, the
second command targets the validated username, not a mutable alias or
default. Both commands capture stdout in memory, discard stderr and reject
timeouts, process failures and ambiguous results. Linux keyring persistence is opt-in;
entries have a maximum 90-minute reuse interval, not a remote revocation
guarantee. Treat the host environment as authority. The server does not
accept credentials, file input flags or config overrides from MCP clients.
It can read Apex source paths in the selected project. Never expose stdio
to an untrusted client. Use a read-only org policy and least-privileged
Salesforce principal when granting an agent access.

Identity metadata is separate from credential storage. The CLI checks for
a private `0700` directory and a single-link `0600` SQLite file before
reuse; otherwise it verifies live. MCP reuses only in memory. HMAC-SHA-256
tags bind the origin and access session to the verified org, tier, version,
optional principal and original timestamp. Treat this local metadata as
sensitive. Hits do not extend the five-minute lifetime. A cached read does
not prove current authorization: use `--refresh` to force verification.
Unauthorized responses trigger eviction; local storage failures may prevent
deletion. No cache hit authorizes a write. The transport rechecks the org
and applies the host firewall before every mutation, including anonymous Apex.

The write firewall is a guardrail, not a sandbox against an actor who can
change the host environment, edit policy files or invoke other programs.
Treat queries, logs, metadata and diagnostics as potentially sensitive and
untrusted. Only `next` contains template-built suggestions; review them
before execution. `sf` handoffs are never executed by Bloodforce and are
outside its firewall. Rollback cannot undo external effects. Reconcile
ambiguous sends with the org rather than retrying them automatically.

## Private vulnerability reporting

[Report a vulnerability privately](https://github.com/WugFresh/bloodworks/security/advisories/new)
through GitHub. Never use public issues for suspected security defects.
Include a synthetic reproducer, platform and version; omit credentials and org data.
