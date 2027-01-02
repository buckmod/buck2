---
name: buck2-cpp
description: Build, test, configure, and diagnose C++ named modules in the Buckmod fork of Buck2. Use for built-in Prelude cxx_module rules, the Buck2 C++ starter, project toolchains, compiler and SDK profiles, cpp_devtools aliases, and module rule maintenance in the fork. For an upstream checkout that loads @rules_cppm, use rules-cppm.
---

# C++ modules in Buck2 Prelude

Identify the workspace root, the project's Buck2 launcher, and the relevant targets.
Prefer the project's `./buck2`. Run examples from the root and replace `//app:app`,
`//math:math`, and filenames with actual labels and paths.

Inspect cells in `.buckconfig`, root and package `PACKAGE` files, toolchain registrations,
and the target's `BUCK` file. Find how the project configures `toolchains//:cxx` and
`toolchains//:modules`. Use the
[configuration model](https://github.com/buckmod/rules_cpp_toolchain/blob/main/README.md#configuration-model)
to interpret the starter's presets and modifiers in `buck/config.bzl`.
Follow the existing workspace's configuration. For version differences,
consult local macro definitions and `./buck2 <command> --help`.

Create a [Buckmod workspace](references/workspace.md#buckmod-workspaces)
with Copier from `gh:buckmod/buck2-cpp-starter`. Review the selected
revision before allowing it to run initialization tasks.
Use the executable `buck2` asset from a [fork release](https://github.com/buckmod/buck2/releases)
to update the project launcher. Check `./buck2 --version` and `./buck2 mod check`
and commit the launcher with any required lock changes.

The starter also pins `./buckmod` for dependency edits and registry access.
Copier defaults to exact Registry releases and includes the records
for initial resolution. Pass `--data dependency_source=git` for Git pins.
Check `MODULE.bzl` and the committed `.buckconfig.d/modules.lock`.
The root loads `rules_cpp_toolchain` and
`cpp_devtools` as development dependencies. Prelude supplies the module rules.
Build a locked checkout directly with the project launcher. Regenerate
the lock with `./buckmod sync` after changing dependencies or `./buck2`.
Only missing release records require a registry snapshot. Use `./buck2 mod check`
to verify the committed file and effective mappings before building in CI.
Inspect `./buck2 mod explain cxx_rules` for rule selection and
`./buck2 bxl explain -- --target root//app:app` for compiler settings.

Prefer Prelude's `cxx_library`, `cxx_binary`, and `prebuilt_cxx_library` for ordinary C++.
Use `cxx_module` for a library. Keep each module's partitions with its primary.
Use `modules = ["net", "net.http"]`
for primary names that share a library and scan plan. Omit `module` when
setting `modules`. Use `native.cxx_module` and `native.cxx_module_binary`
inside macros. Use bare rule names in BUCK files.
Verify both a single object build and the final link. A source scan can skip unused
dependency indexes while the link still needs their libraries. Specify `srcs` and declare
private headers in `headers`. Both lists can use project-defined `glob()` patterns. Use
`cxx_module_binary` for executables that import modules. Pair cross-target `export import`
declarations with [`exported_deps`](references/deps.md#who-can-use-a-dependency). Write
`import std;` or `import std.compat;` directly. Both module rules resolve them on demand.
Keep the standard module targets out of native dependencies.

Set the standard library, ABI, RTTI, and exception policy in the project toolchain.
Publish macros required by headers through their owning `cxx_library`. For optional public
headers, expose a [feature macro](references/deps.md#optional-public-headers) and test
incremental builds when adding files. Inspect imports in `[plan]` and check compiler flags
in `[compilation-database]` and actual action commands.

For shared caching or remote execution, inspect the workspace's
[execution platform](references/workspace.md#remote-execution). Keep its settings
when reproducing a build. Inspect `./buck2 log what-ran` immediately afterward.

## Find the right targets

Check `./buck2 mod --help` for `inspect` in the project's pinned client.
Use `./buck2 mod inspect NAME --targets` for a dependency's public labels
and `--bindings` for the canonical keys accepted by `[label_bindings]`.
For `acme/codec`, use `acme.codec//:compression` as the binding key and
the direct dependency alias such as `codec//:codec` in BUCK files.
A private binding can be selected in a transitive cell. Declare a direct
dependency before using its targets in the root's BUCK files. Inspect
`buck.binding` with `uquery` or `cquery` to check which aliases were overridden.

```sh
./buck2 --version
./buck2 root --kind project
./buck2 targets //app: //math:
./buck2 uquery 'owner("app/main.cc")'
./buck2 uquery 'deps(//app:app, 1)'
./buck2 cquery 'deps(//app:app, 1)' -m release
```

- `//pkg:name` identifies a target and `:name` refers to a local target. `//pkg:` matches
  targets in the package. `//pkg/...` includes subpackages. A nested `BUCK` starts a new
  package. Limit builds to relevant targets and consumers.
- Use `uquery` for declared dependencies and file ownership. Use `cquery` for the graph
  after configuration and `select` evaluation. Find direct and indirect consumers with
  `./buck2 uquery 'rdeps(//..., //math:math)'`. Narrow the scope in large repositories.
  Target dependencies alone cannot establish module imports.
- Identify the target and configuration that use the file. A library can be configured
  differently when built directly and through an application. Preserve the original target
  and `-m` order when diagnosing, exporting compilation databases, and retesting.

## Build, run, and test

For quick Clang feedback, use `./buck2 build '//app:app[check]'` or
`./buck2 build '//app:app[check][main.cc]'`. The check uses the configured flags and imported BMIs. Run a full
build to verify linking. To check dependency sources too, use
`./buck2 bxl syntax -- --target root//app:app --deps true`.

```sh
./buck2 build //app:app -m debug -m asan
./buck2 run //app:app -m release
./buck2 targets //math:
```

Pass program arguments after `--`. Run `./buck2 test` with the project's
[test labels](references/workspace.md#project-tests) and check the executed
test count. Run `./buck2 test //app:smoke` for the starter application.
Each modifier overrides only the constraints it sets. Compare variants
with `./buck2 build //app:app '//app:app?no_rtti'`. See
[workspace configuration](references/workspace.md) for aliases, runtimes,
and configuration inheritance.

Coverage and Split DWARF default to off. Run instrumented tests with
`-m debug -m coverage`. With Clang, build the program and `[dwp]` using
`-m debug -m split_dwarf`. Keep the same configuration when collecting results. See
[debugging and coverage](references/tools.md#debugging-and-coverage).

## Individual files and developer tools

Quote subtargets containing brackets. Use the package-relative paths from `[plan]` as unit
names. Use `--show-output` to map targets to artifacts and `--show-full-simple-output` to
read a single artifact path in a script.

| Task | Example |
| --- | --- |
| Compile one unit and its prerequisites | `./buck2 build '//app:app[object][main.cc]'` |
| Get an interface BMI | `./buck2 build '//math:math[bmi][math.cppm]' --show-output` |
| Prepare editor inputs for one file | `./buck2 bxl prepare -- --target root//app:app --file main.cc` |
| Export commands for one target | `./buck2 build '//app:app[compilation-database]' -m release --show-full-simple-output` |
| Export the configured graph for clangd | `./buck2 bxl compdb -m release -- --target root//app:app` |
| Query a file's Buck2 project for clice | `./buck2 bxl ide -- --file "$PWD/app/main.cc"` |
| Check the owning targets | `./buck2 bxl ide_check -- --file "$PWD/app/main.cc"` |
| Export a source-only compilation database | `./buck2 bxl compdb -m debug -- --target root//app:app --source-only true` |
| Inspect scan results and BMI decisions | `./buck2 build '//math:math[plan]' --show-output` |

Use the [BXL results](references/tools.md#buckmod-developer-tools) for
editor files and diagnostics. These commands return paths to Buck2 outputs.

## Make project changes

When upgrading Buck2, follow the
[Prelude upgrade guide](https://github.com/buckmod/buck2/blob/buckmod/tools/buckmod/docs/upgrading-buck2.md).
Check the launcher and bundled Prelude first. For scanning,
import visibility, and BMI scheduling, consult the
[module architecture](https://github.com/buckmod/buck2/blob/buckmod/tools/buckmod/docs/architecture.md).
If a project would still need a feature without named modules, look first at Prelude and
project configuration. For workspace presets see `buck/config.bzl`.
The `buck2-cpp-starter` template declares BXL aliases. Check the provider
in `.buckconfig` before changing a command. Consult `cpp_devtools` for
source checks and editor queries, `rules_cpp_toolchain` for runtime
selection and Buckmod for dependency changes. Inspect the settings and
runtime for the same modifiers used in the build, for example
`./buck2 bxl explain -m release -m symbols -- --target root//app:app`.
For the optional clangup adapter,
review `buck/sdk.bzl` and `buck/pins.json`. Profile edits affect builds directly.

- Read [workspace configuration](references/workspace.md) when creating or integrating a
  project, declaring `cxx_module`, `cxx_module_binary`, or native Prelude targets, or
  using generated files.
- See [dependencies and linking](references/deps.md) for native libraries, diamonds,
  third-party builds, and link changes. Check for usable upstream BUCK targets first. For
  custom builds, fetch sources with Prelude's `http_archive`, `git_fetch`, or
  `extract_archive` and patch them with `genrule`. Declare SDK headers and libraries with
  `prebuilt_cxx_library`.
- For failures or unexpected rebuilds, record the configuration, failing action, and first
  actionable diagnostic. Capture `./buck2 log what-ran --skip-cache-hits` before another
  build replaces the relevant invocation. Distinguish scanning, compilation, archiving,
  linking, and runtime errors. When changing the rules, see
  [development and regression tests](references/tools.md#develop-the-module-rules).
- Report the targets and configurations tested. Distinguish generated reports, tests that
  actually ran, and external environments that remain unverified.
