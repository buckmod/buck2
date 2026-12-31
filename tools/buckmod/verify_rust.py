"""Exercise the bundled Prelude's Rust and C++ link graph on Linux or macOS."""

import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent


def trace_stable_compiler(work):
    # aquery exposes command lines but omits the action environment. Record
    # both at the compiler boundary, including arguments from response files.
    trace = work.parent / "trace"
    trace.mkdir()
    rustc = shutil.which("rustc")
    assert rustc
    wrapper = trace / "rustc"
    wrapper.write_text(
        f"""#!{sys.executable}
import json, os, sys
from pathlib import Path

args = []
for arg in sys.argv[1:]:
    if arg.startswith("@"):
        args.extend(Path(arg[1:]).read_text().splitlines())
    else:
        args.append(arg)
Path(__file__).with_name(str(os.getpid()) + ".json").write_text(
    json.dumps([args, "RUSTC_BOOTSTRAP" in os.environ])
)
os.execv({rustc!r}, [{rustc!r}, *sys.argv[1:]])
"""
    )
    wrapper.chmod(0o755)
    os.environ["PATH"] = str(trace) + os.pathsep + os.environ["PATH"]
    return trace


def check_stable_compiler(trace):
    compiled = False
    for path in trace.glob("*.json"):
        args, bootstrap = json.loads(path.read_text())
        assert not bootstrap, args
        assert not any(arg.startswith("-Z") for arg in args), args
        compiled |= any(arg.endswith("counter.rs") for arg in args)
    assert compiled, "Expected to observe the stable compilation of counter.rs"


def verify(buck, work, mode):
    shutil.copytree(HERE / "rust", work, dirs_exist_ok=True)
    config = (HERE / "buckconfig").read_text().replace("tests/toolchains", "toolchains")
    (work / ".buckconfig").write_text(config)

    def run(command, *args, reject=None):
        result = subprocess.run(
            [buck, command, "-c", f"test.rust={mode}", *args],
            cwd=work,
            check=False,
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

    # The metadata scan uses rustc -Zls. Stable checks the rlib at compile time.
    scans = run(
        "aquery",
        "attrfilter('category', 'rust_global_allocator_scan', deps(//:shared))",
    )
    assert bool(scans) == (mode == "nightly"), (mode, scans)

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
        work = Path(tmp) / "project"
        if options.mode == "stable":
            trace = trace_stable_compiler(work)
        try:
            verify(buck, work, options.mode)
            if options.mode == "stable":
                check_stable_compiler(trace)
        finally:
            subprocess.run([buck, "kill"], cwd=work, capture_output=True, check=False)


if __name__ == "__main__":
    main()
