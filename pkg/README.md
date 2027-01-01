# Shared libraries

One directory per package. The workspace discovers `pkg/*` automatically.
Create libraries here only when an app needs them. Depend on other libraries by
manifest name (for example, `Dep { name: "wug_cli" }`), never on `apps/*`.
Keep host capabilities explicit and expose services instead of wiring a live host.

## Bloodforce host integration

The [Bloodforce host](../apps/bsf) wires these libraries for CLI and MCP. The Blood
0.0.30 AWS-LC bindings are experimental and unaudited. Use synthetic data only.

1. Use `wug_cli.catalog()` for dispatch, help and tool discovery. Pass only
   sanitized diagnostics to `failure`; construct remediation with typed hints.
   Keep runtime exits 1 and 101 out of application results.
2. Load the [project lens](../bloodforce.example.toml) with
   `sfdc_project.load_lens`. Propagate parse errors. A local override cannot
   lift a read-only veto. Key schema cache entries by the confirmed principal,
   not the target alias; `hidden_fields` curates output, not permissions.
3. Keep one `wug_vault.SessionProvider` per host. Provide `MemoryOnly` or
   `SystemKeyring` (opt-in Linux Secret Service). Supply a
   private absolute lock directory. Explicit stdin or `BSF_ACCESS_TOKEN_FILE`
   inputs require `BSF_INSTANCE_URL`, bypass caching and never fall back to
   `sf`. Use stdin where file mode 0600 cannot be verified.
4. At the application root, provide `std.sys.Host`, `sfdc_core.Native` and
   `sfdc_core.SalesCloud`. Provide `sfdc_core.Bound(session, target)` around
   `sfdc_api` calls so multiple requests can share one client. Set the target's
   lens and a private, host-local journal directory. An empty target org ID
   allows only the identity query. Bind the confirmed 18-character ID before
   other requests. Only the parent environment can approve production writes
   (`BSF_PROD_WRITES=allow:<orgId>`); this never overrides read-only. For
   TLS 1.2 proxy compatibility the host can opt into `BSF_TRANSPORT=curl`.
5. Use `QueryOptions.from_lens` and reserve room for the output envelope.
   On 401, pass the rejected generation to `refresh_after_401` once. Never
   automatically replay mutations, including anonymous Apex. For exit 77,
   reconcile the intent ID with the org before deciding whether to resubmit.
   Wipe each returned session and clear the provider on shutdown.

Run `blood test --all-reaching` from the workspace root. Tests use stubs and
simulated hosts; the signing test also needs `openssl` on PATH to generate a
throwaway key in memory. No Salesforce login is required.
