"""Exercise BXL aliases, tracked file reads and native module resolution."""

import fcntl
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def verify(binary: Path, root: Path, test) -> None:
    def buck(*args, cwd=root, error=""):
        result = subprocess.run(
            [binary, *args],
            cwd=cwd,
            check=False,
            capture_output=True,
            text=True,
            timeout=90,
        )
        if error:
            assert result.returncode and error in result.stderr, (args, result)
        else:
            assert result.returncode == 0, (args, result.stderr)
        return result.stdout

    try:
        test(root, buck)
    finally:
        buck("kill")


def aliases(root, buck):
    (root / ".buckconfig").write_text(
        """[cells]
root = .
prelude = prelude
toolchains = toolchains
tools = tools
none = none
hidden = hidden

[external_cells]
prelude = bundled

[buck2]
strict_cell_mappings = true

[cell_mappings]
root = prelude,toolchains,dev=tools
prelude = toolchains,config=prelude,ovr_config=prelude,fbcode=none,fbcode_macros=none,fbsource=none,buck=none
tools = dev=hidden

[bxl_aliases]
fmt = dev//tools.bxl:fmt
private = hidden//tools.bxl:fmt
recursive = fmt
arguments = dev//tools.bxl:fmt --text injected
"""
    )
    tools = root / "tools"
    tools.mkdir()
    (tools / ".buckconfig").write_text("[bxl_aliases]\nfmt = hidden//other.bxl:other\n")
    (tools / "tools.bxl").write_text(
        """def _fmt(ctx):
    ctx.output.print(ctx.cli_args.text)
fmt = bxl_main(impl = _fmt, cli_args = {"text": cli_args.string(default = "OK")})
"""
    )
    assert buck("bxl", "fmt").strip() == "OK"
    (tools / "other.bxl").write_text(
        (tools / "tools.bxl").read_text().replace('"OK"', '"alternate"')
    )
    config = root / ".buckconfig"
    original = config.read_text()
    config.write_text(original.replace("fmt = dev//tools.bxl", "fmt = dev//other.bxl"))
    assert buck("bxl", "fmt", cwd=tools).strip() == "alternate"
    config.write_text(original)
    assert buck("bxl", "fmt", cwd=tools).strip() == "OK"
    args = ("--", "--text", "two words")
    assert buck("bxl", "fmt", *args, cwd=tools) == buck(
        "bxl", "dev//tools.bxl:fmt", *args
    )
    buck("bxl", "private", error="unknown cell alias")
    for name in ("arguments", "recursive"):
        buck("bxl", name, error="Expected a full BXL label")
    buck("bxl", "unknown", error="Unknown BXL alias")

    (tools / "version").write_text("1")
    (root / "read.bxl").write_text(
        """def _read(ctx):
    ctx.output.print(ctx.fs.read_text(ctx.cli_args.path))
read = bxl_main(impl = _read, cli_args = {"path": cli_args.string()})
"""
    )
    read = ("bxl", "//read.bxl:read", "--", "--path")
    assert buck(*read, "dev//version").strip() == "1"
    version = tools / "version"
    version.unlink()
    buck(*read, "dev//version", error="Missing or invalid file")
    version.symlink_to(root / "read.bxl")
    buck(*read, "dev//version", error="Missing or invalid file")
    version.unlink()
    version.write_text("2")
    assert buck(*read, "dev//version").strip() == "2"
    buck(*read, "root//tools/version", error="Crosses a nested cell")


def module_config(root):
    config = root / ".buckconfig"
    config.write_text(
        """[cells]
root = .
buckmod = .buckmod/buckmod
prelude = prelude
toolchains = toolchains
none = none

[external_cells]
prelude = bundled
buckmod = bundled

[cell_mappings]
buckmod = root
prelude = toolchains,config=prelude,ovr_config=prelude,fbcode=none,fbcode_macros=none,fbsource=none,buck=none
"""
    )
    return config


def compatibility(root, buck):
    module_config(root)
    (root / "MODULE.bzl").write_text('module("app", deps={"wire":"acme/lib@1"})\n')
    lock = root / ".buckconfig.d/modules.lock"
    lock.parent.mkdir()
    # Freeze the 2026-12-15.2 resolver format independently of the current writer.
    fixture = Path(__file__).with_name("v1.lock").read_bytes()
    lock.write_bytes(fixture)
    # The producer and the original registry import are both offline.
    buck("mod", "check")
    assert json.loads(buck("mod", "graph", "--json"))["root"] == {"wire": "acme/lib"}
    buck("mod", "resolve")
    assert lock.read_bytes() == fixture


