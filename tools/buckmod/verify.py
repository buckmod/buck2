"""Check archive cells, per-cell names and direct CLI access with a real Buck2 daemon."""

import os
import subprocess
import sys
import tarfile
from functools import partial
from hashlib import sha256
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread


def verify(buck2: Path, work: Path) -> None:
    root = work / "consumer"
    root.mkdir()
    source = work / "pkg"
    source.mkdir()
    (source / "BUCK").write_text(
        'load("@hook//:defs.bzl", "data")\ndata(glob(["*.txt"]))\n'
    )
    (source / "file.txt").write_text("archive input\n")
    (source / ".buckconfig").write_text(
        "[label_bindings]\npkg//api:chosen = //:private\n"
    )
    (source / "api").mkdir()
    (source / "api/BUCK").write_text(
        """bindable_alias(name="chosen", actual="hook//:lib", visibility=["PUBLIC"])
bindable_alias(name="other", actual="hook//:lib")
alias(name="fixed", actual="hook//:lib")
"""
    )
    (source / "restricted").mkdir()
    (source / "restricted/BUCK").write_text(
        'bindable_alias(name="chosen", actual="hook//:lib", within_view=["hook//:lib"])\n'
    )
    (source / "escape").mkdir()
    (source / "escape/BUCK").write_text(
        'alias(name="read", actual="vendor//:lib")\n'
    )
    (source / "import").mkdir()
    (source / "import/BUCK").write_text('load("@vendor//:defs.bzl", "data")\n')
    archive = work / "pkg.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(source, "release")
    digest = sha256(archive.read_bytes()).hexdigest()
    (root / "adapter").mkdir()
    (root / "adapter/defs.bzl").write_text(
        'def data(files):\n    native.filegroup(name="data", srcs=files, visibility=["PUBLIC"])\n'
    )
    (root / "adapter/BUCK").write_text('filegroup(name="direct", srcs=[])\n')
    (root / "adapter/hidden").mkdir()
    (root / "adapter/hidden/BUCK").write_text('filegroup(name="bad", srcs=["pkg//:data"])\n')
    (root / "BUCK").write_text('filegroup(name="app", srcs=["pkg//:data"])\n')

    def buck(*args: str, error: str = "") -> str:
        result = subprocess.run(
            [buck2, *args],
            check=False,
            cwd=root,
            text=True,
            capture_output=True,
            timeout=120,
            env={**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"},
        )
        if bool(result.returncode) != bool(error) or error not in result.stderr:
            raise RuntimeError(f"buck2 {args} exited {result.returncode}\n{result.stdout}{result.stderr}")
        return result.stdout

    handler = partial(SimpleHTTPRequestHandler, directory=str(work))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        config = f"""[cells]
root = .
pkg = pkg
adapter = adapter
prelude = prelude
toolchains = toolchains
none = none
[external_cells]
prelude = bundled
pkg = archive
[external_cell_pkg]
url = http://127.0.0.1:{server.server_port}/pkg.tar.gz
sha256 = {digest}
strip_prefix = release
[buck2]
strict_cell_mappings = true
[cell_mappings]
root = pkg,prelude,toolchains
pkg = hook=adapter
prelude = toolchains,config=prelude,ovr_config=prelude,fbcode=none,fbcode_macros=none,fbsource=none,buck=none
[build]
execution_platforms = prelude//platforms:default
[parser]
target_platform_detector_spec = target://...->prelude//platforms:default
"""
        path = root / ".buckconfig"
        path.write_text(config)
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            buck("build", "//:app")
            buck("targets", "adapter//:direct")
            buck("targets", "adapter//hidden:bad", error="unknown cell alias")
            # A cached load must follow the new alias in the importing cell.
            (root / "other").mkdir()
            (root / "other/defs.bzl").write_text(
                'def data(files):\n    native.filegroup(name="remapped", srcs=files)\n'
            )
            mapped = config.replace("adapter = adapter\n", "adapter = adapter\nother = other\n")
            path.write_text(mapped.replace("hook=adapter", "hook=other"))
            assert buck("targets", "pkg//:").strip() == "pkg//:remapped"
            path.write_text(mapped)
            assert buck("targets", "pkg//:").strip() == "pkg//:data"
            path.write_text(config.replace("pkg = hook=adapter\n", ""))
            buck("build", "//:app", error="unknown cell alias")
            path.write_text(config.replace(digest, "0" * 64))
            buck("targets", "pkg//:data", error="0" * 64)
            path.write_text(config)
            buck("build", "//:app")
            verify_platforms(root, config, buck)
            (root / "BUCK").write_text('filegroup(name="app", srcs=["adapter//:direct"])\n')
            buck("targets", "//:app", error="unknown cell alias")
            verify_bindings(root, config, buck)
        finally:
            server.shutdown()
            buck("kill")


def verify_platforms(root: Path, config: str, buck) -> None:
    path = root / ".buckconfig"
    (root / "platforms").mkdir()
    (root / "platforms/BUCK").write_text(
        """platform(name="fallback", constraint_values=[], visibility=["PUBLIC"])
platform(name="explicit", constraint_values=[], visibility=["PUBLIC"])
filegroup(name="own", srcs=[], default_target_platform=":explicit")
"""
    )
    # The archive cannot see the root cell. The workspace resolves its fallback.
    buck("cquery", "pkg//:data", error="(<unspecified>)")
    path.write_text(config + "default_target_platform = //platforms:fallback\n")
    assert "(root//platforms:fallback#" in buck("cquery", "pkg//:data")
    assert "(prelude//platforms:default#" in buck("cquery", "//:app")
    assert "(root//platforms:explicit#" in buck("cquery", "//platforms:own")
    assert "(root//platforms:fallback#" in buck(
        "cquery", "//platforms:own", "--target-platforms", "//platforms:fallback"
    )
    path.write_text(
        config.split("target_platform_detector_spec")[0]
        + "default_target_platform = prelude//platforms:default\n"
    )
    assert "(prelude//platforms:default#" in buck("cquery", "pkg//:data")
    buck("build", "pkg//:data")
    buck(
        "cquery",
        "pkg//:data",
        "-c",
        "parser.default_target_platform=//...",
        error="Error parsing parser.default_target_platform",
    )
    path.write_text(config)


def verify_bindings(root: Path, config: str, buck) -> None:
    # The root sees front, front sees pkg, and only pkg sees adapter.
    # The same label hook//:lib names different targets in the root and pkg.
    config = config.replace("root = .\n", "root = .\nfront = front\nvendor = vendor\n")
    config = config.replace(
        "root = pkg,prelude,toolchains",
        "root = front,hook=vendor,prelude,toolchains\nfront = pkg",
    )
    path = root / ".buckconfig"
    path.write_text(config)
    (root / "front").mkdir()
    (root / "front/BUCK").write_text(
        'alias(name="api", actual="pkg//api:chosen", visibility=["PUBLIC"])\n'
    )
    (root / "vendor").mkdir()
    (root / "vendor/defs.bzl").write_text('data = "private"\n')
    for cell in ("vendor", "adapter"):
        (root / cell / "file.txt").write_text(cell)
        (root / cell / "BUCK").write_text(
            'export_file(name="lib", src="file.txt", visibility=["PUBLIC"])\n'
        )
    (root / "file.txt").write_text("root")
    (root / "BUCK").write_text(
        """alias(name="app", actual="front//:api", visibility=["PUBLIC"])
export_file(name="lib", src="file.txt", visibility=["PUBLIC"])
export_file(name="private", src="file.txt")
"""
    )
    (root / "switch").mkdir()
    (root / "switch/BUCK").write_text(
        """config_setting(name="use_vendor", values={"test.backend":"vendor"})
alias(name="selected", visibility=["PUBLIC"],
      actual=select({":use_vendor":"hook//:lib", "DEFAULT":"//:lib"}))
"""
    )

    def built(*flags: str) -> str:
        output = buck("build", "//:app", "--show-simple-output", *flags).strip()
        return (root / output).read_text()

    def edge(target: str, *flags: str) -> set[str]:
        return set(buck("uquery", f"deps({target}, 1)", *flags).splitlines()) - {target}

    key = "pkg//api:chosen"
    bound = ("--bind", f"{key}=hook//:lib")
    assert built() == "adapter"
    selected = ("--bind", f"{key}=//switch:selected")
    vendor = ("-c", "test.backend=vendor")
    assert built(*selected) == "root"
    direct = buck(
        "cquery", f"deps({key})", *selected, *vendor,
        "-c", "parser.default_target_platform=prelude//platforms:default",
    )
    assert "vendor//:lib (prelude//platforms:default#" in direct
    assert built(*selected, *vendor) == "vendor"
    assert built(*vendor) == "adapter"
    assert built(*selected) == "root"
    assert built(*bound) == "vendor"
    assert edge(key, *bound) == {"vendor//:lib"}
    all_bindings = buck("uquery", 'attrregexfilter(buck.binding, ".+", pkg//api:)', *bound)
    assert set(all_bindings.splitlines()) == {key, "pkg//api:other"}
    assert (
        buck(
            "uquery", "attrfilter(buck.binding, overridden, pkg//api:)", *bound
        ).strip()
        == key
    )
    assert (
        buck("uquery", "attrfilter(buck.binding, default, pkg//api:)", *bound).strip()
        == "pkg//api:other"
    )
    configured = buck(
        "cquery", "attrfilter(buck.binding, overridden, deps(//:app))", *bound
    )
    assert configured.split()[0] == key
    assert "vendor//:lib" in buck("cquery", "deps(//:app)", *bound)
    assert edge("pkg//api:other", *bound) == {"adapter//:lib"}
    assert edge("pkg//api:fixed", "--bind=pkg//api:fixed=//:lib") == {"adapter//:lib"}
    assert built() == "adapter"

    path.write_text(config + f"\n[label_bindings]\n{key} = //:lib\n")
    assert built() == "root"
    assert built(*bound) == "vendor"
    assert built(*bound, "--bind", f"{key}=") == "adapter"
    assert built(*bound, "--bind", f"{key}=//:lib") == "root"
    assert built() == "root"
    overrides = root / "overrides.bcfg"
    overrides.write_text(f"[label_bindings]\n{key} = //:lib\n")
    config_file = ("--config-file", str(overrides))
    assert built(*bound, *config_file) == "root"
    assert built(*config_file, *bound) == "vendor"

    buck("targets", "pkg//escape:read", *bound, error="unknown cell alias")
    buck("targets", "pkg//import:", *bound, error="unknown cell alias")
    buck("build", "//:app", "--bind", f"{key}=adapter//:lib", error="unknown cell alias")
    buck("build", "//:app", "--bind", f"{key}=//:private", error="is not visible")
    buck("build", "//:app", "--bind", f"{key}=//:app", error="cycle")
    buck("build", "//:app", "--bind", f"{key}=:lib", error="must be absolute")
    buck("build", "//:app", "--bind", f"{key}=//...", error="target literal")
    buck("build", "//:app", "--bind", "bad=//:lib", error="canonical alias label")
    buck("build", "//:app", "--bind", "//api:chosen=//:lib", error="canonical label")
    buck("build", "//:app", "--bind", key, error="Expected `--bind")
    buck("build", "//:app", "--bind", f"{key}=vendor//:lib", error="unknown cell alias")
    buck(
        "targets",
        "pkg//restricted:chosen",
        "--bind",
        "pkg//restricted:chosen=hook//:lib",
        error="within_view",
    )
    # An attribute default would grant a within_view exemption.
    (root / "invalid").mkdir()
    (root / "invalid/BUCK").write_text('load(":defs.bzl", "bad")\nbad(name="bad")\n')
    for attrs, options in [
        ('{"actual": attrs.dep(default = "//:lib")}', ""),
        ("{}", ""),
        ('{"actual": attrs.string()}', ""),
        ('{"actual": attrs.exec_dep()}', ""),
        ('{"actual": attrs.dep()}', "is_toolchain_rule = True,"),
        ('{"actual": attrs.dep()}', "is_configuration_rule = True,"),
    ]:
        (root / "invalid/defs.bzl").write_text(
            f"""def _impl(ctx):
    return ctx.attrs.actual.providers

bad = rule(
    impl = _impl,
    attrs = {attrs},
    is_bindable_alias = True,
    {options}
)
"""
        )
        buck("targets", "//invalid:bad", error="required `actual` attribute")

    # Revoking the root alias invalidates a previously successful binding.
    path.write_text(config.replace("hook=vendor,", ""))
    buck("build", "//:app", *bound, error="unknown cell alias")
    assert built() == "adapter"
    path.write_text(config.replace("root = front,hook=vendor,prelude,toolchains", ""))
    buck("targets", key, *bound, error="unknown cell alias")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(), Path(directory).resolve())
