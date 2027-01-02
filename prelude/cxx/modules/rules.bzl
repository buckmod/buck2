"""Declare module objects during analysis and schedule their compilation after scanning imports."""

load("@prelude//:prelude_rule.bzl", "prelude_rule")
load("@prelude//cxx:compile_types.bzl", "CxxCompileCommand", "CxxCompileOutput", "CxxCompiledUnit", "CxxExtension", "CxxSrcCompileCommand")
load("@prelude//cxx:cxx.bzl", "cxx_binary_generate", "cxx_library_generate", binary_spec = "cxx_binary", library_spec = "cxx_library")
load("@prelude//cxx:cxx_context.bzl", "get_cxx_toolchain_info")
load("@prelude//cxx:cxx_toolchain_types.bzl", "CxxObjectFormat")
load("@prelude//cxx:debug.bzl", "SplitDebugMode")
load("@prelude//linking:link_info.bzl", "LinkArgs")
load(":build_types.bzl", "BuildInputs")
load(":compile.bzl", "module_inputs")
load(":outputs.bzl", "module_outputs")
load(":providers.bzl", "CppModuleInfo", "ModuleCompilationInfo", "ModuleIndex", "ModuleObjectsInfo")
load(":toolchain.bzl", "ModuleTools", "module_tools_dep")

def _units(ctx: AnalysisContext, spec: BuildInputs, cc: CxxCompileCommand, local: cmd_args, outputs: struct) -> list[CxxCompiledUnit]:
    toolchain = get_cxx_toolchain_info(ctx)
    single = toolchain.split_debug_mode == SplitDebugMode("single")
    fmt = toolchain.object_format or CxxObjectFormat("native")
    if not spec.gcc and toolchain.linker_info.lto_mode != None and toolchain.linker_info.lto_mode.value != "none":
        fmt = CxxObjectFormat("bitcode")
    return [
        CxxCompiledUnit(
            extension = CxxExtension(".cpp"),
            command = CxxSrcCompileCommand(
                src = src,
                cxx_compile_cmd = cc,
                args = [local, outputs.flags[path], "-c", src],
                uses_content_based_paths = False,
                weight = 1,
            ),
            output = CxxCompileOutput(
                object = outputs.objects[path],
                object_format = fmt,
                external_debug_info = outputs.objects[path] if single else None,
                diagnostics = outputs.diagnostics.get(path),
                gcno_file = outputs.gcno.get(path),
            ),
        )
        for path, src in spec.sources.items()
    ]

def _impl(ctx: AnalysisContext) -> list[Provider]:
    modules = []
    if hasattr(ctx.attrs, "modules"):
        modules = ctx.attrs.modules
        if ctx.attrs.module != None and modules != None:
            fail("{}: specify either module or modules".format(ctx.label))
        if modules == None:
            modules = [ctx.attrs.module if ctx.attrs.module != None else ctx.label.name]
        if not modules or any([not name or ":" in name for name in modules]):
            fail("{}: expected a non-empty list of primary module names".format(ctx.label))
        if len(modules) != len(dedupe(modules)):
            fail("{}: duplicate primary module name in {}".format(ctx.label, modules))
    exported = ctx.attrs.exported_deps if modules else []
    deps = ctx.attrs.deps + exported
    children = [d for d in deps if CppModuleInfo in d]
    backend = get_cxx_toolchain_info(ctx).cxx_compiler_info.compiler_type
    for dep in children:
        producer = dep[CppModuleInfo].compiler
        if producer != backend:
            fail("{}: cannot import {} modules into {}".format(ctx.label, producer, backend))
    forwarded = {d.label: True for d in exported}
    spec, cc, local = module_inputs(
        ctx,
        ctx.attrs._tools[ModuleTools],
        modules or [],
        deps,
        [d.label in forwarded for d in children],
    )
    outputs = module_outputs(ctx, spec, children)
    units = _units(ctx, spec, cc, local, outputs)
    ide_modules = struct(
        names = modules,
        command = spec.editor,
        visible = outputs.info.visible.keys() if modules else [],
    )
    if modules:
        subtargets = outputs.subtargets
        if outputs.gcno:
            notes = ctx.actions.write("gcno.list", cmd_args(outputs.gcno.values(), delimiter = "\n"), with_inputs = True)
            subtargets["gcno"] = [DefaultInfo(default_output = notes)]
        providers = cxx_library_generate(
            ctx,
            "cxx_library",
            compiled_units = units,
            additional_subtargets = subtargets,
            ide_modules = ide_modules,
        )
        providers.append(outputs.info)
        providers.append(ModuleObjectsInfo(objects = outputs.objects))
    else:
        providers = cxx_binary_generate(
            ctx,
            compiled_units = units,
            ide_modules = ide_modules,
            additional_subtargets = outputs.subtargets,
            extra_link_args = [LinkArgs(flags = cmd_args(ctx.attrs.post_linker_flags))] if ctx.attrs.post_linker_flags else [],
        )
    providers.append(ModuleCompilationInfo(
        source_command = spec.editor,
        commands = outputs.commands,
        headers = ctx.attrs.headers,
        graph = outputs.graph,
    ))
    return providers

_SHARED = [
    "flags",
    "resources",
    "allow_cache_upload",
    "link_style",
    "link_ordering",
    "extra_dwp_flags",
    "separate_debug_info",
    "link_execution_preference",
    "prefer_stripped_objects",
]
_LIBRARY = [
    "preferred_linkage",
    "link_whole",
    "soname",
    "supports_stripping",
    "archive_allow_cache_upload",
    "archive_contents",
    "use_archive",
    "local_linker_flags",
    "exported_linker_flags",
    "exported_post_linker_flags",
]
_BINARY = ["executable_name", "link_preference", "binary_linker_flags", "runtime_dependency_handling"]

# Keep native defaults for the C++ constructors. Only expose attributes that
# participate in module compilation or native linking.
def _module_attrs(base: prelude_rule, specific: list[str]) -> dict[str, Attr]:
    public = _SHARED + specific + [
        "deps",
        "compiler_flags",
        "preprocessor_flags",
        "lang_compiler_flags",
        "lang_preprocessor_flags",
        "linker_flags",
        "post_linker_flags",
        "tests",
        "exec_group_constraints",
        "labels",
    ]
    return {
        name: attr if name.startswith("_") or name in public else attrs.default_only(attr)
        for name, attr in base.attrs.items()
        if name not in ["srcs", "headers"]
    } | {
        "srcs": attrs.list(attrs.source()),
        "headers": attrs.list(attrs.source(), default = []),
        "_stdlib": attrs.dep(default = "prelude//cxx/modules:std.compat", providers = [ModuleIndex]),
        "_tools": module_tools_dep(DefaultExecGroup),
    }

cxx_module = prelude_rule(
    name = "cxx_module",
    docs = "Build a library of named C++ modules. The primary module defaults to the target name. Use modules to declare multiple primary interfaces.",
    impl = _impl,
    attrs = _module_attrs(library_spec, _LIBRARY + ["exported_deps"]) | {
        "module": attrs.option(attrs.string(), default = None),
        "modules": attrs.option(attrs.list(attrs.string()), default = None),
    },
    exec_groups = library_spec.exec_groups,
)

cxx_module_binary = prelude_rule(
    name = "cxx_module_binary",
    docs = "Build an executable that imports named modules from its direct and re-exported dependencies.",
    impl = _impl,
    attrs = _module_attrs(binary_spec, _BINARY),
    exec_groups = binary_spec.exec_groups,
    supports_incoming_transition = binary_spec.supports_incoming_transition,
)
