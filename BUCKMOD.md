# Buck2 for Buckmod workspaces

The Buck2 binary includes both [Prelude](prelude) and the [Buckmod resolver](buckmod).
Build the client and run the Linux regression suites from the repository root.

```sh
python3 tools/buckmod/regression.py
```

Use Python 3.11 or newer, rustup with stable Rust and the toolchain in
`rust-toolchain.toml`, and both C++ toolchains. The module tests use
Clang with clang-scan-deps, LLD, LLVM and libc++, GCC with libstdc++,
and GNU binutils. Install the standard library module sources for both
compilers. The [regression workflow](.github/workflows/buckmod-regression.yml)
lists the Fedora packages and runs the same command on pushes to
`buckmod` and dated branches, pull requests and manual dispatches.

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
* The root project supplies `toolchains//:cxx`, `toolchains//:modules`
  and `toolchains//:python_bootstrap`. Every library builds against the
  consuming project's configured toolchains. Its development dependencies,
  SDK pins and command aliases stay local to its standalone checkout.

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

### Inspect a dependency's build interface

Use `buck2 mod inspect NAME` when you need a label to depend on or a
dependency you can replace. Pass the alias in the root's `deps` or
`dev_deps`, or the package identity from `mod graph`.

```sh
./buck2 mod inspect regex
./buck2 mod inspect buckmod/re2 --targets
./buck2 mod inspect acme/codec --bindings
./buck2 mod inspect acme/codec --json
```

For `deps = {"regex": "buckmod/re2@2026.12.8.1"}`, the first two commands
show `regex//:re2`. The full report includes rule names. `--targets` prints
one label per line for ordinary rules with unrestricted public visibility,
including inherited package restrictions. When several aliases refer to the
same package, passing an alias selects it. Passing the identity selects the
first alias in lexical order. Transitive dependencies have only canonical
labels for CLI queries. Declare a direct dependency to use one in a root BUCK
file. Use `./buck2 targets regex//...` to see every rule in the cell.

Buckmod maps the package identity `owner/package` to the canonical cell
`owner.package`. Dots in package names stay intact. For example,
`buckmod/boost.asio` becomes `buckmod.boost.asio`. Unqualified names
keep their spelling. Resolution fails if two packages or a package and
a workspace cell claim the same cell name.

