"""Query the locked package graph and the build interface of one selected cell."""

load(":graph.bzl", "read_graph")
load(":identity.bzl", "cell")

def _edges(nodes, names):
    return ", ".join([n + "@" + nodes[n]["version"] for n in sorted(names)])

def graph(ctx):
    data = read_graph(ctx)
    if ctx.cli_args.json:
        ctx.output.print(json.encode(data))
        return
    nodes = data["nodes"]
    ctx.output.print(data["name"] + " -> " + _edges(nodes, {n: True for n in data["root"].values()}))
    for key, node in nodes.items():
        suffix = " -> " + _edges(nodes, node["deps"]) if node["deps"] else ""
        ctx.output.print(key + "@" + node["version"] + suffix)

def _module(ctx):
    data = read_graph(ctx)
    requested = ctx.cli_args.name
    name = data["root"].get(requested, requested)
    if name not in data["nodes"]:
        fail("Unknown module: " + requested)
    aliases = sorted([k for k, v in data["root"].items() if v == name])
    alias = requested if requested in aliases else None
    if not alias and aliases:
        alias = aliases[0]
    return data["nodes"][name] | {
        "name": name,
        "cell": cell(name),
        "aliases": aliases,
        "alias": alias,
        "override": name in data["overrides"],
    }

def _header(ctx, module):
    ctx.output.print(module["name"] + "@" + module["version"] + (" (override)" if module["override"] else ""))
    ctx.output.print(module["source"])
    ctx.output.print("cell: " + module["cell"])
    if module["aliases"]:
        ctx.output.print("root aliases: " + ", ".join(module["aliases"]))
    else:
        ctx.output.print("transitive dependency: add it directly before using its targets in root BUCK files")

def explain(ctx):
    module = _module(ctx)
    if ctx.cli_args.json:
        ctx.output.print(json.encode(module))
        return
    _header(ctx, module)
    ctx.output.print("visible cells: " + (module["visible"] or "(self only)"))
    for owner, version in module["requests"]:
        ctx.output.print("{} requires {}@{}".format(owner, module["name"], version))

def _interface(ctx, module):
    # Only the selected cell is loaded. The CLI can address canonical cells
    # even when the root's BUCK files have no direct mapping for them.
    pattern = module["cell"] + "//..."
    prefix = module["alias"] or module["cell"]
    targets = {}
    bindings = {}
    show_targets = ctx.cli_args.targets or not ctx.cli_args.bindings
    show_bindings = ctx.cli_args.bindings or not ctx.cli_args.targets
    for node in ctx.uquery().eval("%s", [pattern])[pattern]:
        if show_targets and node.rule_kind == "normal" and node.is_public:
            label = "{}//{}:{}".format(prefix, node.label.package, node.label.name)
            targets[label] = node.rule_type.rsplit(":", 1)[-1]
        if show_bindings and node.is_bindable_alias:
            original = node.overridden_actual
            actual = node.get_attr("actual")
            bindings[str(node.label)] = {
                "default": original if original != None else actual,
                "actual": actual,
                "overridden": original != None,
            }
    result = {}
    if show_targets:
        result["targets"] = [{"label": label, "rule": targets[label]} for label in sorted(targets)]
    if show_bindings:
        result["bindings"] = [{"label": label} | bindings[label] for label in sorted(bindings)]
    return result

def inspect(ctx):
    module = _module(ctx)
    module = module | _interface(ctx, module)
    if ctx.cli_args.json:
        ctx.output.print(json.encode(module))
        return
    if "bindings" not in module:
        for target in module["targets"]:
            ctx.output.print(target["label"])
        return
    if "targets" in module:
        _header(ctx, module)
        header = "Public targets" if module["alias"] else "Public targets (canonical labels)"
        ctx.output.print(header if module["targets"] else "Public targets (none)")
        for target in module["targets"]:
            ctx.output.print("  {label}  {rule}".format(**target))
    ctx.output.print("Bindings" if module["bindings"] else "Bindings (none)")
    for binding in module["bindings"]:
        ctx.output.print("  " + binding["label"])
        ctx.output.print("    default: " + str(binding["default"]))
        if binding["overridden"]:
            ctx.output.print("    override: " + str(binding["actual"]))
