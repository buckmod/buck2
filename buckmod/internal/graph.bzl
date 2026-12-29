"""Read and write the offline projection of the selected graph in modules.lock."""

load(":identity.bzl", "cell", "edges")
load(":resolve.bzl", "pin_label")

_MARK = "# buckmod.graph "
_LOCK = "root//.buckconfig.d/modules.lock"

def _source(node):
    if node.path:
        return "local " + node.path
    if "url" in node.entry:
        return node.entry["url"] + " sha256 " + node.entry["sha256"]
    return node.entry["git"] + " at " + node.entry["commit"]

def locked_graph(m, graph, mappings):
    nodes = {}
    for name, node in graph.nodes.items():
        nodes[name] = {
            "version": node.version,
            "deps": sorted(edges(node.deps)),
            "source": _source(node),
            "visible": mappings[cell(name)],
            "requests": [[owner, pin_label(pin)] for owner, pin in node.requests],
        }
    return _MARK + json.encode({
        "name": m.name,
        "root": {k: v for k, v in sorted(graph.root.items()) if v in nodes},
        "overrides": sorted(m.overrides),
        "nodes": nodes,
    })

def read_graph(ctx):
    if not ctx.fs.exists(_LOCK):
        fail("Missing .buckconfig.d/modules.lock. Run buck2 mod resolve.")
    lines = ctx.fs.read_text(_LOCK).split("\n", 4)
    if len(lines) < 4 or not lines[3].startswith(_MARK):
        fail("Missing locked graph. Run buck2 mod resolve.")
    return json.decode(lines[3][len(_MARK):])
