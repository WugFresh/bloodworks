# bloodworks agent guide

This is the authoritative rule index for all assistants. Read the first five
rules for every task and the last one when working with Blood.

1. [Codebase map](.cursor/rules/00-codebase-map.mdc)
2. [Architecture boundaries](.cursor/rules/architecture_boundaries.mdc)
3. [File size discipline](.cursor/rules/file_size_discipline.mdc)
4. [Commit workflow](.cursor/rules/commit_workflow.mdc)
5. [Security and crypto](.cursor/rules/security_and_crypto.mdc)
6. [Blood idioms](.cursor/rules/blood_idioms.mdc)

## Working agreements

- Keep the T shape: standalone `apps/*` depend on reusable `pkg/*`, never
  on sibling apps. Libraries cannot reference apps. Names are independent of
  the repository name. The first executable is Bloodforce (`bsf`).
- Design for agents first: stable compact output, clean stdout, diagnostics
  with actionable spans, bounded results, CLI/MCP parity, explicit approval
  before production mutations. Never emit a credential.
- Require `crypto.awslc` + `tls.awslc` for secure network paths. Guard
  production mutations by default (`E_PROD_WRITE_BLOCKED`) unless explicitly
  approved per 18-character Org ID via `BSF_PROD_WRITES=allow:<org-id>`.
- Use the suite's commit subject format `<area> - <subarea> - <imperative>`.
  Review staged changes and run the checks below before committing.
- Keep this index one-to-one with the rule files. Keep `CLAUDE.md` a one-line
  adapter. See the [Blood reference](.cursor/skills/blood/SKILL.md) and
  [setup instructions](README.md).

## Verification from the workspace root

```sh
blood check --all-errors
blood lint
blood lint --dead
blood test --all-reaching
blood build bsf.main --release --lto=thin -o bsf
```

Also run the affected executable and check exit status, stdout and stderr.
Use only synthetic state and offline fixtures. Do not use a live Salesforce org.
