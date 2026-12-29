# Buck2 for Buckmod workspaces

Build the `buckmod` branch with the Rust toolchain pinned in this checkout.
The binary includes both [Prelude](prelude) and the [Buckmod resolver](buckmod).
A single Git revision identifies the client, the resolver and all native rules.

```sh
cargo build --locked --bin buck2
export BUCK2="$PWD/target/debug/buck2"
python3 tools/buckmod/verify.py "$BUCK2"
python3 tools/buckmod/verify_commands.py "$BUCK2"
```

## Workspace boundaries

* The root maps `buckmod` and `prelude` as bundled cells. `buck2 mod resolve`
  reads the root manifest and producer locks, then writes
  `.buckconfig.d/modules.lock`. Check that file into the project and use
  `buck2 mod check` to detect drift. `mod graph` and `mod explain` show
  the locked dependency graph. The [resolver data model](https://github.com/buckmod/buckmod/blob/main/docs/data-model.md)
  describes the public and workspace records. The registry client handles
  discovery and supplies exact release records through `mod resolve --records`.
* Git and SHA-256 pinned HTTP archives supply external cells. Strict cell
  mappings scope names to direct dependencies. The CLI accepts canonical
  labels for inspecting transitive cells. The root controls `[bxl_aliases]`.

## Module declarations and inspection

The root `MODULE.bzl` runs in an isolated Starlark environment. Bind values
before a final `module(...)` call. The evaluator predeclares `module`,
`git`, `archive`, `local` and `checkout`. A fresh project can start with
`module("app")`. The declaration cannot load files or read Buck configuration.

Only the bundled `resolve` and `check` entry points have `ctx.module_sources`.
They read producer locks through tracked local reads and external cell
delegates. `mod graph` and `mod explain` use the installed graph even in a
cold checkout. Run `mod check` to compare it with current inputs.

The client rechecks the manifest, optional records and previous lock before
atomic replacement. If malformed configuration blocks startup, `buck2 mod
recover` saves the lock as `modules.lock.bak` before starting any daemon.
Restore a known good version or resolve again with the required records.

## Maintain the branch

The upstream baseline is `meta/buck2` tag `2026-12-15`. Merge a reviewed
upstream revision into `buckmod`, keeping changes to cell loading, the
client, the bundled resolver and Prelude separate. When updating Buckmod,
run `python3 tools/buckmod/sync.py ../buckmod` from this checkout. Review
the diff under `buckmod/` and rebuild. Run the tests above and
`python3 ../buckmod/tools/check_bundle.py "$BUCK2"` before pinning the
fork commit in the [clangup distribution workflow](https://github.com/buckmod/clangup/tree/main/tools/buck2).
