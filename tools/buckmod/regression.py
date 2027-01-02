"""Run the Buckmod fork's Linux regressions against one Buck2 binary."""

import argparse
import json
import os
import subprocess
import sys
import tomllib
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
DEFAULT = ("unit", "cells", "commands", "cpp", "ide", "rust")


def run(label, *args, **env):
    print(f"\n==> {label}", flush=True)
    subprocess.run(args, cwd=ROOT, check=True, env={**os.environ, **env})


def build():
    print("\n==> Build Buck2 with bundled Prelude and resolver", flush=True)
    # Cargo reports the executable even on a cache hit or with a custom target directory.
    output = subprocess.check_output(
        [
            "cargo",
            "build",
            "--locked",
            "--bin",
            "buck2",
            "--message-format=json-render-diagnostics",
        ],
        cwd=ROOT,
        text=True,
    )
    for line in output.splitlines():
        event = json.loads(line)
        if event.get("executable") and event["target"]["name"] == "buck2":
            return Path(event["executable"])
    raise RuntimeError("Cargo did not report a buck2 executable")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--buck2", type=Path, help="Use an existing binary and skip cargo build"
    )
    parser.add_argument(
        "--suite",
        action="append",
        choices=(*DEFAULT, "clice"),
        help="Run only the selected suite (repeatable)",
    )
    parser.add_argument(
        "--clice",
        type=Path,
        default=os.getenv("CLICE_EXECUTABLE"),
        help="Enable LSP tests with this Buck2-aware clice",
    )
    options = parser.parse_args()
    if not __debug__ or os.getenv("PYTHONOPTIMIZE") not in (None, "", "0"):
        parser.error("Tests require Python assertions. Disable Python optimization.")
    suites = options.suite or [*DEFAULT, *(["clice"] if options.clice else [])]
    if "clice" in suites and not options.clice:
        parser.error("--suite clice requires --clice or CLICE_EXECUTABLE")
    if options.clice and "clice" in suites:
        options.clice = options.clice.resolve(strict=True)
    if not options.suite and not options.clice:
        print(
            "Optional clice LSP tests disabled. Supply --clice to include them.",
            flush=True,
        )

    pinned = tomllib.loads((ROOT / "rust-toolchain.toml").read_text())["toolchain"][
        "channel"
    ]
    os.environ["RUSTUP_TOOLCHAIN"] = pinned
    os.environ.pop("RUSTC_BOOTSTRAP", None)
    if "unit" in suites:
        run(
            "Rust unit tests",
            "cargo",
            "test",
            "--locked",
            "--lib",
            "--no-fail-fast",
            "-p",
            "buck2_common",
            "-p",
            "buck2_external_cells",
            "-p",
            "buck2_interpreter_for_build",
        )
        for script in ("test_stdlib.py", "test_launcher.py"):
            run(script, sys.executable, HERE / script)

    if set(suites) - {"unit"}:
        binary = options.buck2.resolve(strict=True) if options.buck2 else build()
        os.environ["BUCK2"] = str(binary)
        run("Buck2 under test", binary, "--version")

        def verify(name, *args, **env):
            run(
                " ".join(map(str, (name, *args))),
                sys.executable,
                HERE / f"verify_{name}.py",
                binary,
                *args,
                **env,
            )

        if "cells" in suites:
            verify("archive")
            run("Scoped cells and bindings", sys.executable, HERE / "verify.py", binary)
        if "commands" in suites:
            verify("commands")
        if "cpp" in suites:
            verify("consumer")
            for compiler in ("clang", "gcc"):
                run(
                    f"C++ modules with {compiler}",
                    sys.executable,
                    HERE / "modules.py",
                    "-c",
                    f"smoke.compiler={compiler}",
                )
        if "ide" in suites:
            verify("ide")
        if "rust" in suites:
            for mode in ("stable", "bundled", "nightly"):
                channel = pinned if mode == "nightly" else "stable"
                verify("rust", "--mode", mode, RUSTUP_TOOLCHAIN=channel)
        if "clice" in suites:
            verify("clice", options.clice)
    print(f"\nPassed {', '.join(dict.fromkeys(suites))}", flush=True)


if __name__ == "__main__":
    main()
