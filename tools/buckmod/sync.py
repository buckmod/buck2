"""Stage the Buckmod Starlark files selected by the resolver checkout."""

import json
import sys
from pathlib import Path


def stage(source: Path, output: Path) -> None:
    dest = output / "buckmod"
    selected = {}
    dest.mkdir(parents=True, exist_ok=True)
    for entry in json.loads((source / "bundle.json").read_bytes()):
        if (
            not isinstance(entry, str)
            or not entry
            or Path(entry).name != entry
            or entry == ".."
        ):
            raise ValueError(f"invalid bundle path {entry!r}")
        path = source / entry
        for file in sorted(path.rglob("*")) if path.is_dir() else [path]:
            if file.suffix not in {".bzl", ".bxl"}:
                continue
            if file.is_symlink() or not file.resolve().is_relative_to(source.resolve()):
                raise ValueError(f"invalid source {file}")
            selected[file.relative_to(source)] = file.read_bytes()
    for name in ("defs.bzl", "mod.bxl"):
        if Path(name) not in selected:
            raise ValueError(f"missing Buckmod entry point {name}")

    for path in dest.rglob("*"):
        if path.is_symlink():
            raise ValueError(f"invalid bundle entry {path}")
        if path.suffix in {".bzl", ".bxl"} and path.relative_to(dest) not in selected:
            path.unlink()
    for name, content in selected.items():
        target = dest / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(content)


if __name__ == "__main__":
    stage(Path(sys.argv[1]), Path(__file__).resolve().parents[2])
