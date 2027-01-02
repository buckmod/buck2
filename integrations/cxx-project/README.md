# C/C++ projects for editors

`cxx-project` asks Buck2 which targets own a file, which commands apply to
each translation unit and which named modules each target can import.
For example, an application depends on `facade`, which depends on `math`.
Changing the second edge from `deps` to `exported_deps` lets the application
import `math` directly. The compiler arguments can stay identical. An editor
needs the configured graph to see this change.

## Query a workspace

Use Python 3 and a Buck2 executable that bundles this branch's Prelude.
Run the helper from the project root. It uses `./buck2` by default. Pass
`--buck2 /path/to/buck2` before the subcommand to select another executable.

```sh
CXX_PROJECT=/path/to/buck2/integrations/cxx-project/cxx-project
"$CXX_PROJECT" develop --file app/main.cc
"$CXX_PROJECT" develop --buildfile app/BUCK
"$CXX_PROJECT" -m release -m no_rtti develop --targets root//app:app
"$CXX_PROJECT" develop --metadata-only --targets root//app:app root//tests:unit
"$CXX_PROJECT" check --file app/main.cc
```

Use one selector per request. A file selects its direct owners in the active
configuration. A build file selects C/C++ rules and forwarding aliases in
that package. Discovery covers `cxx_library`, `prebuilt_cxx_library`,
`cxx_binary`, `cxx_test`, `cxx_module` and `cxx_module_binary`. To analyze a
header in an application's context, select the application explicitly.
Use cell-qualified labels such as `root//app:app` because BXL resolves
target expressions from the Prelude cell.

`develop` writes a JSON project to stdout. By default Buck2 prepares the
sources, headers and command inputs locally. A failed generator fails the
request. With `--metadata-only`, the project can refer to files that have
yet to be built. Both modes use the module declarations so that discovery
still works while the user edits an incomplete import.

`check` requests the native `[check]` outputs of the selected roots that have
translation units. A file request checks the entire owning targets. On
success, `diagnostics` maps each requested configured target ID to an array
of absolute output paths. Compiler and build failures go to stderr and
return a nonzero status. The selected toolchain must support `[check]`.

## Integrate an editor

The discovery interface follows the request pattern of `rust-project`.
Pass a single JSON argument and read one JSON object per stdout line.

```sh
"$CXX_PROJECT" develop-json '{"path":"app/main.cc"}'
"$CXX_PROJECT" develop-json '{"buildfile":"app/BUCK"}'
"$CXX_PROJECT" develop-json '{"targets":["root//app:app"]}'
```

A `progress` event carries a `message`. A `finished` event carries the
complete C/C++ model in `project`. On failure, the helper emits an `error`
event with an `error` string and exits with a nonzero status. Use the
`kind` field to distinguish these events. The editor owns the active
snapshot and can retain it if a refresh fails.

Version 1 has the following fields.

| Field | Meaning |
| --- | --- |
| `version` | Integer schema version. |
| `directory` | Absolute working directory for the commands. |
| `roots` | Requested configured IDs mapped to their actual providers' configured IDs. An alias can change both the target and its configuration. |
| `targets` | Configured ID to target record, including transitive C/C++ dependencies. Treat the keys as opaque. |
| `buildfiles` | Absolute paths of build definitions and loaded Starlark files reported by Buck2, excluding the Prelude cell. |
| `codegen_inputs` | Absolute paths of declared source inputs to the targets that generate headers and sources, including transitive target dependencies outside the Prelude cell. |

Watch `buildfiles` and `codegen_inputs` and repeat the project query when a
file changes. Buck2 decides which generators to run. Check the contents of
the returned `generated` files even when the JSON is identical. A generated
header can change at a fixed path while every compiler argument stays the same.

The input list includes candidate branches of dynamic generators. It follows
`target_deps()`, so changes to execution tools and toolchains can require a
manual refresh. New files matching a glob also need a separate directory watch
or a refresh.

Each record has a display `label`, `rule` and `buildfile`. Follow the IDs
in `deps` and `exported_deps` to reach other records. A label alone can
identify several records when a dependency is built for multiple platforms.

* `contexts` groups translation units by compiler invocation. For each unit
  in `context.units`, concatenate `context.arguments` and `unit.arguments`
  as argv. The prefix includes the compiler and the suffix includes the
  source. Keep `context.compiler_type` and `unit.file` with each occurrence.
  One file may have several sets of flags within the same target.
* `headers`, `exported_headers` and `raw_headers` list declared file paths.
  `generated` identifies generated sources and headers among these files
  and the translation units. A header-only target can have empty `contexts`.
* `modules` lists the target's own primary names. `imports` maps permitted
  external project module names to the IDs of their producers. `exports`
  maps names available to direct consumers to those IDs. The editor resolves
  actual imports, partitions and standard library modules, and builds its
  own module files. Module commands omit Buck2's scan-dependent flags.

Refresh the same roots with the same modifiers when a watched build file
changes. Also refresh on configuration, lockfile or toolchain changes and
when a file addition or removal can affect a glob. Requery a newly opened
file if the current snapshot has no context for it.

### Use clice initialization options

For a project made up of named module rules with one context per file,
an LSP client can pass the following JSON as `initializationOptions` when
starting clice.

```sh
"$CXX_PROJECT" develop --targets root//app:app |
  jq '{rules: [.targets[].contexts[] | {patterns: [.units[].file], default_command: .arguments}]}'
```

clice appends the source to the command and builds its own module files.
These rules only convey compiler arguments. To enforce import visibility
use `check`. An editor that switches between configurations for the same
file needs to retain the configured graph.

## Call BXL directly

The project entry point prints the absolute path to the snapshot in
`buck-out`. Read that file as JSON. Pass `--materialize false` for a
metadata-only query. The check entry point prints its JSON result directly.

For a save in a project loaded with explicit roots, pass both `--file` and
`--targets` to the check entry point. Buck2 looks up the file's owners
within the configured dependency graph of those roots. This preserves the
configuration selected by an alias or a transition. Pass the same modifiers
as the project query. Read the diagnostic files only on success. On failure,
read stderr because the files may still contain an earlier run's warnings.

```sh
./buck2 bxl prelude//cxx/ide.bxl:project -m release -- --targets root//app:app
./buck2 bxl prelude//cxx/ide.bxl:check -m release -- --file "$PWD/app/main.cc" --targets root//app:app
./buck2 bxl prelude//cxx/ide.bxl:project -- --file "$PWD/app/main.cc" --materialize false
./buck2 bxl prelude//cxx/ide.bxl:check -- --buildfile "$PWD/app/BUCK"
```
