"""C/C++ project membership and configured dependency edges for editors."""

load(":cxx_library_utility.bzl", "cxx_attr_deps", "cxx_attr_exported_deps")

CxxIdeTargets = transitive_set()

CxxIdeInfo = provider(
    fields = {
        "graph": provider_field(CxxIdeTargets),
    }
)

def _files(headers):
    return headers.values() if isinstance(headers, dict) else headers

def cxx_ide_info(ctx, database = None, modules = None):
    deps = [d[CxxIdeInfo].graph for d in cxx_attr_deps(ctx) if CxxIdeInfo in d]
    exported = [d[CxxIdeInfo].graph for d in cxx_attr_exported_deps(ctx) if CxxIdeInfo in d]
    # A forwarding rule can expose a library under an alias. Use the label
    # carried by its provider so that edges and the node agree after transitions.
    node = struct(
        label = ctx.label.configured_target(),
        deps = [d.value.label for d in deps],
        exported_deps = [d.value.label for d in exported],
        headers = _files(getattr(ctx.attrs, "headers", [])),
        exported_headers = _files(getattr(ctx.attrs, "exported_headers", [])),
        raw_headers = getattr(ctx.attrs, "raw_headers", None) or [],
        commands = database.commands if database else [],
        modules = modules,
    )
    return CxxIdeInfo(graph = ctx.actions.tset(CxxIdeTargets, value = node, children = deps + exported))
