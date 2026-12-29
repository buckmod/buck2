"""Build the project launcher from the three verified release archives."""

import hashlib
import json
import sys
from pathlib import Path

TARGETS = {
    "linux-aarch64": "aarch64-unknown-linux-gnu",
    "linux-x86_64": "x86_64-unknown-linux-gnu",
    "macos-aarch64": "aarch64-apple-darwin",
}


def launcher(directory: Path, repository: str, tag: str) -> str:
    base = f"https://github.com/{repository}/releases/download/{tag}"
    platforms = {}
    for platform, triple in TARGETS.items():
        archive = directory / f"buck2-{triple}.tar.zst"
        content = archive.read_bytes()
        if not content:
            raise ValueError(f"Empty archive: {archive}")
        platforms[platform] = {
            "size": len(content),
            "hash": "sha256",
            "digest": hashlib.sha256(content).hexdigest(),
            "format": "tar.zst",
            "path": "bin/buck2",
            "providers": [{"url": f"{base}/{archive.name}"}],
        }
    data = {"name": "buck2", "platforms": platforms}
    return "#!/usr/bin/env dotslash\n\n" + json.dumps(data, indent=2) + "\n"


if __name__ == "__main__":
    directory = Path(sys.argv[1])
    output = directory / "buck2"
    output.write_text(launcher(directory, sys.argv[2], sys.argv[3]))
    output.chmod(0o755)
