# Native Rust and C++ linking

Use native linking when multiple Rust libraries reach the same executable
through different C++ dependencies. A separate Rust `staticlib` for each
library can bundle multiple copies of their common crates and standard
library. Prelude instead passes the crate graph to the C++ linker. Both
`cxx_binary` and `rust_binary` can own the executable.

## Recommended policy for a C++ application

Start with stable Rust and set `link_style = "static_pic"` on the final
executable. Let the C++ linker combine the Rust crates and native objects
in one link. Use the system allocator by default. This keeps the application
in charge of the runtime while allowing each library to declare its own
dependencies. System libraries can still be dynamically linked.

Keep the ABI, sanitizer, LTO and debug settings in the root project's
toolchains. When a component ships as a shared library, define its ABI,
memory ownership and deployment paths as part of its interface.

## Configure the root toolchain

Register the Rust toolchain alongside the project's C++ toolchain in
`toolchains//:rust`. For a stable compiler on PATH, use the following setup.

```python
load("@prelude//toolchains:rust.bzl", "system_rust_toolchain")

system_rust_toolchain(
    name = "rust",
    default_edition = "2021",
    advanced_unstable_linking = True,
    nightly_features = False,
    visibility = ["PUBLIC"],
)
```

`advanced_unstable_linking` selects who links the Rust crates.
`nightly_features` controls whether Prelude can use unstable rustc
features. In this guide, Stable and Nightly refer to that second switch.

| System toolchain | How Rust reaches the native linker | How rustc finds the standard library |
| --- | --- | --- |
| `advanced_unstable_linking = False` | rustc bundles Rust at the native boundary | Compiler default |
| `True`, `nightly_features = False` | Complete rlibs and one runtime dependency per configured link graph | Copied sysroot via `--sysroot` |
| `True`, `nightly_features = True` | Native archives, separate metadata and an allocator shim | Explicit crate dependencies |

The system defaults are `advanced_unstable_linking = False` and
`nightly_features = True`. Set the latter explicitly to disable unstable
flags and bootstrapping. The system toolchain discovers the sysroot with
the same rustup selection as the compiler. Run `buck2 clean` after changing
the compiler on PATH, `RUSTUP_TOOLCHAIN` or the installed target libraries.
These machine-local inputs are outside the action key.

For a pinned compiler, use [`rustup_rust_toolchain`](../../../prelude/toolchains/rust/rustup.bzl)
with a channel, its manifest SHA-256 and `nightly_features = False`. This
toolchain always uses native linking. It downloads the compiler and target
standard library from the same Rust distribution.

## Choose the link boundary

Declare ordinary `rust_library` and `cxx_library` dependencies. A C++ root
can call Rust, which in turn calls back into C++. A Rust root can use the
same libraries. Keep target dependencies acyclic and express native
dependencies explicitly, including the libraries required by FFI bindings.
The [fixture](../rust/BUCK) shows a shared Rust crate reached through a
diamond. It also builds two shared libraries and a standalone static archive.

* For a C++ root, Prelude forwards rlibs through the native link graph.
  For a Rust root, rustc first produces the entry objects and Prelude
  passes them to the same native linker. Stable reuses each complete
  rlib for code and metadata. Crates that need full metadata wait for
  code generation. Nightly can produce that metadata separately so
  dependent crates can start compiling sooner.
* The toolchain compiles a small `staticlib` once per sysroot configuration
  to obtain the native library flags, standard library, panic runtime and
  default allocator. Archives from a branch of the graph can refer to a
  runtime already visited by the linker. GNU-style links that include
  this runtime group their inputs for rescanning. Darwin's linker resolves
  archive references independently of this grouping.
* For a standalone archive to hand to a different build, request
  `//pkg:lib[staticlib]`. Link it with the target's native system libraries.
  The `[static]` and `[static_pic]` rlibs are compiler-specific build inputs.
  Keep the same compiler, sysroot and target throughout a Rust link graph.

## Choose who owns allocations

Across FFI and shared library boundaries, let the component that allocates
memory release it. For example, return a Rust-owned opaque handle with a
Rust destroy function. A C++ owner can call that function from a custom
deleter. This contract also works when the two components use different
allocators.

| Where the project defines `#[global_allocator]` | Stable native linking | Nightly native linking |
| --- | --- | --- |
| Rust executable with statically linked Rust dependencies | The executable's allocator serves those dependencies. | Same. |
| Rust library linked statically into a C++ executable | Prelude rejects the definition in the rlib. Rust code in this executable uses its default allocator. | A single linked definition can override the weak fallback. |
| Rust executable with Rust shared libraries on Linux ELF | Each shared library can use its own default allocator. | The [allocator shim](../../../prelude/rust/tools/allocator_shim.rs) can forward allocations to the executable's allocator. |

If a Rust executable must account for allocations across Rust shared
libraries on Linux, use Nightly and define the allocator in the executable.
Verify the deployment by allocating in a shared library and checking that
the executable's allocator observes the call. An allocator defined inside
one shared library has no process-wide guarantee.

## Deploy shared libraries

On Linux, a shared library can depend on another shared library that the
executable never names. GNU ld.bfd may need `-Wl,-rpath-link,<directory>`
to find these indirect dependencies during the link. At runtime, the
executable's `DT_RUNPATH` only covers its direct dependencies. Give each
library a search path for its own dependencies or supply a common library
directory when launching the program. Keep both choices in the project's
native linking and deployment configuration.

## Coordinate compiler settings

Both native linking modes require compatible compiler artifacts and
debug formats. Choose sanitizer coverage at the project level. C++
sanitizer flags only instrument the C++ code. Instrumenting Rust through
`-Zsanitizer` requires Nightly and a compatible sanitizer runtime at the
final link.

Use `panic_runtime = "unwind"` for the Rust test harness. Stable binaries
also support `"abort"`. Keep panics and C++ exceptions inside their
respective FFI boundaries.

For **cross-language ThinLTO**, pass `-Clinker-plugin-lto` to rustc in
the optimized configuration, compile C++ with `-flto=thin`, and link with
an LLD version that understands both compilers' bitcode. For **Split DWARF**,
select the C++ toolchain's split debug mode and DWP tool. Set the same
DWARF version in both languages, for example `-gdwarf-5` and
`-Cdwarf-version=5`. LLVM's DWP packager rejects mixed unit versions.
Request `//pkg:app[dwp]` to check that the debug package can be produced.

## Verify a Prelude change

Run these commands from the fork root with a rebuilt client. The default
case uses the system compiler and a native C++ driver. The rustup case
downloads the pinned distribution. The nightly case exercises the explicit
sysroot and the bundled case checks the traditional staticlib boundary.

```sh
export BUCK2="$PWD/target/debug/buck2"
python3 prelude/rust/tools/rustc_action_test.py
RUSTUP_TOOLCHAIN=stable python3 tools/buckmod/verify_rust.py "$BUCK2"
python3 tools/buckmod/verify_rust.py "$BUCK2" --mode rustup
RUSTUP_TOOLCHAIN=nightly python3 tools/buckmod/verify_rust.py "$BUCK2" --mode nightly
RUSTUP_TOOLCHAIN=stable python3 tools/buckmod/verify_rust.py "$BUCK2" --mode bundled
```
