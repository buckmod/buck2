"""Expose the compiler output modes used by the module regression tests."""

load("@prelude//:artifact_tset.bzl", "project_artifacts")
load("@prelude//cxx:cxx_toolchain_types.bzl", "CxxPlatformInfo", "CxxToolchainInfo", "LinkerInfo")
load("@prelude//cxx:debug.bzl", "SplitDebugMode")
load("@prelude//cxx:gcno.bzl", "GcnoFilesInfo")
load("@prelude//linking:link_info.bzl", "LinkStrategy", "MergedLinkInfo", "get_link_args_for_strategy", "unpack_external_debug_info")
load("@prelude//linking:types.bzl", "LtoMode")
load("@prelude//toolchains:cxx.bzl", _system_cxx_toolchain = "system_cxx_toolchain")

def _fields(info):
    return {key: getattr(info, key) for key in dir(info)}

def _impl(ctx):
    base = ctx.attrs.base
    info = base[CxxToolchainInfo]
    linker = _fields(info.linker_info)
    linker["lto_mode"] = LtoMode("thin" if ctx.attrs.lto else "none")
    fields = _fields(info)
    fields.update(
        linker_info = LinkerInfo(**linker),
        split_debug_mode = SplitDebugMode("single"),
        gcno_files = not ctx.attrs.lto,
    )
    return [DefaultInfo(), base[CxxPlatformInfo], CxxToolchainInfo(**fields)]

_instrumented = rule(
    impl = _impl,
    attrs = {
        "base": attrs.toolchain_dep(),
        "lto": attrs.bool(),
    },
    is_toolchain_rule = True,
)

def system_cxx_toolchain(name, cxx_flags, visibility, **kwargs):
    lto = read_root_config("smoke", "lto") == "thin"
    _system_cxx_toolchain(
        name = name + "-base",
        cxx_flags = cxx_flags + ["-g", "-flto=thin" if lto else "-ftest-coverage"],
        **kwargs
    )
    _instrumented(name = name, base = ":" + name + "-base", lto = lto, visibility = visibility)

def _inspect(ctx):
    # Inspect the native providers a downstream link or coverage tool sees.
    dep = ctx.attrs.library
    args = get_link_args_for_strategy(
        actions = ctx.actions,
        label = ctx.label,
        linker_info = ctx.attrs._cxx[CxxToolchainInfo].linker_info,
        deps_merged_link_infos = [dep[MergedLinkInfo]],
        link_strategy = LinkStrategy("static"),
        prefer_stripped = False,
        transformation_spec_context = None,
    )
    debug = unpack_external_debug_info(ctx.actions, args)
    outputs = cmd_args(dep[GcnoFilesInfo].gcno_files, project_artifacts(ctx.actions, debug), delimiter = "\n")
    return [DefaultInfo(default_output = ctx.actions.write("inputs.list", outputs))]

inspect_inputs = rule(
    impl = _inspect,
    attrs = {
        "library": attrs.dep(),
        "_cxx": attrs.toolchain_dep(default = "toolchains//:cxx"),
    },
)
