"""Verify that persisted archive cells can serve a new target offline."""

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


def verify(binary: Path, work: Path) -> None:
    root = work / "consumer"
    root.mkdir()
    source = work / "pkg"
    source.mkdir()
    (source / "BUCK").write_text(
        'export_file(name="first")\nexport_file(name="second")\n'
    )
    for name in ("first", "second"):
        (source / name).write_text(name)
    archive = work / "pkg.tar.gz"
    with tarfile.open(archive, "w:gz") as tar:
        tar.add(source, "release")

    def buck(*args: str) -> str:
        return subprocess.check_output(
            [binary, *args],
            cwd=root,
            env={**os.environ, "NO_PROXY": "127.0.0.1", "no_proxy": "127.0.0.1"},
            text=True,
            timeout=90,
        ).strip()

    def check(name: str) -> None:
        output = buck("build", f"pkg//:{name}", "--show-simple-output")
        assert (root / output).read_text() == name

    handler = partial(SimpleHTTPRequestHandler, directory=str(work))
    with ThreadingHTTPServer(("127.0.0.1", 0), handler) as server:
        (root / ".buckconfig").write_text(
            f"""[cells]
root = .
pkg = pkg
prelude = prelude
toolchains = toolchains
none = none
[cell_aliases]
config = prelude
ovr_config = prelude
fbcode = none
fbsource = none
buck = none
[external_cells]
prelude = bundled
pkg = archive
[external_cell_pkg]
url = http://127.0.0.1:{server.server_port}/pkg.tar.gz
sha256 = {sha256(archive.read_bytes()).hexdigest()}
strip_prefix = release
[buck2]
sqlite_materializer_state = true
[build]
execution_platforms = prelude//platforms:default
[parser]
target_platform_detector_spec = target:pkg//...->prelude//platforms:default
"""
        )
        Thread(target=server.serve_forever, daemon=True).start()
        try:
            check("first")
        finally:
            server.shutdown()
            buck("kill")

    try:
        check("second")
    finally:
        buck("kill")


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(sys.argv[1]).resolve(), Path(directory).resolve())
