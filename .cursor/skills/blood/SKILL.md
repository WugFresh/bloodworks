---
name: blood
description: Build, inspect, test and troubleshoot native apps and libraries with Blood 0.0.30 in this workspace.
---

# Blood 0.0.30

Use the installed compiler as the source of truth. The language is pre-alpha;
do not mix examples from different tags. See `AGENTS.md` for project rules.

## Start from the workspace root

1. Verify `blood --version` starts with `blood 0.0.30`. If needed, run the
   repository installer as documented in `README.md`. Don't use `blood update`
   or override `BLOOD_TOOLCHAIN` to bypass the pin.
2. `blood pkg fetch` verifies the lock. Inspect `blood pkg graph`, `blood map`
   and the target manifest. Check `blood guide packages` / `blood guide effects`.
3. Before implementing an API, try `blood pkg search`, `blood pkg show NAME`
   and `blood show --sig --docs SYMBOL`. The last command sees the standard
   store, workspace and fetched dependencies, not arbitrary catalog entries.
   For exhaustive names, search the installed `share/skill/{std,pkg}.sig`
   (`share/blood/skill/` on Windows). These are signature lists, not source.

## Manifests and names

`Workspace { toolchain: "0.0.30", members: ["pkg/*", "apps/*"] }` discovers one
level. Put transitive grants in the workspace, never in a member. Example:

```blood
Package {
    name: "hello"
    version: "0.1.0"
    entry: "hello.main"
    src: "src"
    caps: [.Env, .Stdio]
}
```

Libraries omit `entry`. Use `deps: [Dep { name: "wug_cli" }]` for a workspace
library when present. `Dep { name: "csv", source: .Blood }` fetches the
compiler's release tag, not a preinstalled library. Preview requests from
inside the member with `blood pkg add csv --dry-run`. Limit `caps` on both
ends. If prompted for a `Grant`, review its full `via` chain and approvals.
Use `blood pkg lock` and review the root `package.lock` diff. `test_deps`
is separate. Never treat new FFI, callbacks or grants as lint fixes.

## Executables and tests

```blood
namespace hello

pub fn main() -> u8 needs { std.sys.Env, std.sys.Stdio } fails { std.sys.IoError } {
    let args = std.os.args()
    if args.len() == 1 && args[0] == "--version" {
        std.sys.Stdio.write_out("hello 0.1.0\n")?
        return 0
    }
    std.sys.Stdio.eprintln("usage: hello --version")
    2
}

test "version" {
    provide { std.sys.Env.Test, std.sys.Stdio.Capture } {
        std.sys.Env.Test.push_arg("--version")
        assert main()? == 0
        assert std.sys.Stdio.Capture.stdout_text()? == "hello 0.1.0\n"
    }
}
```

- Prefer sibling `*_tests.blood` files in the same namespace. `std.sys.Env.arg(0)`
  is the first argument after the program name. Use `if value is .Some(v)`.
  `?` propagates failure; `??` supplies a fallback. Use typed errors rather
  than forwarding raw responses or paths to stderr.
- Borrow by default. Use `move` for ownership transfer, `mut` for mutation;
  don't retain a slice into a local or rebind the owner while borrowed.
- `cli.Command` is a built-in trait (not a package). `std.Json` is the
  serialization trait; `std.json.Cursor.new(bytes)` reads incrementally.
  Use `std.Redacted.new(value)` to avoid accidental display, not as a vault.
- File-backed `sql.sqlite.Open(path, .{})` provides `sql.Db` and
  `sql.sqlite.Sqlite`, needs Fs, Clock and Random and can fail with `sql.Error`.
  Verify `sql.sqlite.Sqlite.pragma_str("journal_mode")?` reports `"wal"`.
  For deterministic tests use `std.sys.MemFs`, `std.sys.Clock.Fixed` and
  `std.sys.Random.Fixed`. `std.test.MemFs` is a data type, not a layer.
- For future HTTPS calls, review the security rule first. Use an authorized
  root `provide { crypto.awslc.Sys, crypto.awslc.Live, tls.awslc.Sys, tls.awslc.Live }`
  around functions needing `crypto.Crypto` / `tls.Tls`. Both providers require
  `allow_ffi: true`; none are needed for the local bootstrap. `http.Client.Live`
  additionally needs host services, `http.HostLookup` and `std.tasks.Tasks`.
  Prefer `http.Client.Stub` in tests. 0.0.30 `jwt.Algorithm` has no RS256.

## Validate

`blood check --all-errors`, `blood lint`, `blood lint --dead`, `blood test`
and `blood test --all-reaching` run at the workspace root. `BLOOD_NO_VERDICT_CACHE=1`
forces a fresh test verdict. Use `blood build bsf.main --release --lto=thin -o bsf`
or `cd apps/bsf` then `blood build --release`. `--emit ir -o DIR` emits shards.
Verify the actual process, not just compilation, including wrong arguments,
JSON cleanliness, exit status and next invocation against the same state.