def modules(root, buck):
    subdir = root / "subdir"
    subdir.mkdir()
    config = module_config(root)
    shutil.copyfile(Path(__file__).with_name("resolve.bxl"), root / "resolve.bxl")
    buck("bxl", "//resolve.bxl:test")
    (root / "probe.bxl").write_text(
        """def _source(ctx):
    ctx.module_sources.read_lock({"git": "file:///unavailable", "commit": "0"*40})
source = bxl_main(impl = _source, cli_args = {})
"""
    )
    help_text = buck("mod", "--help")
    assert all(name in help_text for name in ("resolve", "recover", "inspect"))
    buck("bxl", "//probe.bxl:source", error="Only the bundled resolver")
    manifest = root / "MODULE.bzl"
    lock = root / ".buckconfig.d/modules.lock"
    report = ("mod", "resolve", "--report-missing")
    manifest.write_text(
        'module("app", deps={"lib":"org/lib@1"}, dev_deps={"tool":"org/tool@2"}, '
        'overrides={"org/lib":"3"})\n'
    )
    assert json.loads(buck(*report)) == {"missing": ["org/lib@1", "org/lib@3", "org/tool@2"]}
    assert not lock.exists()
    manifest.write_text('module("sample")\n')
    assert buck(*report, cwd=subdir) == ""
    initial = lock.read_bytes()
    assert buck("bxl", "buckmod//mod.bxl:resolve").encode() == initial
    inode = lock.stat().st_ino
    buck("mod", "resolve")
    assert lock.stat().st_ino == inode
    buck("mod", "check")
    fd = os.open(root, os.O_RDONLY)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        buck("mod", "resolve", error="Another resolver")
    finally:
        os.close(fd)

    manifest.write_text('module("app", deps={"wire":"acme/lib@1"})\n')
    assert json.loads(buck(*report)) == {"missing": ["acme/lib@1"]}
    buck("mod", "resolve", error="requires acme/lib@1")
    assert lock.stat().st_ino == inode and lock.read_bytes() == initial
    (root / "records.json").write_text(
        '{"acme/lib@1":{"git":"https://example.org/lib.git","commit":"'
        + "a" * 40
        + '"}}'
    )
    workspace = config.read_text()
    config.write_text(workspace.replace("[cells]", "[cells]\nacme.lib = vendor"))
    buck("mod", "resolve", "--records", "records.json", error="workspace already defines acme.lib")
    assert lock.read_bytes() == initial
    config.write_text(workspace)
    buck("mod", "resolve", "--records", "records.json")
    (root / "records.json").unlink()
    buck("mod", "check")
    installed = lock.read_bytes()
    assert b"wire=acme.lib" in installed
    assert buck(*report) == ""
    manifest.write_text(
        'module("app", deps={"wire":"acme/lib@2"}, overrides={"acme/lib":"1"})\n'
    )
    assert json.loads(buck(*report)) == {"missing": ["acme/lib@2"]}
    assert lock.read_bytes() == installed
    manifest.write_text('module("app", deps={"wire":"acme/lib@1", "acme.lib":"1"})\n')
    flat = {"git": "https://example.org/flat.git", "commit": "b" * 40}
    (root / "records.json").write_text(json.dumps({"acme.lib@1": flat}))
    buck("mod", "resolve", "--records", "records.json", error="Cell name conflict")
    assert lock.read_bytes() == installed

    lib = root / "lib" / ".buckconfig.d"
    lib.mkdir(parents=True)
    nested = lib / "modules.lock"
    nested.write_bytes(initial)
    manifest.write_text('module("app", deps={"sample":local("lib")})\n')
    buck("mod", "resolve")
    buck("mod", "check")
    assert "sample" in buck("mod", "graph")
    assert "local lib" in buck("mod", "explain", "sample")
    assert buck("mod", "inspect", "sample", "--targets", cwd=subdir) == ""
    updated = lock.read_bytes()
    nested.write_bytes(initial.replace(b"buckmod.package/v1", b"buckmod.package/v2"))
    buck("mod", "resolve", error="Expected lock to declare sample")
    assert lock.read_bytes() == updated
    nested.write_text("invalid")
    buck("mod", "resolve", error="Missing public lock")
    assert lock.read_bytes() == updated
    nested.unlink()
    nested.symlink_to(lock)
    buck("mod", "resolve", error="invalid file")
    assert lock.read_bytes() == updated

    # A workspace cell can copy the resolver label, but it cannot supply the bundle.
    nested.unlink()
    config.write_text(config.read_text().replace("buckmod = bundled\n", ""))
    impostor = root / ".buckmod/buckmod"
    impostor.mkdir(parents=True, exist_ok=True)
    (impostor / "mod.bxl").write_text(
        (root / "probe.bxl")
        .read_text()
        .replace("source = bxl_main", "resolve = bxl_main")
    )
    buck("mod", "inspect", "sample", error="Only the bundled resolver")
    buck("mod", "resolve", error="Only the bundled resolver")
    buck("bxl", "buckmod//mod.bxl:resolve", error="Only the bundled resolver")
    assert lock.read_bytes() == updated


