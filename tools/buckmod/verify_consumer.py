"""Build a named C++ module through a producer lock with local and Git dependencies."""

import shutil
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def verify(root, binary):
    config = (HERE / "buckconfig").read_text()
    config = config.replace("[cells]", "[cells]\nbuckmod = .buckmod/buckmod")
    config = config.replace("[external_cells]", "[external_cells]\nbuckmod = bundled")
    config = config.replace("[cell_mappings]", "[cell_mappings]\nbuckmod = root")
    producer = root / "vendor"
    producer.mkdir()
    (producer / ".buckconfig").write_text(config)
    (producer / "MODULE.bzl").write_text('module("library")\n')
    (producer / "BUCK").write_text(
        'cxx_module(name="api", module="lib", srcs=["lib.cppm"], visibility=["PUBLIC"])\n'
    )
    interface = producer / "lib.cppm"
    interface.write_text("export module lib;\nexport int value(){return 42;}\n")

    def buck(*args, cwd=root):
        return subprocess.check_output([binary, *args], cwd=cwd, text=True, timeout=180)

    # Resolve the producer in its own workspace before the root takes
    # ownership of cell mappings and toolchains.
    try:
        buck("mod", "resolve", cwd=producer)
    finally:
        buck("kill", cwd=producer)
    (root / ".buckconfig").write_text(config)
    shutil.copytree(HERE / "toolchains", root / "tests/toolchains")
    (root / "MODULE.bzl").write_text(
        'module("app", deps={"library":local("vendor")})\n'
    )
    (root / "BUCK").write_text(
        'cxx_module_binary(name="app", srcs=["main.cc"], deps=["library//:api"])\n'
    )
    (root / "main.cc").write_text(
        'import lib;\n#include <cstdio>\nint main(){std::printf("%d\\n", value());}\n'
    )
    try:
        buck("mod", "resolve")
        buck("mod", "check")
        assert buck("run", "//:app").strip() == "42"
        lock = root / ".buckconfig.d/modules.lock"
        installed = lock.read_bytes()
        interface.write_text("export module lib;\nexport int value(){return 43;}\n")
        assert buck("run", "//:app").strip() == "43"
        assert lock.read_bytes() == installed

        # A Git pin must select the committed interface even as the local
        # checkout continues to change.
        def git(*args):
            return subprocess.check_output(
                [
                    "git",
                    "-c",
                    "user.name=Producer",
                    "-c",
                    "user.email=test@example.org",
                    "-c",
                    "commit.gpgsign=false",
                    "-c",
                    "core.hooksPath=/dev/null",
                    *args,
                ],
                cwd=producer,
                text=True,
                timeout=30,
            ).strip()

        git("init", "--quiet")
        git("add", "-f", "BUCK", "lib.cppm", "MODULE.bzl", ".buckconfig.d/modules.lock")
        git("commit", "--quiet", "-m", "Export the library")
        revision = git("rev-parse", "HEAD")
        interface.write_text("export module lib;\nexport int value(){return 44;}\n")
        assert buck("run", "//:app").strip() == "44"
        (root / "MODULE.bzl").write_text(
            f'module("app", deps={{"library":git("{producer.as_uri()}", commit="{revision}")}})\n'
        )
        buck("mod", "resolve")
        buck("mod", "check")
        assert buck("run", "//:app").strip() == "43"
    finally:
        buck("kill")


if __name__ == "__main__":
    with TemporaryDirectory(prefix="buck-consumer-") as tmp:
        verify(Path(tmp).resolve(), Path(sys.argv[1]).resolve())
