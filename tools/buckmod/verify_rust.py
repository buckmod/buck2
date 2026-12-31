"""Exercise the bundled Prelude's Rust and C++ link graph on Linux or macOS."""

import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent


def verify(buck, work, mode):
    shutil.copytree(HERE / "rust", work, dirs_exist_ok=True)
    config = (HERE / "buckconfig").read_text().replace("tests/toolchains", "toolchains")
    (work / ".buckconfig").write_text(config)

    def run(command, *args, reject=None):
        result = subprocess.run(
            [buck, command, "-c", f"test.rust={mode}", *args],
            cwd=work,
            text=True,
            capture_output=True,
        )
        output = result.stdout + result.stderr
        if reject:
            if result.returncode == 0 or reject not in output:
                raise AssertionError(f"Expected {reject!r} in {output}")
        elif result.returncode:
            raise RuntimeError(output)
        return result.stdout.strip()

    run("test", "//:unit")
    run("build", "//:left[check]")
    # Verify the rustc staticlib contract with an independent native link.
    path = run("build", "--show-output", "//:right[staticlib]").split(maxsplit=1)[1]
    libs = ["-ldl", "-lpthread", "-lm"] if sys.platform == "linux" else []
    subprocess.run(
        ["c++", "shared.cc", path, *libs, "-o", "consumer"], cwd=work, check=True
    )
    subprocess.run([work / "consumer"], cwd=work, check=True)
    if mode == "bundled":
        return

    run("run", "//:cpp")
    if mode == "nightly":
        return

    run("run", "//:rust")
    run("run", "//:shared")
    run("run", "-c", "test.panic=abort", "//:cpp")
    run("run", "-c", "test.panic=abort", "//:rust")
    run("build", "//:allocator[static_pic]", reject="Move #[global_allocator]")
    run("build", "-c", "test.panic=immediate-abort", "//:cpp", reject="panic_runtime")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("buck2", type=Path)
    parser.add_argument(
        "--mode", choices=("stable", "rustup", "nightly", "bundled"), default="stable"
    )
    options = parser.parse_args()
    os.environ.pop("RUSTC_BOOTSTRAP", None)
    buck = options.buck2.resolve()
    with tempfile.TemporaryDirectory(prefix="buck-rust-") as tmp:
        work = Path(tmp)
        try:
            verify(buck, work, options.mode)
        finally:
            subprocess.run([buck, "kill"], cwd=work, capture_output=True)


if __name__ == "__main__":
    main()
