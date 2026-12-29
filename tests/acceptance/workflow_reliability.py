#!/usr/bin/env python3
"""Exercise real tools, local HTTP, durable journals and the interactive PTY."""
from __future__ import annotations

import http.server
import json
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from tui_pty_acceptance import BIN, StubHandler, StubState, launch, make_config


class WorkflowProvider(StubHandler):
    worker_ready = threading.Event()
    worker_release = threading.Event()

    def respond(self, delta: dict, reason: str) -> None:
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self._sse({"choices": [{"index": 0, "delta": delta}]})
        self._sse({"choices": [{"index": 0, "delta": {}, "finish_reason": reason}]})
        self.wfile.write(b"data: [DONE]\n\n")

    def tools(self, specs: list[tuple[str, str, dict]]) -> None:
        self.respond({"tool_calls": [
            {"index": n, "id": uid, "type": "function", "function": {"name": name, "arguments": json.dumps(args)}}
            for n, (uid, name, args) in enumerate(specs)
        ]}, "tool_calls")

    def do_POST(self) -> None:
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.state.record(request)
        messages = request.get("messages", [])
        prompt = next((m.get("content") for m in reversed(messages) if m.get("role") == "user"), "")
        results = [m.get("tool_call_id") for m in messages if m.get("role") == "tool"]
        summary = any("[compaction summary]" in (m.get("content") or "") for m in messages)
        if messages and "You are the compaction summarizer" in messages[0]["content"]:
            self.respond({"content": "Earlier planning is finished; preserve the current execution results."}, "stop")
        elif prompt == "hold first tool" and "hold" not in results:
            self.tools([("hold", "bash", {"command": "touch tool-started; for i in $(seq 1 80); do if test -f release-tool; then echo settled; exit 0; fi; sleep .05; done; exit 2"})])
        elif prompt == "apply mid-turn change":
            self.respond({"content": "mid-turn reached with settled tool" if "hold" in results else "lost tool result"}, "stop")
        elif prompt == "hold for cancellation":
            self.tools([
                ("cancel-shell", "bash", {"command": "touch cancel-started; sleep 4; touch late-shell-effect"}),
                ("cancel-later", "write", {"path": "late-tool-effect", "content": "must not run"}),
            ])
        elif prompt == "workspace probe" and "workspace" not in results:
            self.tools([
                ("workspace", "bash", {"command": "pwd > actual-workspace; printf '%s' \"$PWD\" > actual-pwd"}),
                ("workspace-write", "write", {"path": "selected-file.txt", "content": "selected filesystem"}),
            ])
        elif prompt == "queued after interrupt":
            self.respond({"content": "queued instruction survived cancellation"}, "stop")
        elif prompt == "start live worker" and "live-task" not in results:
            self.tools([("live-task", "task", {"prompt": "live worker child", "background": True})])
        elif prompt == "live worker child":
            self.worker_ready.set()
            self.worker_release.wait(14)
            self.respond({"content": "isolated worker result"}, "stop")
        elif prompt in ("collect from other session", "collect from original session") and "live-wait" not in results:
            self.tools([("live-wait", "wait", {"timeout_ms": 4000})])
        elif prompt in ("collect from other session", "collect from original session"):
            visible = any("isolated worker result" in (m.get("content") or "") for m in messages if m.get("role") == "tool")
            self.respond({"content": "worker visible" if visible else "no worker in this session"}, "stop")
        elif prompt == "execute overflow workflow" and "write-before" not in results:
            self.tools([
                ("write-before", "write", {"path": "project.txt", "content": "start\n"}),
                ("shell-before", "bash", {"command": "printf 'once\\n' >> project.txt; printf 'shell\\n' >> effects"}),
                ("todo-before", "todo", {"op": "init", "items": ["Confirm side effects"]}),
            ])
        elif prompt == "execute overflow workflow" and "shell-middle" not in results:
            self.tools([("shell-middle", "bash", {"command": "printf 'middle\\n' >> effects"})])
        elif prompt == "execute overflow workflow" and not summary:
            error = b'{"error":{"code":"context_length_exceeded","message":"maximum context length exceeded"}}'
            self.send_response(400)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(error)))
            self.end_headers()
            self.wfile.write(error)
        elif prompt == "execute overflow workflow" and "shell-after" not in results:
            assert results[-4:] == ["write-before", "shell-before", "todo-before", "shell-middle"], results
            self.tools([
                ("shell-after", "bash", {"command": "test \"$(grep -c once project.txt)\" = 1 && printf 'after\\n' >> effects"}),
                ("todo-after", "todo", {"op": "done", "task": "Confirm side effects"}),
            ])
        else:
            self.respond({"content": "workflow finished"}, "stop")


