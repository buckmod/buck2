"""Exercise scoped BXL alias dispatch."""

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


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(), Path(directory).resolve(), aliases)