def inspect(root, buck):
    config = module_config(root)
    lib = root / "lib"
    sub = lib / "extras"
    sub.mkdir(parents=True)
    (lib / "BUCK").write_text(
        """load("@prelude//toolchains:genrule.bzl", "system_genrule_toolchain")
filegroup(name = "z", visibility = ["PUBLIC"])
filegroup(name = "private")
filegroup(name = "restricted", visibility = ["//extras/..."])
cxx_library(name = "a", visibility = ["PUBLIC"])
system_genrule_toolchain(name = "tool", visibility = ["PUBLIC"])
constraint_setting(name = "setting", visibility = ["PUBLIC"])
alias(name = "plain", actual = ":private")
bindable_alias(name = "compression", actual = "sub//:api")
"""
    )
    (sub / "PACKAGE").write_text('package(visibility = ["PUBLIC"])\n')
    (sub / "BUCK").write_text('filegroup(name = "more")\n')
    limited = lib / "limited"
    limited.mkdir()
    (limited / "PACKAGE").write_text(
        'package(visibility = ["//limited/..."])\nenforce_visibility_intersection()\n'
    )
    (limited / "BUCK").write_text(
        'filegroup(name = "internal", visibility = ["PUBLIC"])\n'
    )

    manifest = root / "MODULE.bzl"
    manifest.write_text(
        'module("app", deps={"wire": "acme/lib@1"}, '
        'overrides={"acme/lib": checkout("lib")})\n'
    )
    origin = {"git": "file:///unavailable", "commit": "a" * 40}
    records = {
        "acme/lib@1": {
            **origin,
            "deps": {"sub": "acme/base@1"},
            "platform": ["prelude", "toolchains"],
        },
        "acme/base@1": origin,
    }
    (root / "records.json").write_text(json.dumps(records))
    buck("mod", "inspect", "wire", error="Missing .buckconfig.d/modules.lock")
    buck("mod", "resolve", "--records", "records.json")
    lock = root / ".buckconfig.d/modules.lock"
    installed = lock.read_bytes()

    def query(*args):
        return json.loads(buck("mod", *args, "--json"))

    def targets(name):
        return buck("mod", "inspect", name, "--targets").splitlines()

    # The transitive source is unavailable. Offline queries and inspection of
    # the local parent must not fetch its dependencies or run analysis.
    manifest.unlink()
    assert query("graph")["root"] == {"wire": "acme/lib"}
    base = query("explain", "acme/base")
    assert base["aliases"] == [] and base["alias"] is None
    expected = ["wire//:a", "wire//:z", "wire//extras:more"]
    assert targets("wire") == targets("acme/lib") == expected
    result = query("inspect", "wire")
    assert result == query("inspect", "acme/lib")
    assert result["cell"] == "acme.lib"
    assert result["alias"] == "wire" and result["override"]
    assert result["targets"] == [
        {"label": label, "rule": rule}
        for label, rule in zip(expected, ["cxx_library", "filegroup", "filegroup"])
    ]
    key = "acme.lib//:compression"
    declared = "acme.base//:api"
    assert result["bindings"] == [
        {"label": key, "default": declared, "actual": declared, "overridden": False}
    ]
    assert "bindings" not in query("inspect", "wire", "--targets")
    assert "Public targets" in buck("mod", "inspect", "wire")
    assert query("inspect", "wire", "--bindings")["bindings"] == result["bindings"]
    assert "targets" not in query("inspect", "wire", "--bindings")
    assert query("inspect", "wire", "--bindings", "--targets") == result
    assert key in buck("mod", "inspect", "wire", "--bindings")
    buck("mod", "inspect", "missing", error="Unknown module")

    # Reuse the lock but observe changes to the selected checkout's BUCK files.
    (sub / "BUCK").write_text('filegroup(name = "changed")\n')
    assert targets("wire") == expected[:2] + ["wire//extras:changed"]
    assert lock.read_bytes() == installed

    # A transitive cell can provide a binding even when its build targets
    # are unavailable to the root. The rule name need not be bindable_alias.
    base_dir = root / "base"
    base_dir.mkdir()
    (base_dir / "defs.bzl").write_text(
        """def _forward(ctx):
    return ctx.attrs.actual.providers
slot = rule(impl = _forward, attrs = {"actual": attrs.dep()}, is_bindable_alias = True)
"""
    )
    source = base_dir / "BUCK"
    source.write_text(
        """load(":defs.bzl", "slot")
filegroup(name = "fallback")
filegroup(name = "other")
slot(name = "backend", actual = select({"DEFAULT": ":fallback"}))
bindable_alias(name = "api", actual = ":backend", visibility = ["PUBLIC"])
"""
    )
    manifest.write_text(
        'module("app", deps={"wire": "acme/lib@1"}, '
        'dev_deps={"test_wire": "acme/lib@1"}, '
        'overrides={"acme/lib": checkout("lib"), "acme/base": checkout("base")})\n'
    )
    buck("mod", "resolve", "--records", "records.json")
    assert query("explain", "acme/lib")["aliases"] == ["test_wire", "wire"]
    assert (
        targets("acme/lib")
        == targets("test_wire")
        == [
            "test_wire//:a",
            "test_wire//:z",
            "test_wire//extras:changed",
        ]
    )
    assert targets("wire")[0] == "wire//:a"
    key = "acme.base//:backend"
    result = query("inspect", "acme/base")
    assert result["alias"] is None
    assert result["targets"] == [{"label": declared, "rule": "bindable_alias"}]
    assert [b["label"] for b in result["bindings"]] == [declared, key]
    assert "transitive" in buck("mod", "inspect", "acme/base")
    default = result["bindings"][1]["default"]
    assert "fallback" in str(default)

    installed = lock.read_bytes()
    config.write_text(config.read_text() + f"\n[label_bindings]\n{key} = wire//:z\n")

    def binding(*args):
        return query("inspect", "acme/base", "--bindings", *args)["bindings"][1]

    assert binding() == {
        "label": key,
        "default": default,
        "actual": "acme.lib//:z",
        "overridden": True,
    }
    assert binding("--bind", key + "=") == result["bindings"][1]
    assert binding("--bind", key + "=test_wire//:a")["actual"] == "acme.lib//:a"
    assert binding()["actual"] == "acme.lib//:z"
    assert "override: acme.lib//:z" in buck("mod", "inspect", "acme/base")
    assert query("explain", "acme/base")["alias"] is None
    assert set(buck("uquery", f"deps({key}, 1)").splitlines()) == {
        key,
        "acme.lib//:z",
    }
    source.write_text(source.read_text().replace('":fallback"', '":other"'))
    assert "other" in str(binding()["default"])

    # A binding can explicitly select the original target.
    with (lib / "BUCK").open("a") as f:
        f.write('bindable_alias(name = "direct", actual = ":z")\n')
    direct = "acme.lib//:direct"
    equal = query("inspect", "wire", "--bind", direct + "=wire//:z")
    assert equal["bindings"][-1] == {
        "label": direct,
        "default": "acme.lib//:z",
        "actual": "acme.lib//:z",
        "overridden": True,
    }
    assert lock.read_bytes() == installed
    (root / "BUCK").write_text(f'alias(name = "invalid", actual = "{declared}")\n')
    buck("targets", "//:invalid", error="unknown cell alias")


if __name__ == "__main__":
    for test in (aliases, compatibility, modules, inspect):
        with TemporaryDirectory() as directory:
            verify(Path(sys.argv[1]).resolve(), Path(directory).resolve(), test)