def command(cfg: Path, cwd: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = {**os.environ, "HARNESS_CONFIG_PATH": str(cfg), "PWD": str(cwd), "HOME": str(cwd)}
    return subprocess.run([str(BIN), *args], cwd=cwd, env=env, input="", text=True, capture_output=True, timeout=16)


def submit(s, text: str) -> None:
    s.send_text(text, delay=0.005)
    s.send_raw(b"\r", 0.1)


def wait_file(s, path: Path) -> None:
    end = time.monotonic() + 4
    while not path.exists() and time.monotonic() < end:
        s.pump(0.08)
    assert path.exists(), s.normalized()


def queue_and_interrupt(cfg: Path, cwd: Path, state: StubState) -> None:
    s = launch(cfg, cwd, home=cwd)
    try:
        assert s.wait_for("BLOOD", 5)
        submit(s, "hold first tool")
        wait_file(s, cwd / "tool-started")
        s.raw.clear()
        submit(s, "apply mid-turn change")
        assert s.wait_for_loose("queued: apply mid-turn change", 3), s.normalized()
        assert "processing 1 injected" not in s.normalized()
        (cwd / "release-tool").touch()
        assert s.wait_for_loose("processing 1 injected instruction", 4), s.normalized()
        assert s.wait_for_loose("mid-turn reached with settled tool", 4), s.normalized()
        with state.lock:
            base = state.requests[0]["messages"][0]["content"]
            assert base.startswith("You are Bloodpi's trusted coding assistant."), base
            assert "# Engineering" in base and "# Tool policy" in base, base
            accepted = [r["messages"] for r in state.requests if r.get("messages", [])[-1].get("content") == "apply mid-turn change"]
        assert len(accepted) == 1 and accepted[0][-2]["tool_call_id"] == "hold", accepted
        submit(s, "hold for cancellation")
        wait_file(s, cwd / "cancel-started")
        s.raw.clear()
        submit(s, "queued after interrupt")
        with state.lock:
            assert not any("queued after interrupt" in m.get("content", "") for r in state.requests for m in r.get("messages", []))
        s.send_raw(b"\x1b", 0.15)
        assert s.wait_for_loose("turn cancelled", 4), s.normalized()
        assert s.wait_for_loose("queued instruction survived cancellation", 4), s.normalized()
        s.pump(4.1)
        assert not (cwd / "late-tool-effect").exists()
        assert not (cwd / "late-shell-effect").exists()
    finally:
        s.quit()


def overflow(cfg: Path, cwd: Path, state: StubState) -> None:
    config = json.loads(cfg.read_text())
    config.update(compaction_enabled=True, compaction_output_reserve_tokens=1024, context_window=32768, models=[])
    cfg.write_text(json.dumps(config))
    seed = command(cfg, cwd, "--print", "prior planning " + "old planning context " * 80)
    assert seed.returncode == 0, seed.stderr
    result = command(cfg, cwd, "--print", "--output", "ndjson", "execute overflow workflow")
    assert result.returncode == 0 and "workflow finished" in result.stdout, (result.stdout, result.stderr)
    assert "provider context overflow; compacting before retry" in result.stdout
    assert (cwd / "project.txt").read_text() == "start\nonce\n"
    assert (cwd / "effects").read_text() == "shell\nmiddle\nafter\n"
    history = command(cfg, cwd, "session", "history", config["session_path"])
    assert history.returncode == 0, history.stderr
    assert history.stdout == Path(config["session_path"]).read_text()
    rows = [json.loads(line) for line in history.stdout.splitlines()]
    assert sum(row["type"] == "compaction" for row in rows) == 1
    ids = [row.get("message", {}).get("toolCallId") for row in rows]
    assert [uid for uid in ids if uid] == ["write-before", "shell-before", "todo-before", "shell-middle", "shell-after", "todo-after"], ids
    resumed = command(cfg, cwd, "session", config["session_path"])
    assert resumed.returncode == 0 and "workflow finished" in resumed.stdout, resumed.stderr
    with state.lock:
        rejected_history = [r for r in state.requests if any(m.get("tool_call_id") == "shell-middle" for m in r["messages"])]
    assert len(rejected_history) == 3, rejected_history


def deletion(cfg: Path, cwd: Path) -> None:
    active = Path(json.loads(cfg.read_text())["session_path"])
    created = {}
    for title in ("obsolete fixture", "running fixture"):
        result = command(cfg, cwd, "session", "new", str(active.parent), title)
        assert result.returncode == 0, result.stderr
        created[title] = Path(result.stdout.strip())
        assert created[title].is_file(), result.stdout
    tracker = Path(str(created["running fixture"]) + ".artifacts") / "subagents.json"
    locked = command(cfg, cwd, "session", "new", str(active.parent), "locked fixture")
    assert locked.returncode == 0, locked.stderr
    locked_path = Path(locked.stdout.strip())
    second_cfg = cfg.with_name("second-config.json")
    second_cfg.write_text(json.dumps({**json.loads(cfg.read_text()), "session_path": str(locked_path)}))
    second = launch(second_cfg, cwd, home=cwd)
    tracker.parent.mkdir()
    tracker.write_text(json.dumps([{"id": "fixture", "prompt": "work", "description": "running fixture", "model": "model", "profile": "", "pid": os.getpid(), "output_path": "", "status": "running", "exit_code": -1}]))
    s = launch(cfg, cwd, home=cwd)
    try:
        assert second.wait_for("BLOOD", 5)
        submit(second, "confirm second writer owns its lease")
        assert second.wait_for_loose("workflow finished", 5), second.normalized()
        blocked = command(second_cfg, cwd, "--print", "must not run in locked session")
        assert blocked.returncode == 1 and "already open" in blocked.stderr, blocked.stderr
        locked_delete = command(cfg, cwd, "session", "delete", str(locked_path))
        assert locked_delete.returncode == 1 and "open session" in locked_delete.stderr, locked_delete.stderr
        running_delete = command(cfg, cwd, "session", "delete", str(created["running fixture"]))
        assert running_delete.returncode == 1 and "unsettled background tasks" in running_delete.stderr, running_delete.stderr
        assert s.wait_for("BLOOD", 5)
        submit(s, "initial active fixture")
        assert s.wait_for_loose("workflow finished", 4)
        for title, expected, confirm in (
            ("initial active fixture", "cannot delete the active session", False),
            ("running fixture", "session has unsettled background tasks", True),
            ("locked fixture", "session is open in another process", True),
            ("obsolete fixture", "deletion cancelled", False),
            ("obsolete fixture", "deleted session", True),
        ):
            s.raw.clear()
            submit(s, "/sessions")
            assert s.wait_for("Saved sessions", 4)
            s.send_text(title)
            s.send_raw(b"\x1b[3~", 0.15)
            if title != "initial active fixture":
                assert s.wait_for_loose("y to confirm", 3), s.normalized()
                s.send_raw(b"y" if confirm else b"n", 0.1)
            assert s.wait_for_loose(expected, 3), s.normalized()
            if expected == "deletion cancelled":
                assert created[title].exists()
            s.send_raw(b"\x1b", 0.15)
        assert active.exists() and locked_path.exists() and created["running fixture"].exists() and not created["obsolete fixture"].exists()
        s.raw.clear()
        submit(s, "/sessions")
        assert s.wait_for("Saved sessions", 4)
        s.send_text("locked fixture")
        s.send_raw(b"\r", 0.1)
        assert s.wait_for_loose("session is already open for writing", 4), s.normalized()
        s.raw.clear()
        submit(s, "still in original session")
        assert s.wait_for_loose("workflow finished", 4), s.normalized()
        assert "still in original session" in active.read_text()
        assert "still in original session" not in locked_path.read_text()
    finally:
        s.quit()
        second.quit()


def background_session_switch(cfg: Path, cwd: Path, state: StubState) -> None:
    active = Path(json.loads(cfg.read_text())["session_path"])
    other = command(cfg, cwd, "session", "new", str(active.parent), "Other workspace session")
    assert other.returncode == 0, other.stderr
    other_path = Path(other.stdout.strip())
    s = launch(cfg, cwd, home=cwd)
    try:
        assert s.wait_for("BLOOD", 5)
        submit(s, "start live worker")
        assert WorkflowProvider.worker_ready.wait(8), s.normalized()
        assert s.wait_for_loose("workflow finished", 5), s.normalized()

        def switch(title: str) -> None:
            s.raw.clear()
            submit(s, "/sessions")
            assert s.wait_for("Saved sessions", 4)
            s.send_text(title)
            s.send_raw(b"\r", 0.1)
            assert s.wait_for_loose("session resumed", 4), s.normalized()
        switch("Other workspace session")
        submit(s, "collect from other session")
        assert s.wait_for_loose("no worker in this session", 6), s.normalized()
        switch("start live worker")
        WorkflowProvider.worker_release.set()
        submit(s, "collect from original session")
        assert s.wait_for_loose("worker visible", 6), s.normalized()
        with state.lock:
            settled = [
                r for r in state.requests
                if any(m.get("tool_call_id") == "live-wait" and "isolated worker result" in (m.get("content") or "") for m in r.get("messages", []))
            ]
        assert len(settled) == 1, settled
        assert any(m.get("role") == "user" and m.get("content") == "collect from original session" for m in settled[0]["messages"]), settled
        assert "collect from original session" in active.read_text()
        assert "collect from other session" in other_path.read_text()
        assert "collect from original session" not in other_path.read_text()
    finally:
        WorkflowProvider.worker_release.set()
        s.quit()


def journal_integrity(cfg: Path, cwd: Path, state: StubState) -> None:
    session_path = Path(json.loads(cfg.read_text())["session_path"])
    seed = command(cfg, cwd, "--print", "journal before damage")
    assert seed.returncode == 0, seed.stderr
    intact = session_path.read_bytes()
    with session_path.open("ab") as journal:
        journal.write(b"{torn record\n")
    damaged = session_path.read_bytes()
    assert damaged == intact + b"{torn record\n"
    history = command(cfg, cwd, "session", "history", str(session_path))
    assert history.returncode != 0, history.stdout
    assert "malformed records" in history.stderr, history.stderr
    assert history.stdout == "", history.stdout
    exported = command(cfg, cwd, "session", "export", str(session_path))
    assert exported.returncode != 0, exported.stdout
    assert exported.stdout == "", exported.stdout
    blocked = command(cfg, cwd, "--print", "must not dispatch")
    assert blocked.returncode != 0, blocked.stdout
    with state.lock:
        assert all(m.get("content") != "must not dispatch" for r in state.requests for m in r.get("messages", []))
    assert session_path.read_bytes() == damaged

    session_path.write_bytes(intact)
    with session_path.open("ab") as journal:
        journal.truncate(16 * 1024 * 1024 + 1)
    oversized_history = command(cfg, cwd, "session", "history", str(session_path))
    assert oversized_history.returncode != 0, oversized_history.stdout
    oversized_blocked = command(cfg, cwd, "--print", "must not dispatch")
    assert oversized_blocked.returncode != 0, oversized_blocked.stdout
    assert session_path.stat().st_size == 16 * 1024 * 1024 + 1
    with state.lock:
        assert all(m.get("content") != "must not dispatch" for r in state.requests for m in r.get("messages", []))


def workspace(cfg: Path, cwd: Path, state: StubState) -> None:
    chosen = cwd / "selected"
    chosen.mkdir()
    target = chosen / "relative.json"
    target.write_text(cfg.read_text())
    result = command(cfg, cwd, "--cwd", "selected", "--config", "relative.json", "--print", "workspace probe")
    assert result.returncode == 0 and "workflow finished" in result.stdout, (result.stdout, result.stderr)
    assert (chosen / "actual-workspace").read_text().strip() == str(chosen)
    assert (chosen / "actual-pwd").read_text() == str(chosen)
    assert not (cwd / "actual-workspace").exists()
    assert (chosen / "selected-file.txt").read_text() == "selected filesystem"
    assert not (cwd / "selected-file.txt").exists()
    journal = Path(json.loads(cfg.read_text())["session_path"])
    foreign = command(cfg, cwd, "session", "new", str(journal.parent), "foreign workspace")
    assert foreign.returncode == 0, foreign.stderr
    foreign_path = Path(foreign.stdout.strip())
    continued = command(cfg, cwd, "--cwd=selected", "--config", "relative.json", "--continue", "--print", "continue selected workspace")
    assert continued.returncode == 0 and "workflow finished" in continued.stdout, (continued.stdout, continued.stderr)
    assert "continue selected workspace" in journal.read_text()
    assert "continue selected workspace" not in foreign_path.read_text()
    invalid = command(cfg, cwd, "--cwd", "absent", "--print", "must not dispatch")
    assert invalid.returncode != 0, invalid.stdout
    with state.lock:
        assert all(m.get("content") != "must not dispatch" for r in state.requests for m in r["messages"])
    before = journal.read_bytes()
    s = launch(target, cwd, home=cwd)
    try:
        assert s.wait_for("Type a prompt below", 3), s.normalized()
        submit(s, "local workspace marker")
        assert s.wait_for_loose("workflow finished", 4), s.normalized()
    finally:
        s.quit()
    assert journal.read_bytes() == before
    s = launch(target, cwd, home=cwd)
    try:
        assert s.wait_for_loose("local workspace marker", 3), s.normalized()
        assert "continue selected workspace" not in s.normalized()
    finally:
        s.quit()
    s = launch(target, chosen, home=cwd)
    try:
        assert s.wait_for_loose("continue selected workspace", 3), s.normalized()
        assert "local workspace marker" not in s.normalized()
    finally:
        s.quit()
    mismatch = command(cfg, cwd, "--config", str(target), "--print", "must not dispatch")
    assert mismatch.returncode == 1 and "session belongs to" in mismatch.stderr, mismatch.stderr


def main() -> None:
    state = StubState()
    handler = type("BoundWorkflowProvider", (WorkflowProvider,), {"state": state})
    with http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler) as server, tempfile.TemporaryDirectory() as work:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            scenarios = {check.__name__: check for check in (queue_and_interrupt, overflow, deletion, background_session_switch, journal_integrity, workspace)}
            for name in sys.argv[1:] or scenarios:
                check = scenarios[name]
                with state.lock:
                    state.requests.clear()
                root = Path(work) / check.__name__
                root.mkdir()
                cfg = make_config(root, server.server_port)
                if check == deletion:
                    check(cfg, root)
                else:
                    check(cfg, root, state)
                print(f"PASS {check.__name__}", flush=True)
        finally:
            server.shutdown()
            thread.join()


if __name__ == "__main__":
    main()
