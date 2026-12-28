#!/usr/bin/env python3
"""Exercise all selected edit modes and a trusted stdio LSP override."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

from tui_pty_acceptance import BIN


def tool(root, env, name, args):
    p = subprocess.run([str(BIN), "tool", name, json.dumps(args)], cwd=root, env=env,
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=9)
    assert p.returncode == 0, (p.stdout, p.stderr)
    return json.loads(p.stdout)


def edit_modes(root, env):
    target = root / "example.txt"
    for mode in ("replace", "sloppy", "patch", "hashline", "apply_patch"):
        target.write_text("first\nold\nlast\n")
        mode_env = {**env, "HARNESS_EDIT_MODE": mode}
        if mode == "replace":
            args = {"path": target.name, "old_string": "old", "new_string": "new"}
        elif mode == "sloppy":
            args = {"input": "@@:open example.txt\n@@:find\nold\n@@:rep\nnew"}
        elif mode == "patch":
            args = {"path": target.name, "edits": [{"op": "update", "diff": "@@\n-old\n+new"}]}
        elif mode == "hashline":
            read = tool(root, mode_env, "read", {"path": target.name})
            assert read["ok"], read
            header = next(line for line in read["output"].splitlines() if line.startswith("["))
            args = {"input": f"{header}\nPUT 2-2:\n+new"}
        else:
            args = {"input": "*** Begin Patch\n*** Update File: example.txt\n@@\n-old\n+new\n*** Add File: nested/extra.txt\n+  indent\n*** Delete File: gone.txt\n*** End Patch"}
            (root / "gone.txt").write_text("obsolete\n")
        result = tool(root, mode_env, "edit", args)
        assert result["ok"], (mode, result)
        assert target.read_text() == "first\nnew\nlast\n", mode
        if mode == "apply_patch":
            assert (root / "nested/extra.txt").read_text() == "  indent\n"
            assert not (root / "gone.txt").exists()
            bad = {"input": "*** Begin Patch\n*** Update File: example.txt\n@@\n-new\n+wrong\n*** Update File: missing.txt\n@@\n-missing\n+bad\n*** End Patch"}
            assert not tool(root, mode_env, "edit", bad)["ok"]
            assert target.read_text() == "first\nnew\nlast\n"
        print(f"PASS edit mode {mode}")


def serve(root):
    while True:
        headers = {}
        for raw in sys.stdin.buffer:
            if raw in (b"\r\n", b"\n"):
                break
            key, value = raw.decode().strip().split(":", 1)
            headers[key.lower()] = value.strip()
        if not headers:
            return
        req = json.loads(sys.stdin.buffer.read(int(headers["content-length"])))
        method = req["method"]
        if method == "exit":
            return
        if "id" not in req:
            continue
        result = None
        if method == "initialize":
            assert Path.cwd() == root
            assert req["params"]["rootUri"] == root.as_uri()
            result = {"capabilities": {"documentSymbolProvider": True}}
        elif method == "textDocument/documentSymbol":
            span = {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 4}}
            result = [{"name": "probeCustomSymbol", "kind": 12, "range": span, "selectionRange": span}]
        elif method == "textDocument/references":
            ref_span = {"start": {"line": 0, "character": 0}, "end": {"line": 0, "character": 4}}
            result = [{"uri": req["params"]["textDocument"]["uri"], "range": ref_span}]
        payload = json.dumps({"jsonrpc": "2.0", "id": req["id"], "result": result}).encode()
        sys.stdout.buffer.write(f"Content-Length: {len(payload)}\r\n\r\n".encode() + payload)
        sys.stdout.buffer.flush()


def lsp_override(root, env):
    project = root / "query-root"
    project.mkdir()
    (root / "example.custom").write_text("test\n")
    config = root / ".lsp.json"
    config.write_text(json.dumps({"servers": [{"extensions": [".CUSTOM"], "language": "fixture", "command": sys.executable,
        "args": [str(Path(__file__).resolve()), "serve", str(project)], "root": project.name}]}))
    args = {"action": "document_symbol", "file": "example.custom"}
    env = {**env, "HARNESS_LSP_ENABLED": "1"}
    denied = tool(root, env, "lsp", args)
    assert not denied["ok"] and "no LSP language server" in denied["error"], denied
    env["HARNESS_LSP_CONFIG_PATH"] = str(config)
    accepted = tool(root, env, "lsp", args)
    assert accepted["ok"] and "probeCustomSymbol" in accepted["output"], accepted
    refs = tool(root, env, "lsp", {"action": "references", "file": "example.custom", "symbol": "test"})
    assert refs["ok"] and "example.custom" in refs["output"], refs
    print("PASS trusted LSP override")


if __name__ == "__main__":
    if len(sys.argv) > 1 and sys.argv[1] == "serve":
        serve(Path(sys.argv[2]))
    else:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = {**os.environ, "HOME": tmp, "PWD": tmp, "HARNESS_CONFIG_PATH": str(root / "absent.json")}
            env.pop("HARNESS_LSP_CONFIG_PATH", None)
            edit_modes(root, env)
            lsp_override(root, env)
