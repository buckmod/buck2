"""Check that each DotSlash platform refers to its own release asset."""

import hashlib
import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory


def verify(root):
    triples = {
        "linux-aarch64": "aarch64-unknown-linux-gnu",
        "linux-x86_64": "x86_64-unknown-linux-gnu",
        "macos-aarch64": "aarch64-apple-darwin",
    }
    for triple in triples.values():
        (root / f"buck2-{triple}.tar.zst").write_bytes(triple.encode())
    tag = "2026-12-15.2"
    subprocess.run(
        [
            sys.executable,
            Path(__file__).with_name("launcher.py"),
            root,
            "buckmod/buck2",
            tag,
        ],
        check=True,
    )
    script = root / "buck2"
    assert script.stat().st_mode & 0o111 == 0o111
    shebang, data = script.read_text().split("\n", 1)
    assert shebang == "#!/usr/bin/env dotslash"
    platforms = json.loads(data)["platforms"]
    assert platforms.keys() == triples.keys()
    for platform, triple in triples.items():
        url = f"https://github.com/buckmod/buck2/releases/download/{tag}/buck2-{triple}.tar.zst"
        assert platforms[platform] == {
            "size": len(triple),
            "hash": "sha256",
            "digest": hashlib.sha256(triple.encode()).hexdigest(),
            "format": "tar.zst",
            "path": "bin/buck2",
            "providers": [{"url": url}],
        }


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        verify(Path(directory))
