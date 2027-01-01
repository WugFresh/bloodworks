# Wug Fresh native tools

Independent executables built with [Blood 0.0.30](https://github.com/anomalyco/blood/releases/tag/v0.0.30).
Each app ships its own binary, without a Node runtime or plugin loader.

## Bloodforce (`bsf`)

Bloodforce is an independent native CLI for Salesforce orgs, designed first for
AI coding agents. Its design goals are compact structured results, progressive
schema inspection, precise error locations, preview-first writes and matching
CLI and MCP behavior.

**Available in the 0.1.0 bootstrap:** `--help`, `--version` and `doctor --json`.
There is no login, org access, deployment or MCP server yet. Doctor reports
local bootstrap information only. With `BSF_HOME` set to a nonempty directory
path it creates the directory if necessary, initializes `state.db` in SQLite
WAL mode and ensures the empty `bsf_meta` table exists. With the variable unset
it does not open a database. No Salesforce configuration is read or changed.

## Build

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

### Startup snapshot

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
| [apps/bsf](apps/bsf) | Bloodforce entry point, offline diagnostics and deterministic tests |
| [pkg](pkg) | Shared libraries only; planned `wug_cli`, `wug_vault`, `sfdc_core`, `sfdc_api`, `sfdc_project` |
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
The bootstrap is offline and does not link either provider.

Licensed under [Apache-2.0](LICENSE). See [NOTICE](NOTICE) and
[third-party notices](THIRD_PARTY_NOTICES.md) for attribution and trademark terms.
Bloodforce is an independent open-source project and is not affiliated with, endorsed by, or sponsored by Salesforce, Inc.
