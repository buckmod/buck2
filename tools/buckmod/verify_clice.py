"""Exercise Buck2 refresh and save diagnostics through a real clice LSP session."""

import json
import shutil
import signal
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent


def workspace(root, buck):
    shutil.copytree(HERE / "toolchains", root / "tests/toolchains")
    shutil.copyfile(HERE / "buckconfig", root / ".buckconfig")
    (root / "buck2").symlink_to(buck)
    (root / "clice.toml").write_text(
        'poll_seconds = 1\n[[rules]]\nbuck2 = { targets = ["root//:app"] }\n'
    )
    (root / "schema").mkdir()
    (root / "schema/BUCK").write_text(
        'genrule(name="schema", srcs=["api.idl"], out="api.inc", '
        'cmd="cat $SRCS > $OUT", visibility=["PUBLIC"])\n'
    )
    (root / "BUCK").write_text(
        """genrule(name="generated", srcs=["generated.idl"], out="generated.cc",
        cmd="cat $SRCS > $OUT", has_content_based_path=False)
genrule(name="api", srcs=["//schema:schema"], out="api.h",
        cmd="cat $SRCS > $OUT", has_content_based_path=False)
cxx_library(name="lib", exported_headers={"api.h":":api"}, srcs=[":generated"])
cxx_binary(name="app", srcs=["main.cc","other.cc"], headers=["main.h"],
           deps=[":lib"], compiler_flags=["-Wall"])
"""
    )
    (root / "main.h").write_text("#pragma once\n#define MODE 0\n")
    (root / "main.cc").write_text(
        "#include <api.h>\nstatic_assert(API_VERSION == 1);\n"
        '#include "main.h"\nint main(){return 0;}\n'
    )
    (root / "other.cc").write_text(
        """#include "main.h"
int other() {
#if MODE == 1
    int unused;
#elif MODE == 2
    return missing;
#endif
    return 0;
}
"""
    )
    update(root, 1, "api_old")


def update(root, version, symbol):
    (root / "schema/api.idl").write_text(f"#define API_VERSION {version}\n")
    (root / "generated.idl").write_text(f"int {symbol};\n")


def verify(root, proc):
    main = root / "main.cc"
    header = root / "main.h"
    sibling = root / "other.cc"
    publications = []
    sequence = 0

    def send(method, params, request=False):
        nonlocal sequence
        message = {"jsonrpc": "2.0", "method": method, "params": params}
        if request:
            sequence += 1
            message["id"] = sequence
        data = json.dumps(message).encode()
        proc.stdin.write(b"Content-Length: %d\r\n\r\n" % len(data) + data)
        proc.stdin.flush()
        if not request:
            return
        while True:
            headers = {}
            while True:
                line = proc.stdout.readline()
                if not line:
                    raise RuntimeError(f"clice closed stdout during {method}")
                if not line.strip():
                    break
                name, value = line.split(b":", 1)
                headers[name.lower()] = value.strip()
            reply = json.loads(proc.stdout.read(int(headers[b"content-length"])))
            if reply.get("id") == sequence:
                assert "error" not in reply, reply
                return reply["result"]
            if reply.get("method") == "textDocument/publishDiagnostics":
                params = reply["params"]
                if params["uri"] == sibling.as_uri():
                    publications.append(params["diagnostics"])

    def diagnostic(path):
        return send(
            "textDocument/diagnostic", {"textDocument": {"uri": path.as_uri()}}, True
        )

    def open_file(path):
        send(
            "textDocument/didOpen",
            {
                "textDocument": {
                    "uri": path.as_uri(),
                    "version": 1,
                    "languageId": "cpp",
                    "text": path.read_text(),
                }
            },
        )
        diagnostic(path)

    send(
        "initialize",
        {
            "processId": None,
            "rootUri": root.as_uri(),
            "capabilities": {
                "textDocument": {"diagnostic": {"dynamicRegistration": False}}
            },
            "workspaceFolders": [{"uri": root.as_uri(), "name": "consumer"}],
            "initializationOptions": {"cache_dir": ".clice-test"},
        },
        True,
    )
    send("initialized", {})
    open_file(main)

    # Only filesystem edits trigger refresh. Keep the document open and
    # require the old symbol to disappear before switching back.
    for step, (version, expected) in enumerate(
        [(1, "api_old"), (2, "api_new"), (1, "api_old")]
    ):
        if step:
            update(root, version, expected)
        end = time.monotonic() + 40
        while time.monotonic() < end:
            result = diagnostic(main)
            symbols = send("workspace/symbol", {"query": "api_"}, True)
            names = [
                s["name"] for s in symbols or [] if s["name"] in ("api_new", "api_old")
            ]
            items = result.get("items") if result else None
            if names == [expected] and items is not None:
                if version == 1 and not items:
                    break
                if (
                    version == 2
                    and len(items) == 1
                    and "static assertion" in items[0]["message"]
                ):
                    break
            time.sleep(0.25)
        else:
            raise AssertionError((expected, names, result))

    open_file(header)
    # Keep the closed source unchanged. An edit to that file could retract
    # its stale diagnostics before the new check finishes.
    for mode, word in enumerate(("unused", "missing", ""), start=1):
        text = f"#pragma once\n#define MODE {mode}\n"
        send(
            "textDocument/didChange",
            {
                "textDocument": {"uri": header.as_uri(), "version": mode + 1},
                "contentChanges": [{"text": text}],
            },
        )
        header.write_text(text)
        publications.clear()
        send("textDocument/didSave", {"textDocument": {"uri": header.as_uri()}})
        end = time.monotonic() + 40
        while time.monotonic() < end:
            diagnostic(header)
            if publications:
                reports = publications[-1]
                if not word and reports == []:
                    break
                if (
                    word
                    and len(reports) == 1
                    and reports[0]["source"] == "buck2"
                    and word in reports[0]["message"]
                ):
                    break
            time.sleep(0.15)
        else:
            raise AssertionError((sibling, mode, word, publications))

    assert not list(root.rglob("compile_commands.json"))
    send("shutdown", None, True)
    send("exit", None)
    assert proc.wait(timeout=10) == 0


def timeout(*_):
    raise TimeoutError("clice LSP session timed out")


if __name__ == "__main__":
    buck, clice = (Path(arg).resolve(strict=True) for arg in sys.argv[1:])
    signal.signal(signal.SIGALRM, timeout)
    with TemporaryDirectory(prefix="buck-clice-") as tmp:
        root = Path(tmp).resolve()
        workspace(root, buck)
        try:
            with subprocess.Popen(
                [clice, "serve"],
                cwd=root,
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            ) as proc:
                signal.alarm(300)
                try:
                    verify(root, proc)
                finally:
                    signal.alarm(0)
                    if proc.poll() is None:
                        proc.kill()
        finally:
            subprocess.run(
                [buck, "kill"], cwd=root, capture_output=True, timeout=30, check=False
            )