Binding keys always use canonical labels such as `acme.codec//:compression`.
A private
[`bindable_alias`](docs/concepts/buckconfig.md#label_bindings) in a transitive
dependency can still accept a root binding. `--bindings` shows the declared
dependency and any workspace override, including one supplied by `--bind`.
The report describes the unconfigured edge. Use `cquery` to evaluate
`select()` for a specific build.

`mod graph`, `mod explain` and `mod inspect` accept `--json`. The first two
read only the locked graph. Inspection also loads the selected cell's BUCK
files and their Starlark imports, which can fetch external cells. It runs
no build actions and leaves the lock unchanged.

## Release records

Run `./buckmod sync` after editing `MODULE.bzl`. The CLI starts with
`buck2 mod resolve --report-missing`. If all records are available, Buck2
installs the lock and leaves stdout empty. Otherwise it keeps the current
lock and writes a JSON request such as `{"missing":["acme/log@1"]}`.
Both outcomes return success. Other errors fail the command.

The request lists the missing releases reachable through known records,
including public requirements hidden by root overrides. Further transitive
dependencies can appear when the requested records arrive. The CLI supplies
one verified snapshot for the retry and checks the installed lock with
`buck2 mod check`. Buck2 resolves the graph independently of Registry URLs.

When a workspace needs an exact release that its locks do not supply,
`buck2 mod resolve --records FILE` takes a project-relative JSON file.
Each key contains a package identity and an exact version. Each value
is a `ReleaseRecord`. A registry client or a local tool can supply this
map in one invocation.

```json
{
  "acme/log@1": {
    "url": "https://example.org/log-1.tar.gz",
    "sha256": "0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef",
    "strip_prefix": "log-1",
    "deps": {"wire": "acme/codec@2"},
    "platform": ["prelude"]
  },
  "acme/codec@2": {
    "git": "https://example.org/codec.git",
    "commit": "0123456789abcdef0123456789abcdef01234567"
  }
}
```

Use `url` and `sha256` with an optional `strip_prefix` for archives, or
`git` and `commit` for Git trees. A root `checkout()` can supply local
files for a metadata-only record. The optional `deps` map binds aliases
to exact requirements. The optional `platform` list names infrastructure
cells the package imports. Buck2 rejects unknown fields on reachable
records. Catalog clients own discovery metadata and transport.

[Release lookup](buckmod/internal/closure.bzl) combines the existing
lock, the public records of direct sources and the import. Supply every
missing record needed by the public and workspace graphs. Conflicting
definitions of a requested key fail resolution. Unrelated keys stay
out of the lock. Subsequent resolutions can replay the locked records.

## Named modules

See the [rule reference](tools/buckmod/docs/reference.md),
[architecture](tools/buckmod/docs/architecture.md),
[upgrade guide](tools/buckmod/docs/upgrading-buck2.md) and
[workspace skill](.agents/skills/buck2-cpp/SKILL.md). These describe the
fork's native providers. Upstream Buck2 projects can use the separate
[rules_cppm](https://github.com/buckmod/rules_cppm) cell.

Declare `cxx_module` and `cxx_module_binary` in BUCK files. Macros call
`native.cxx_module` and `native.cxx_module_binary`. The
[rule specifications](prelude/cxx/modules/rules.bzl) register with the
[C++ rule family](prelude/cxx/rules.bzl). A library can provide multiple
primary interfaces. List each primary in `modules` or use `module` for
a single name that differs from the target name.

```python
cxx_module(
    name = "math",
    srcs = ["math.cppm", "square.cc"],
    deps = [":native"],
)
cxx_module_binary(name = "app", srcs = ["main.cc"], deps = [":math"])
```

The module planner declares an object per translation unit during analysis.
It reads P1689 scans in dynamic actions and supplies each compile with the
required BMI closure. `exported_deps` forwards names. Private imports can
supply files for deserialization while staying hidden from direct import.
The configured `prelude//cxx/modules:std` and `:std.compat` targets build
on demand.

Each `CxxCompiledUnit` pairs a source command and its output. The native
C++ constructors consume the complete set in place of scheduling a second
compile. Libraries supply PIC objects shared by static and dynamic outputs.
This keeps object stripping, compilation databases, diagnostics, debug
artifacts and coverage in the native pipeline. Raw linker inputs such as
Swift objects still use `extra_link_input`.

## C/C++ editor integration

Use [cxx-project](integrations/cxx-project/README.md) to discover the
configured targets that own a file, prepare editor inputs and run native
syntax checks. The project keeps per-source arguments, dependency edges
and named module visibility together. Editors can also call
[`prelude//cxx/ide.bxl:project`](prelude/cxx/ide.bxl) directly.

## Rust and C++ linking

Set `advanced_unstable_linking = True` and `nightly_features = False` on
`system_rust_toolchain` to link a Rust crate graph through the C++ linker
with stable rustc. Both Rust and C++ programs can use the same libraries.
For a C++ application, start with `link_style = "static_pic"` on the
executable and keep allocator ownership explicit at FFI boundaries.
See [native Rust and C++ linking](tools/buckmod/docs/rust-interop.md) for
the Stable and Nightly tradeoffs, shared libraries and compiler settings.

## Maintain the branch

The upstream baseline is `meta/buck2` tag `2027-01-01`. Merge a reviewed
upstream revision into `buckmod`, keeping changes to cell loading, the
client, the bundled resolver and Prelude separate.

Edit the resolver in [`buckmod/`](buckmod). [The native command](app/buck2_client/src/commands/module.rs)
invokes [`mod.bxl`](buckmod/mod.bxl). The [bundle build](app/buck2_external_cells_bundled/build.rs)
tracks that directory, so rebuild the executable after editing Starlark.
The [regression runner](tools/buckmod/regression.py) builds the binary
once for all selected integration tests. Use `--buck2` to test a specific
binary and repeat `--suite` to select groups. Each integration test starts
a temporary workspace with its own Buck2 daemon.

| Suite | What it checks |
| --- | --- |
| `unit` | Rust libraries for cells and rule declarations, standard module manifests and the release launcher |
| `cells` | Offline archive reuse, alias invalidation, configured bindings and visibility |
| `commands` | BXL aliases and file tracking, [resolver tests](tools/buckmod/resolve.bxl), lock compatibility and module commands |
| `cpp` | Local and Git dependencies, module visibility, incremental compilation, debug inputs, coverage and ThinLTO |
| `ide` | Configured projects, generator inputs, dynamic output selection and syntax checks |
| `rust` | Stable, bundled and nightly Rust linking, including the stable compiler arguments and environment |
| `clice` | Optional LSP session covering generated symbols, open document diagnostics and header saves |

The default run includes the first six suites. Supply `--clice` or set
`CLICE_EXECUTABLE` to include a clice build with native Buck2 support.
With explicit suite selection, include `--suite clice` to run that session.

```sh
python3 tools/buckmod/regression.py --suite cells --suite commands
python3 tools/buckmod/regression.py --buck2 target/debug/buck2 --suite ide --suite clice --clice /path/to/clice
```

For a compiler installed outside `/usr`, run the module test directly with
`BUCK2=/path/to/buck2 python3 tools/buckmod/modules.py -c smoke.prefix=/path/to/compiler`.
Add `-c smoke.compiler=gcc` for GCC. The release workflow runs a smaller
set of checks on each target platform before packaging.

## Publish and install a release

Tag the tested commit on `buckmod` as `YYYY-MM-DD.N`. The date identifies
the upstream baseline and `N` starts at one for each baseline.
[The release workflow](.github/workflows/buckmod-release.yml) builds the
tagged source on Linux x86_64, Linux ARM64 and macOS ARM64, exercises cells
and module commands, and publishes the three archives and one launcher to
[GitHub Releases](https://github.com/buckmod/buck2/releases).
Each archive includes the build commit in `share/buck2.commit`.
Use a new revision for every change to published bytes.

Install [DotSlash](https://dotslash-cli.com/docs/installation/) on the host.
From a consuming project, download the launcher for a specific release.

```sh
tag=2026-12-15.2
curl -fLsS "https://github.com/buckmod/buck2/releases/download/$tag/buck2" -o buck2
chmod +x buck2
./buck2 --version
./buck2 mod check
```

Commit the executable `buck2` file. It pins the download URL, size and SHA-256
of each archive. DotSlash caches the matching binary on first use. When
upgrading, review any changes from `./buckmod sync` with the launcher.
