# Shared libraries

One directory per package. The workspace discovers `pkg/*` automatically.
Create libraries here only when an app needs them. Depend on other libraries by
manifest name (for example, `Dep { name: "wug_cli" }`), never on `apps/*`.
Keep host capabilities explicit and expose services instead of wiring a live host.
