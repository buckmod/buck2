"""Exercise C/C++ editor discovery against a Buck2 with bundled Prelude."""

import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
CLIENT = HERE.parents[1] / "integrations/cxx-project/cxx-project"


def verify(work, buck):
    shutil.copyfile(HERE / "buckconfig", work / ".buckconfig")
    shutil.copytree(HERE / "toolchains", work / "tests/toolchains")
    tools = work / "tests/toolchains/BUCK"
    tools.write_text(
        'load("@prelude//tests:test_toolchain.bzl", "noop_test_toolchain")\n'
        'load("@prelude//toolchains:remote_test_execution.bzl", "remote_test_execution_toolchain")\n'
        + tools.read_text()
        + '\nremote_test_execution_toolchain(name="remote_test_execution", visibility=["PUBLIC"])\n'
        + '\nnoop_test_toolchain(name="test", visibility=["PUBLIC"])\n'
    )
    shutil.copytree(HERE / "network", work / "network")

    def run(*args, success=True):
        result = subprocess.run(
            [sys.executable, CLIENT, "--buck2", buck, *args],
            cwd=work,
            text=True,
            check=False,
            capture_output=True,
        )
        if (result.returncode == 0) != success:
            raise AssertionError((args, result.stdout, result.stderr))
        return result

    def project(*args):
        model = json.loads(run("develop", *args).stdout)
        assert model["version"] == 1 and Path(model["directory"]) == work
        targets = model["targets"]
        for key in model["roots"].values():
            assert key in targets
        for node in targets.values():
            for key in (
                node["deps"]
                + node["exported_deps"]
                + list(node["imports"].values())
                + list(node["exports"].values())
            ):
                assert key in targets
        return model

    def discover(**request):
        result = run("develop-json", json.dumps(request))
        progress, finished = map(json.loads, result.stdout.splitlines())
        assert progress["kind"] == "progress" and finished["kind"] == "finished"
        return finished["project"]

    def write(name, text):
        (work / name).write_text(text + "\n")

    write("flags.bzl", 'FLAGS = ["-DAPI=1"]')
    (work / "schema").mkdir()
    write("schema/value.idl", "#define N 1")
    write(
        "schema/BUCK",
        """
genrule(name="schema", srcs=["value.idl"], out="value.inc", cmd="cat $SRCS > $OUT",
        visibility=["PUBLIC"])
""",
    )
    write(
        "BUCK",
        """
load(":flags.bzl", "FLAGS")
genrule(name="header", srcs=["//schema:schema"], out="n.h", cmd="cat $SRCS > $OUT",
        has_content_based_path=False)
genrule(name="source", out="generated.cc", cmd="echo 'int generated;' > $OUT")
genrule(name="unrelated", out="noop", srcs=["main.cc", ":missing"], cmd="touch $OUT")
prebuilt_cxx_library(name="sdk", header_only=True, exported_headers=["sdk.h"])
cxx_library(name="native", exported_headers={"n.h":":header"}, headers=["private.h"],
            srcs=["a.c", ("a.cc", ["-DONE"]), ("a.cc", ["-DTWO"]), ":source"],
            exported_preprocessor_flags=FLAGS, exported_deps=[":sdk"])
cxx_binary(name="app", srcs=["main.cc"], deps=[":native"])
alias(name="alias", actual=":app")
cxx_test(name="test", srcs=["test.cc"], deps=[":native"])
constraint(name="opt", default="debug", values=["debug","release"], visibility=["PUBLIC"])
[platform(name=k, constraint_values=[":opt["+k+"]"]) for k in ["debug","release"]]
[configured_alias(name=k+"_app", actual=":app", platform=":"+k) for k in ["debug","release"]]
""",
    )
    for name in ("private.h", "sdk.h", "a.cc", "a.c", "test.cc"):
        write(name, "")
    write("main.cc", "#include <n.h>\nint main(){return N - API;}")
    model = project("--targets", "root//:alias")
    assert str(work / "flags.bzl") in model["buildfiles"]
    assert str(work / "BUCK") in model["buildfiles"]
    assert str(work / "schema/BUCK") in model["buildfiles"]
    assert model["codegen_inputs"] == [str(work / "schema/value.idl")]
    nodes = {n["label"]: n for n in model["targets"].values()}
    assert set(nodes) == {"root//:app", "root//:native", "root//:sdk"}
    native = nodes["root//:native"]
    assert native["headers"] == [str(work / "private.h")]
    assert len(native["generated"]) == 2
    assert all(Path(f).is_file() for f in native["generated"])
    assert native["exported_headers"][0] in native["generated"]
    assert nodes["root//:sdk"]["exported_headers"] == [str(work / "sdk.h")]
    assert len(native["contexts"]) == 2
    variants = [
        u["arguments"][0]
        for c in native["contexts"]
        for u in c["units"]
        if u["file"].endswith("/a.cc")
    ]
    assert variants == ["-DONE", "-DTWO"], variants
    (context,) = nodes["root//:app"]["contexts"]
    assert "-DAPI=1" in context["arguments"]
    subprocess.run(
        [*context["arguments"], *context["units"][0]["arguments"], "-o", "main.o"],
        cwd=work,
        check=True,
    )
    assert discover(path=str(work / "main.cc"))["targets"] == model["targets"]
    header = Path(native["exported_headers"][0])
    assert header.read_text().strip() == "#define N 1"
    write("schema/value.idl", "#define N 2")
    assert project("--targets", "root//:alias") == model
    assert header.read_text().strip() == "#define N 2"
    assert len(discover(path="private.h")["targets"]) == 2
    assert discover(buildfile="BUCK")["targets"].keys() >= model["targets"].keys()
    assert len(project("--targets", "root//:test")["targets"]) == 3
    both = project("--targets", "root//:debug_app", "root//:release_app")
    assert len(set(both["roots"].values())) == 2
    assert len(both["targets"]) == 6
    for root in both["roots"].values():
        (dep,) = both["targets"][root]["deps"]
        assert root.split(" (")[1] == dep.split(" (")[1]

    # A save in a dependency must check the configuration behind the alias.
    report = subprocess.run(
        [
            buck,
            "bxl",
            "prelude//cxx/ide.bxl:check",
            "--",
            "--file",
            str(work / "a.cc"),
            "--targets",
            "root//:debug_app",
        ],
        cwd=work,
        text=True,
        capture_output=True,
        check=True,
    )
    debug = project("--targets", "root//:debug_app")
    (app,) = debug["roots"].values()
    (owner,) = debug["targets"][app]["deps"]
    assert list(json.loads(report.stdout)["diagnostics"]) == [owner]

    write("network/facade.cppm", "export module facade;\nimport net;")
    config = (work / "network/BUCK").read_text()

    def visibility(attr):
        write(
            "network/BUCK",
            config
            + f"""
cxx_module(name="facade", srcs=["facade.cppm"], {attr}=[":network"])
cxx_module_binary(name="consumer", srcs=["main.cc"], deps=[":facade"])
""",
        )
        graph = project("--targets", "root//network:consumer")
        (root,) = graph["roots"].values()
        app = graph["targets"][root]
        facade = graph["targets"][app["deps"][0]]
        assert set(facade["imports"]) == {"net", "net.http"}
        assert "facade" in app["imports"]
        assert all(
            not arg.startswith(("@", "-fmodule-file"))
            for c in app["contexts"]
            for arg in c["arguments"]
        )
        return app

    private = visibility("deps")
    assert "net" not in private["imports"]
    check = ("check", "--targets", "root//network:consumer")
    failure = run(*check, success=False)
    assert "not visible" in failure.stderr, failure
    public = visibility("exported_deps")
    assert public["contexts"] == private["contexts"]
    assert public["imports"]["net"] == public["imports"]["net.http"]
    report = json.loads(run(*check).stdout)
    (paths,) = report["diagnostics"].values()
    assert len(paths) == 1 and Path(paths[0]).is_file()
    write("network/main.cc", "import unfinished;")
    assert project("--metadata-only", "--targets", "root//network:consumer")["targets"]

    (work / "broken").mkdir()
    write(
        "broken/BUCK",
        """
genrule(name="gen", out="broken.cc", cmd="echo BROKEN_IDE_SOURCE >&2; exit 1")
cxx_library(name="bad", srcs=[":gen"])
""",
    )
    broken = ("--targets", "root//broken:bad")
    metadata = project("--metadata-only", *broken)
    (node,) = metadata["targets"].values()
    (source,) = node["generated"]
    assert not Path(source).exists()
    failure = run("develop", *broken, success=False)
    assert "BROKEN_IDE_SOURCE" in failure.stderr, failure
    assert not list(work.rglob("compile_commands.json"))
    error = run("develop-json", '{"path":"flags.bzl"}', success=False)
    assert json.loads(error.stdout.splitlines()[-1])["kind"] == "error"


if __name__ == "__main__":
    binary = Path(sys.argv[1]).resolve()
    with tempfile.TemporaryDirectory(prefix="buck-cxx-ide-") as tmp:
        try:
            verify(Path(tmp).resolve(), binary)
        finally:
            subprocess.run([binary, "kill"], cwd=tmp, check=False, capture_output=True)
