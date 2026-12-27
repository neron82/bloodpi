#!/usr/bin/env python3
"""Real PTY acceptance checks for the Blood harness TUI.

Spawns the built binary in a pseudo-terminal, drives actual keyboard input,
and serves deterministic OpenAI-compatible SSE from an in-process local stub.
No repository files are modified outside a temporary directory.
"""

from __future__ import annotations

import fcntl
import http.server
import json
import os
import pty
import re
import select
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
PKG = ROOT
# Default to the repo binary; BLOODPI_BIN lets a fresh build be tested
# without overwriting the repository artifact.
BIN = Path(os.environ.get("BLOODPI_BIN") or (PKG / "bloodpi"))

ANSI_RE = re.compile(
    r"\x1b\[[0-?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(?:\x07|\x1b\\)|\x1b[()][0-9A-Za-z]|\x1b[=>]"
)


class StubState:
    def __init__(self) -> None:
        self.lock = threading.Lock()
        self.requests: list[dict] = []
        self.slow_cancel_seen = False
        self.search_count = 0

    def record(self, body: dict) -> None:
        with self.lock:
            self.requests.append(body)

    def count(self) -> int:
        with self.lock:
            return len(self.requests)


class StubHandler(http.server.BaseHTTPRequestHandler):
    state: StubState

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        if self.path.endswith("/models"):
            payload = json.dumps(
                {
                    "object": "list",
                    "data": [{"id": "discovered-local-model", "object": "model", "owned_by": "local"}],
                }
            ).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        if self.path.startswith("/search"):
            with self.state.lock:
                self.state.search_count += 1
            body = {
                "results": [
                    {
                        "title": "Blood Harness Search Result",
                        "url": "http://example.test/blood",
                        "content": "A deterministic stub search result about the blood harness.",
                    }
                ],
                "answers": [],
            }
            payload = json.dumps(body).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(404)
        self.end_headers()

    def _sse(self, chunk: dict) -> None:
        self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
        self.wfile.flush()

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}
        self.state.record(body)
        messages = body.get("messages", []) if isinstance(body, dict) else []
        last_user = ""
        for item in messages:
            if isinstance(item, dict) and item.get("role") == "user":
                last_user = str(item.get("content", ""))
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            if "after cap" in last_user:
                for piece in ["after-cap answer"]:
                    self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": piece}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "loop forever" in last_user:
                args = json.dumps({"command": "true"})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_loop_1",
                                            "type": "function",
                                            "function": {"name": "bash", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "slow" in last_user:
                for i in range(120):
                    chunk = {
                        "id": "stub-slow",
                        "choices": [{"index": 0, "delta": {"content": f"partial-{i} "}}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.15)
                return
            last_tool = None
            for item in messages:
                if isinstance(item, dict) and item.get("role") == "tool":
                    last_tool = str(item.get("content", ""))
            if last_tool is not None:
                cleaned = re.sub(r"\s+", " ", last_tool)[:300]
                if "ask me" in last_user:
                    text = "ask complete: " + cleaned
                elif "use approval" in last_user:
                    text = "approval complete: " + cleaned
                elif "start bg" in last_user:
                    text = "bg started: " + cleaned
                else:
                    text = "search complete: " + cleaned
                for piece in [text]:
                    self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": piece}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "ask me" in last_user:
                args = json.dumps({"prompt": "What is your name?"})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_ask_1",
                                            "type": "function",
                                            "function": {"name": "ask", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "start bg" in last_user:
                args = json.dumps({"prompt": "slow child", "description": "pty child", "background": True})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_bg_1",
                                            "type": "function",
                                            "function": {"name": "task", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "plan write" in last_user:
                args = json.dumps({"path": "plan-after-resume.txt", "content": "ok"})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_plan_1",
                                            "type": "function",
                                            "function": {"name": "write", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "use approval" in last_user:
                args = json.dumps({"command": "printf approved"})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_approval_1",
                                            "type": "function",
                                            "function": {"name": "bash", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "use web search" in last_user:
                args = json.dumps({"query": "blood harness", "limit": 3})
                self._sse(
                    {
                        "id": "stub",
                        "choices": [
                            {
                                "index": 0,
                                "delta": {
                                    "tool_calls": [
                                        {
                                            "index": 0,
                                            "id": "call_search_1",
                                            "type": "function",
                                            "function": {"name": "web_search", "arguments": args},
                                        }
                                    ]
                                },
                            }
                        ],
                    }
                )
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            chunks = ["tui ", "answer", " ok"]
            for piece in chunks:
                chunk = {
                    "id": "stub",
                    "choices": [{"index": 0, "delta": {"content": piece}}],
                }
                self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                self.wfile.flush()
                time.sleep(0.02)
            done = {
                "id": "stub",
                "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                "usage": {
                    "prompt_tokens": 32,
                    "completion_tokens": 4,
                    "total_tokens": 36,
                    "prompt_tokens_details": {"cached_tokens": 8},
                },
            }
            self.wfile.write(f"data: {json.dumps(done)}\n\n".encode())
            self.wfile.write(b"data: [DONE]\n\n")
            self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            self.state.slow_cancel_seen = True


class PtySession:
    def __init__(self, argv: list[str], cwd: Path, env: dict[str, str]) -> None:
        self.master, slave = pty.openpty()
        self._set_size(30, 110)
        def attach_ctty() -> None:
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        self.proc = subprocess.Popen(
            argv,
            cwd=str(cwd),
            env=env,
            stdin=slave,
            stdout=slave,
            stderr=slave,
            close_fds=True,
            preexec_fn=attach_ctty,
        )
        os.close(slave)
        flags = fcntl.fcntl(self.master, fcntl.F_GETFL)
        fcntl.fcntl(self.master, fcntl.F_SETFL, flags | os.O_NONBLOCK)
        self.raw = bytearray()

    def _set_size(self, rows: int, cols: int) -> None:
        fcntl.ioctl(self.master, termios.TIOCSWINSZ, struct.pack("HHHH", rows, cols, 0, 0))

    def resize(self, rows: int, cols: int) -> None:
        self._set_size(rows, cols)
        try:
            os.killpg(os.getpgid(self.proc.pid), signal.SIGWINCH)
        except ProcessLookupError:
            pass

    def pump(self, duration: float = 0.25) -> None:
        end = time.time() + duration
        while time.time() < end:
            ready, _, _ = select.select([self.master], [], [], 0.05)
            if not ready:
                continue
            try:
                data = os.read(self.master, 65536)
            except OSError:
                break
            if not data:
                break
            self.raw.extend(data)

    def text(self) -> str:
        decoded = bytes(self.raw).decode("utf-8", "replace")
        clean = ANSI_RE.sub("", decoded)
        clean = clean.replace("\r", "\n")
        return clean

    def normalized(self) -> str:
        return re.sub(r"[ \t]+", " ", self.text())

    def wait_for(self, needle: str, timeout: float = 8.0) -> bool:
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.15)
            if needle in self.normalized():
                return True
            if self.proc.poll() is not None:
                self.pump(0.1)
                return needle in self.normalized()
        return False

    def wait_for_loose(self, needle: str, timeout: float = 8.0) -> bool:
        """Wait for text ignoring whitespace inserted between streamed redraw fragments.

        With the focused hardware cursor, the TUI encoder can update parts of a
        line via cursor-addressed writes; stripping cursor escapes from the raw
        byte stream leaves newlines between fragments that render contiguously
        on the actual terminal screen.
        """
        target = re.sub(r"\s+", "", needle)
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.15)
            if target in re.sub(r"\s+", "", self.normalized()):
                return True
            if self.proc.poll() is not None:
                self.pump(0.1)
                return target in re.sub(r"\s+", "", self.normalized())
        return False

    def send_text(self, text: str, delay: float = 0.025) -> None:
        for ch in text:
            os.write(self.master, ch.encode("utf-8"))
            self.pump(delay)

    def send_raw(self, data: bytes, delay: float = 0.05) -> None:
        os.write(self.master, data)
        self.pump(delay)

    def quit(self) -> None:
        if self.proc.poll() is None:
            try:
                os.write(self.master, b"\x03")
            except OSError:
                pass
            end = time.time() + 2.0
            while time.time() < end and self.proc.poll() is None:
                self.pump(0.1)
            if self.proc.poll() is None:
                self.proc.terminate()
                time.sleep(0.2)
            if self.proc.poll() is None:
                self.proc.kill()
        try:
            os.close(self.master)
        except OSError:
            pass


def scroll_help_until(s: PtySession, needle: str, max_pages: int = 20) -> bool:
    """Scroll the help overlay until ``needle`` renders in the PTY output.

    The help overlay is a scrollable window: lines below the fold only appear
    after PgDn/End scrolling, so a plain wait_for can miss them even though
    the user can reach them by scrolling.
    """
    if s.wait_for(needle, 1.0):
        return True
    for _ in range(max_pages):
        s.send_raw(b"\x1b[6~", 0.12)  # xterm PageDown
        if s.wait_for(needle, 1.0):
            return True
    s.send_raw(b"\x1b[4~", 0.12)  # xterm End: jump to the bottom of the help
    return s.wait_for(needle, 1.5)


def make_config(tmp: Path, port: int) -> Path:
    base: dict = {}
    url = f"http://127.0.0.1:{port}/v1"
    sessions = tmp / "sessions"
    sessions.mkdir(parents=True, exist_ok=True)
    base.update(
        {
            "provider": "openai-compatible",
            "provider_url": url,
            "model": "stub-model",
            "api_key_env": "HARNESS_API_KEY",
            "api_key_file": "",
            "allow_http": True,
            "allow_private_ips": True,
            "max_turns": 5,
            "timeout_ms": 30000,
            "session_path": str(sessions / "current.jsonl"),
            "active_provider": "stub",
            "providers": [
                {
                    "id": "stub",
                    "kind": "vllm",
                    "base_url": url,
                    "api_key_env": "HARNESS_API_KEY",
                }
            ],
            "models": [
                {
                    "id": "stub-model",
                    "context_window": 8192,
                    "max_output_tokens": 1024,
                    "local": True,
                }
            ],
            "context_window": 8192,
            "max_tokens": 1024,
            "compaction_enabled": False,
            "advisor_enabled": False,
        }
    )
    path = tmp / "config.json"
    path.write_text(json.dumps(base, indent=2), encoding="utf-8")
    return path


def start_stub() -> tuple[http.server.ThreadingHTTPServer, StubState, int]:
    state = StubState()
    handler = type("BoundStubHandler", (StubHandler,), {"state": state})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, server.server_address[1]


def launch(config: Path, cwd: Path, extra: list[str] | None = None) -> PtySession:
    argv = [str(BIN)]
    if extra is not None:
        argv.extend(extra)
    else:
        argv.extend(["tui", str(config)])
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    env["HARNESS_CONFIG_PATH"] = str(config)
    env["PWD"] = str(cwd)
    env.setdefault("HARNESS_BIN", str(BIN))
    try:
        provider_url = json.loads(config.read_text(encoding="utf-8")).get("provider_url", "")
    except Exception:
        provider_url = ""
    if provider_url:
        env["LLAMA_CPP_BASE_URL"] = provider_url
    env.pop("NO_COLOR", None)
    return PtySession(argv, cwd, env)


def main() -> int:
    if not BIN.exists():
        print("missing built binary", BIN)
        return 1
    server, state, port = start_stub()
    failures: list[str] = []
    checks: list[tuple[str, bool, str]] = []
    tmp = Path(tempfile.mkdtemp(prefix="blood-pty-accept-"))
    cwd = tmp / "project"
    cwd.mkdir()
    (cwd / "README.md").write_text("pty acceptance fixture\n", encoding="utf-8")
    cmd_dir = cwd / ".blood" / "commands"
    cmd_dir.mkdir(parents=True)
    (cmd_dir / "echoargs.md").write_text(
        "---\nname: echoargs\ndescription: Echo arguments fixture\nargument-hint: <words>\n---\ncustom prompt: $ARGUMENTS\n",
        encoding="utf-8",
    )
    config = make_config(tmp, port)
    try:
        # 1. Launch, command discovery, status, clean exit.
        s = launch(config, cwd)
        ok = s.wait_for("BLOOD", 8.0) and s.wait_for("Type a prompt below", 4.0)
        checks.append(("launch-tui", ok, "header/welcome visible"))
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("model=stub-model", 5.0)
        checks.append(("slash-status", ok, "active model reported"))
        s.send_text("/help")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("Slash commands", 5.0) and s.wait_for("/provider", 2.0)
        # The help overlay is scrollable and /tasks sits below the fold at 30
        # rows, so scroll until it renders instead of expecting it on screen.
        ok = ok and scroll_help_until(s, "/tasks")
        checks.append(("slash-help", ok, "help overlay lists command families (scrolls to /tasks)"))
        s.send_raw(b"\x1b", 0.15)
        s.quit()
        ok = s.proc.poll() is not None
        checks.append(("clean-quit", ok, "Ctrl-C exits"))

        # 2. Model picker open/close and resize.
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/model")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("Select model", 5.0) and s.wait_for("stub-model", 2.0)
        checks.append(("model-picker", ok, "picker shows configured model"))
        s.resize(36, 130)
        s.pump(0.4)
        s.send_raw(b"\x1b", 0.15)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("model=stub-model", 5.0)
        checks.append(("resize-reflow", ok, "TUI keeps accepting commands after resize"))
        s.quit()

        # 3. Multiline prompt + real SSE response + journal + reload.
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)
        before = state.count()
        s.send_text("first line")
        s.send_raw(b"\x1b[13;2u", 0.15)
        s.send_text("second line")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("tui answer ok", 10.0)
        checks.append(("multiline-prompt", ok, "Ctrl+J newline submits multiline prompt"))
        checks.append(("provider-sse", state.count() > before, "stub provider received request"))
        with state.lock:
            multiline_seen = any("first line" in str(m.get("content", "")) and "second line" in str(m.get("content", "")) for req in state.requests for m in req.get("messages", []) if isinstance(m, dict) and m.get("role") == "user")
        checks.append(("multiline-content", multiline_seen, "provider saw both lines in one user message"))
        s.send_text("/usage")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("total: 1 calls", 5.0)
        checks.append(("usage-command", ok, "/usage reports in-session token usage and cost line"))
        s.send_text("/plan")
        s.send_raw(b"\r", 0.1)
        ok_plan = s.wait_for("Plan mode: on", 5.0)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_status = s.wait_for("mode=plan (read-only)", 5.0)
        s.send_text("/sessions")
        s.send_raw(b"\r", 0.1)
        ok_picker = s.wait_for("Saved sessions", 5.0)
        s.send_raw(b"\r", 0.1)
        ok_resumed = s.wait_for("session resumed", 5.0)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_reset = s.wait_for("mode=act", 5.0)
        s.send_text("plan write")
        s.send_raw(b"\r", 0.1)
        ok_write = s.wait_for("wrote 2 bytes", 8.0) and (cwd / "plan-after-resume.txt").exists()
        ok_flow_box = s.wait_for("Write plan-after-resume.txt", 1.0) and "╔" in s.text() and "Output" in s.normalized()
        checks.append(("flow-box-edit", ok_flow_box, "write/edit tool renders as a separated double-line box with Output section"))
        s.send_text("/mode act")
        s.send_raw(b"\r", 0.1)
        ok_act = s.wait_for("mode: act", 5.0)
        checks.append(("plan-mode-toggle", ok_plan and ok_status and ok_act, "/plan toggles read-only mode, /status shows it, /mode act restores act"))
        checks.append(("plan-resume-reset", ok_picker and ok_resumed and ok_reset and ok_write, "resuming a session resets producer plan mode to act (write tool runs again)"))
        export_path = tmp / "exported-session.md"
        s.send_text(f"/export {export_path}")
        s.send_raw(b"\r", 0.1)
        ok_export = s.wait_for("exported Markdown", 5.0) and export_path.exists() and export_path.read_text(encoding="utf-8").startswith("# ")
        checks.append(("export-command", ok_export, "/export writes Markdown for the current session"))
        s.send_text("/mcp")
        s.send_raw(b"\r", 0.1)
        ok_mcp = s.wait_for("MCP: no config at", 5.0)
        checks.append(("mcp-command", ok_mcp, "/mcp reports missing MCP config honestly"))
        session_file = tmp / "sessions" / "current.jsonl"
        ok = session_file.exists() and session_file.stat().st_size > 0
        checks.append(("journal-written", ok, "session JSONL created"))
        s.quit()

        s = launch(config, cwd)
        ok = s.wait_for("tui answer ok", 8.0)
        checks.append(("resume-transcript", ok, "reloaded session renders prior answer"))
        s.quit()

        # 3b. Explicit --resume PATH flag reloads the journal.
        s = launch(config, cwd, ["--resume", str(session_file)])
        ok = s.wait_for("tui answer ok", 8.0)
        checks.append(("resume-flag", ok, "--resume path loads the saved transcript"))
        s.quit()

        # 3c. --continue resolves the newest saved session for the config directory.
        s = launch(config, cwd, ["--continue"])
        ok = s.wait_for("tui answer ok", 8.0)
        checks.append(("continue-flag", ok, "--continue loads newest saved transcript"))
        s.quit()

        # 4. Settings menu (OMP prefs style) + search + choice editors + persistence.
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)

        def wait_config(pred, timeout: float = 6.0) -> bool:
            end = time.time() + timeout
            while time.time() < end:
                s.pump(0.15)
                try:
                    if pred(json.loads(config.read_text(encoding="utf-8"))):
                        return True
                except Exception:
                    pass
            return False

        s.send_text("/settings")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("bloodpi settings", 5.0) and s.wait_for("Search settings", 5.0)
        checks.append(("settings-overlay", ok, "settings menu opens with rounded frame and search bar"))

        # Right arrow switches from Models page to Agents page (menu rows of Agents tab appear).
        s.send_raw(b"\x1b[C", 0.1)
        ok_tabs = s.wait_for("Default task profile", 5.0)
        checks.append(("settings-menu-tabs", ok_tabs, "Left/Right arrow switches settings page tabs"))

        # / + typing searches across all pages; Enter on bool toggles and persists immediately.
        s.send_raw(b"/", 0.1)
        s.send_text("web_search_enabled")
        ok_found = s.wait_for("Web search enabled", 5.0)
        s.send_raw(b"\r", 0.1)
        ok_bool = ok_found and wait_config(lambda c: c.get("web_search_enabled") is True)
        checks.append(("settings-search-bool-persist", ok_bool, "search finds setting and Enter toggles bool persisted to config"))

        # Esc exits search to the result's page; new search opens edit_mode choice submenu.
        s.send_raw(b"\x1b", 0.15)
        s.send_raw(b"/", 0.1)
        s.send_text("edit_mode")
        s.send_raw(b"\r", 0.1)
        ok_menu = s.wait_for("current value", 5.0)
        s.send_raw(b"\x1b[B", 0.1)
        s.send_raw(b"\r", 0.1)
        ok_choice = ok_menu and wait_config(lambda c: c.get("edit_mode") == "hashline") and s.wait_for_loose("saved edit_mode = hashline", 5.0)
        checks.append(("settings-choice-submenu-persist", ok_choice, "choice submenu Down+Enter selects hashline and persists"))

        # Exit search and close settings menu cleanly.
        s.send_raw(b"\x1b", 0.15)
        s.send_raw(b"\x1b", 0.15)
        s.pump(0.2)
        s.send_text("/provider discover")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("provider discovery finished", 8.0) and s.wait_for("1 new local model", 2.0)
        saved_cfg = json.loads(config.read_text(encoding="utf-8"))
        has_model = any(m.get("id") == "discovered-local-model" for m in saved_cfg.get("models", []))
        checks.append(
            (
                "provider-discover",
                ok and has_model,
                "provider discover probes /v1/models, reports merge, and persists discovered model",
            )
        )
        s.quit()

        # 4b. Custom Markdown slash command fixture and session picker.
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/help")
        s.send_raw(b"\r", 0.1)
        s.wait_for("Slash commands", 4.0)
        ok = scroll_help_until(s, "Custom commands") and s.wait_for("echoargs", 2.0)
        checks.append(("custom-command-help", ok, "project custom command listed in scrollable help"))
        s.send_raw(b"\x1b", 0.15)
        s.send_text("/echoargs alpha beta")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("tui answer ok", 8.0)
        with state.lock:
            custom_seen = any(
                isinstance(m, dict)
                and m.get("role") == "user"
                and "custom prompt: alpha beta" in str(m.get("content", ""))
                for req in state.requests
                for m in req.get("messages", [])
            )
        checks.append(("custom-command-dispatch", ok and custom_seen, "custom command expands and submits"))
        s.send_text("/sessions")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("Saved sessions", 5.0)
        checks.append(("session-picker", ok, "session picker overlay opens"))
        s.send_raw(b"\x1b", 0.15)
        s.quit()

        # 4c. Interactive ask tool: question display, composer answer, tool result.
        ask_cfg = json.loads(config.read_text(encoding="utf-8"))
        ask_cfg["session_path"] = str(tmp / "sessions" / "ask-session.jsonl")
        ask_path = tmp / "ask-config.json"
        ask_path.write_text(json.dumps(ask_cfg, indent=2), encoding="utf-8")
        s = launch(ask_path, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("ask me")
        s.send_raw(b"\r", 0.1)
        ok_prompt = s.wait_for("What is your name?", 8.0)
        s.send_text("Alice")
        s.send_raw(b"\r", 0.1)
        ok_answer = s.wait_for("ask complete: Alice", 8.0)
        with state.lock:
            ask_tool_seen = any(
                isinstance(m, dict)
                and m.get("role") == "tool"
                and "Alice" in str(m.get("content", ""))
                for req in state.requests[-2:]
                for m in req.get("messages", [])
            )
        checks.append(("ask-tool-interactive", ok_prompt and ok_answer and ask_tool_seen, "ask prompt answered through composer without new turn"))
        s.quit()

        # 4d. Interactive approval prompt: allow typed answer executes tool.
        approval_cfg = json.loads(config.read_text(encoding="utf-8"))
        approval_cfg["tool_approval"] = '{"mode":"yolo","approval":{"bash":"prompt"}}'
        approval_cfg["session_path"] = str(tmp / "sessions" / "approval-session.jsonl")
        approval_path = tmp / "approval-config.json"
        approval_path.write_text(json.dumps(approval_cfg, indent=2), encoding="utf-8")
        s = launch(approval_path, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("use approval")
        s.send_raw(b"\r", 0.1)
        ok_prompt = s.wait_for("Approve tool call?", 8.0)
        s.send_text("y")
        s.send_raw(b"\r", 0.1)
        ok_answer = s.wait_for("approval complete: approved", 8.0)
        checks.append(("approval-prompt-interactive", ok_prompt and ok_answer, "approval prompt allows bash via composer"))
        s.quit()

        # 4e. Live background subagent: task spawns real child harness, /tasks lists it,
        # and /tasks cancel kills it and removes the tracker record.
        bg_cfg = json.loads(config.read_text(encoding="utf-8"))
        bg_cfg["session_path"] = str(tmp / "sessions" / "bg-session.jsonl")
        bg_cfg["max_turns"] = 2
        bg_path = tmp / "bg-config.json"
        bg_path.write_text(json.dumps(bg_cfg, indent=2), encoding="utf-8")
        s = launch(bg_path, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("start bg")
        s.send_raw(b"\r", 0.1)
        ok_started = s.wait_for("bg started:", 10.0)
        tracker = tmp / "sessions" / "bg-session.jsonl.artifacts" / "subagents.json"
        records: list[dict] = []
        deadline = time.time() + 4.0
        while time.time() < deadline:
            try:
                loaded = json.loads(tracker.read_text(encoding="utf-8"))
                if loaded:
                    records = loaded
                    break
            except Exception:
                pass
            s.pump(0.1)
        bg_pid = int(records[0].get("pid", 0)) if records else 0
        s.send_text("/tasks")
        s.send_raw(b"\r", 0.1)
        ok_overlay = s.wait_for("Background subagents", 5.0) and s.wait_for("slow child", 2.0)
        s.send_raw(b"\x1b", 0.15)
        s.send_text("/tasks cancel call_bg_1")
        s.send_raw(b"\r", 0.1)
        ok_cancelled = s.wait_for("cancelled subagent call_bg_1", 8.0)
        time.sleep(0.3)
        child_gone = True
        if bg_pid > 0:
            try:
                state_text = subprocess.check_output(["ps", "-p", str(bg_pid), "-o", "stat="], text=True).strip()
                child_gone = state_text == "" or state_text.startswith("Z")
            except Exception:
                child_gone = True
        try:
            remaining = json.loads(tracker.read_text(encoding="utf-8")) if tracker.exists() else []
        except Exception:
            remaining = []
        tool_debug = ""
        with state.lock:
            child_slow_seen = any(
                isinstance(m, dict) and m.get("role") == "user" and "slow child" in str(m.get("content", ""))
                for req in state.requests
                for m in req.get("messages", [])
            )
            for req in reversed(state.requests):
                for m in req.get("messages", []):
                    if isinstance(m, dict) and m.get("role") == "tool":
                        tool_debug = str(m.get("content", ""))[:220]
                        break
                if tool_debug:
                    break
        checks.append(
            (
                "task-bg-pty-cancel",
                bool(ok_started and records and ok_overlay and ok_cancelled and child_gone and not remaining and child_slow_seen),
                f"real background child listed in /tasks, cancelled and killed, tracker cleared (started={ok_started} records={len(records)} overlay={ok_overlay} cancelled={ok_cancelled} gone={child_gone} remaining={len(remaining)} child_seen={child_slow_seen} pid={bg_pid} tool={tool_debug!r})",
            )
        )
        s.quit()

        # 4f. Manual /compact through the TUI: seed a real journal turn, append a
        # large message pair, reload, then compact and verify status + compaction entry.
        compact_cfg = json.loads(config.read_text(encoding="utf-8"))
        compact_cfg["session_path"] = str(tmp / "sessions" / "compact-session.jsonl")
        compact_cfg["compaction_enabled"] = True
        compact_cfg["compaction_threshold_percent"] = 10
        compact_cfg["max_turns"] = 2
        compact_cfg["context_window"] = 32768
        compact_cfg["max_tokens"] = 256
        compact_cfg["compaction_output_reserve_tokens"] = 256
        compact_cfg["models"][0]["context_window"] = 32768
        compact_cfg["models"][0]["max_output_tokens"] = 256
        compact_path = tmp / "compact-config.json"
        compact_path.write_text(json.dumps(compact_cfg, indent=2), encoding="utf-8")
        compact_journal = tmp / "sessions" / "compact-session.jsonl"
        s = launch(compact_path, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("hello")
        s.send_raw(b"\r", 0.1)
        ok_seed = s.wait_for("tui answer ok", 8.0)
        s.quit()
        seed_ok = False
        if compact_journal.exists():
            lines = [json.loads(line) for line in compact_journal.read_text(encoding="utf-8").splitlines() if line.strip()]
            parent = str(lines[-1].get("id", "")) if lines else ""
            if parent:
                ts = "2026-12-26T08:00:00.000000Z"
                big = "segment " * 800
                lines.append(
                    {
                        "type": "message",
                        "id": "msg-2",
                        "parentId": parent,
                        "timestamp": ts,
                        "message": {"role": "user", "content": big},
                    }
                )
                lines.append(
                    {
                        "type": "message",
                        "id": "msg-3",
                        "parentId": "msg-2",
                        "timestamp": ts,
                        "message": {"role": "assistant", "content": "ok", "stopReason": "stop"},
                    }
                )
                seeded_text = "\n".join(json.dumps(x, separators=(",", ":")) for x in lines) + "\n"
                compact_journal.write_text(seeded_text, encoding="utf-8")
                seed_ok = True
        s = launch(compact_path, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/compact focus")
        s.send_raw(b"\r", 0.1)
        ok_compacted = s.wait_for("compacted:", 10.0)
        journal_text = compact_journal.read_text(encoding="utf-8") if compact_journal.exists() else ""
        tail = re.sub(r"\s+", " ", s.text())[-350:]
        checks.append(
            (
                "compact-manual-pty",
                bool(ok_seed and seed_ok and ok_compacted and "compaction" in journal_text),
                f"TUI /compact runs summary request, publishes compacted status, journals compaction entry (seed={ok_seed} seeded={seed_ok} compacted={ok_compacted} screen={tail!r})",
            )
        )
        s.quit()

        # 4g. Live pre-turn compaction callback: reload the seeded oversized
        # conversation under a low threshold, submit a prompt, and verify the
        # loop compacts before answering and publishes the status.
        if seed_ok:
            compact_journal.write_text(seeded_text, encoding="utf-8")
            auto_cfg = json.loads(compact_path.read_text(encoding="utf-8"))
            auto_cfg["compaction_threshold_percent"] = 1
            auto_path = tmp / "auto-compact-config.json"
            auto_path.write_text(json.dumps(auto_cfg, indent=2), encoding="utf-8")
            s = launch(auto_path, cwd)
            s.wait_for("BLOOD", 8.0)
            s.send_text("next")
            s.send_raw(b"\r", 0.1)
            ok_status = s.wait_for("compacted:", 10.0)
            ok_reply = s.wait_for_loose("tui answer ok", 10.0)
            auto_text = compact_journal.read_text(encoding="utf-8") if compact_journal.exists() else ""
            auto_tail = re.sub(r"\s+", " ", s.text())[-900:]
            checks.append(
                (
                    "compact-preturn-pty",
                    bool(ok_status and ok_reply and "compaction" in auto_text),
                    f"live pre-turn compaction publishes callback status, journals entry, and continues the turn (status={ok_status} reply={ok_reply} journal={'compaction' in auto_text} screen={auto_tail!r})",
                )
            )
            s.quit()
        else:
            checks.append(("compact-preturn-pty", False, "seeded compaction journal was not written"))

        # 4h. UserPromptSubmit hook deny in a project with .blood/hooks.json:
        # the prompt is rejected with no provider request.
        hook_cwd = tmp / "hook-project"
        (hook_cwd / ".blood").mkdir(parents=True, exist_ok=True)
        (hook_cwd / ".blood" / "hooks.json").write_text(
            json.dumps(
                {
                    "hooks": {
                        "UserPromptSubmit": [
                            {
                                "hooks": [
                                    {
                                        "command": "printf '{\"decision\":\"block\",\"reason\":\"blocked by pty hook\"}'",
                                        "timeout": 5,
                                    }
                                ]
                            }
                        ]
                    }
                }
            ),
            encoding="utf-8",
        )
        hook_cfg = json.loads(config.read_text(encoding="utf-8"))
        hook_cfg["session_path"] = str(tmp / "sessions" / "hook-session.jsonl")
        hook_path = tmp / "hook-prompt-config.json"
        hook_path.write_text(json.dumps(hook_cfg, indent=2), encoding="utf-8")
        s = launch(hook_path, hook_cwd)
        s.wait_for("BLOOD", 8.0)
        before_hook = state.count()
        s.send_text("hello hooked")
        s.send_raw(b"\r", 0.1)
        ok_deny = s.wait_for("blocked by pty hook", 8.0)
        checks.append(("prompt-hook-deny", ok_deny and state.count() == before_hook, "UserPromptSubmit hook denial blocks prompt with zero provider requests"))
        s.quit()

        # 4i. Launch overrides survive TUI config reloads across prompts.
        override_cfg = json.loads(config.read_text(encoding="utf-8"))
        override_cfg["session_path"] = str(tmp / "sessions" / "override-session.jsonl")
        override_path = tmp / "override-config.json"
        override_path.write_text(json.dumps(override_cfg, indent=2), encoding="utf-8")
        s = launch(override_path, cwd, ["--system-prompt", "CUSTOM_PTY_SYS", "--max-turns", "4"])
        s.wait_for("BLOOD", 8.0)
        s.send_text("override one")
        s.send_raw(b"\r", 0.1)
        ok_first = s.wait_for("tui answer ok", 8.0)
        before_override = state.count()
        s.send_text("override two")
        s.send_raw(b"\r", 0.1)
        deadline = time.time() + 6.0
        while time.time() < deadline and state.count() <= before_override:
            s.pump(0.1)
        with state.lock:
            last_req = state.requests[-1] if state.requests else {}
        system_seen = any(
            isinstance(m, dict) and m.get("role") == "system" and "CUSTOM_PTY_SYS" in str(m.get("content", ""))
            for m in last_req.get("messages", [])
        )
        checks.append(
            (
                "tui-launch-overrides",
                bool(ok_first and state.count() > before_override and system_seen),
                "CLI launch overrides persist across TUI prompt config reloads",
            )
        )
        s.quit()

        # 4b. Turn limit is per prompt, visible in the UI, and does not kill the session.
        loop_data = json.loads(config.read_text(encoding="utf-8"))
        loop_data["max_turns"] = 1
        loop_data["session_path"] = str(tmp / "sessions" / "turn-limit-session.jsonl")
        loop_cfg = tmp / "turn-limit-config.json"
        loop_cfg.write_text(json.dumps(loop_data, indent=2), encoding="utf-8")
        s = launch(loop_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("loop forever")
        s.send_raw(b"\r", 0.1)
        ok_limit = s.wait_for("turn limit reached (1 turn this prompt)", 10.0)
        checks.append(("turn-limit-visible", ok_limit, "turn-cap stop surfaces an explicit TUI error"))
        s.send_text("after cap")
        s.send_raw(b"\r", 0.1)
        ok_fresh = s.wait_for("after-cap answer", 10.0)
        checks.append(("turn-limit-per-prompt", ok_fresh, "next prompt gets a fresh per-prompt turn budget"))
        s.quit()

        # 5. Busy Esc cancellation and recovery after the stream settles.
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("slow")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("partial-", 8.0)
        checks.append(("slow-stream-start", ok, "slow stream began"))
        s.send_raw(b"\x1b", 0.2)
        s.pump(1.0)
        s.send_text("hello")
        s.send_raw(b"\r", 0.1)
        ok = s.wait_for("tui answer ok", 8.0)
        checks.append(("cancel-recover", ok, "after Esc + settle a new turn completes"))
        s.quit()

        # 6. Feature pass: /effort switch, session sidebar, path Tab completion,
        # OMP-style output colors.
        feat_cwd = tmp / "features"
        feat_cwd.mkdir()
        (feat_cwd / "README.md").write_text("feature fixture\n", encoding="utf-8")
        feat_cfg = json.loads(config.read_text(encoding="utf-8"))
        feat_cfg["session_path"] = str(tmp / "sessions" / "features-session.jsonl")
        feat_cfg["reasoning_effort"] = ""
        feat_path = tmp / "features-config.json"
        feat_path.write_text(json.dumps(feat_cfg, indent=2), encoding="utf-8")
        s = launch(feat_path, feat_cwd)
        s.wait_for("BLOOD", 8.0)
        # 6a. /effort picker + direct set + header/status + wire value.
        s.send_text("/effort")
        s.send_raw(b"\r", 0.1)
        ok_effort_picker = s.wait_for("Reasoning effort", 4.0) and s.wait_for("xhigh", 2.0)
        s.send_raw(b"\x1b", 0.2)
        s.send_text("/effort high")
        s.send_raw(b"\r", 0.2)
        ok_effort_note = s.wait_for("effort: high", 4.0)
        ok_effort_header = s.wait_for("effort high", 2.0)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_effort_status = s.wait_for("effort=high", 4.0)
        before_effort = state.count()
        s.send_text("effort probe")
        s.send_raw(b"\r", 0.1)
        deadline = time.time() + 6.0
        while time.time() < deadline and state.count() <= before_effort:
            s.pump(0.1)
        with state.lock:
            effort_req = state.requests[-1] if state.requests else {}
        wire_effort = effort_req.get("reasoning_effort")
        persisted = json.loads(feat_path.read_text(encoding="utf-8")).get("reasoning_effort")
        checks.append(
            (
                "effort-pty",
                bool(ok_effort_picker and ok_effort_note and ok_effort_header and ok_effort_status and wire_effort == "high" and persisted == "high"),
                f"/effort picker/status/header wire and persistence (picker={ok_effort_picker} note={ok_effort_note} header={ok_effort_header} status={ok_effort_status} wire={wire_effort!r} config={persisted!r})",
            )
        )
        ok_answer = s.wait_for("tui answer ok", 8.0)
        # 6b. Session sidebar toggles with Ctrl+B and marks the current session.
        s.send_raw(b"\x02", 0.3)
        ok_sidebar_open = s.wait_for("SESSIONS", 4.0)
        ok_sidebar_current = "●" in s.normalized()
        s.raw.clear()
        s.send_raw(b"\x02", 0.3)
        s.pump(0.5)
        ok_sidebar_closed = "SESSIONS" not in s.normalized() and s.wait_for("session list off", 2.0)
        checks.append(
            (
                "session-sidebar-pty",
                bool(ok_answer and ok_sidebar_open and ok_sidebar_current and ok_sidebar_closed),
                f"Ctrl+B toggles the session sidebar and marks the current session (open={ok_sidebar_open} current={ok_sidebar_current} closed={ok_sidebar_closed})",
            )
        )
        # 6c. UNIX-style path Tab completion in the composer.
        s.send_text("RE")
        s.send_raw(b"\t", 0.4)
        ok_tab = s.wait_for("completed README.md", 4.0)
        checks.append(("path-tab-completion-pty", ok_tab, "Tab completes a file path token in the composer"))
        # 6c2. Caret follows Home/End immediately (real keystrokes, no extra key):
        # Home repaints and the next char lands at the line start; End repaints
        # and the next char appends, proven by what the provider receives.
        s.send_raw(b"\x15", 0.2)  # Ctrl+U clears the composer
        s.send_text("abc")
        s.pump(0.3)
        s.raw.clear()
        s.send_raw(b"\x1b[H", 0.4)  # Home
        home_chunk = bytes(s.raw).decode("utf-8", "ignore")
        s.raw.clear()
        s.send_text("X")
        s.pump(0.4)
        insert_chunk = bytes(s.raw).decode("utf-8", "ignore")
        s.raw.clear()
        s.send_raw(b"\x1b[F", 0.4)  # End
        end_chunk = bytes(s.raw).decode("utf-8", "ignore")
        s.send_text("Y")
        s.pump(0.3)
        before_caret = state.count()
        s.send_raw(b"\r", 0.1)
        deadline = time.time() + 6.0
        while time.time() < deadline and state.count() <= before_caret:
            s.pump(0.1)
        with state.lock:
            caret_req = state.requests[-1] if state.requests else {}
        caret_user = ""
        for item in caret_req.get("messages", []):
            if isinstance(item, dict) and item.get("role") == "user":
                caret_user = str(item.get("content", ""))
        ok_caret = bool(home_chunk and end_chunk and "Xabc" in insert_chunk and caret_user == "XabcY")
        checks.append(
            (
                "caret-follows-keys-pty",
                ok_caret,
                f"Home/End repaint and move the composer caret with no extra key (home_chunk={home_chunk!r} end_chunk={end_chunk!r} sent={caret_user!r})",
            )
        )
        s.wait_for("tui answer ok", 8.0)
        # 6d. Output coloring: multiple SGR styles incl. the crimson accent hue.
        s.raw.clear()
        s.send_text("colors please")
        s.send_raw(b"\r", 0.1)
        ok_colors_answer = s.wait_for("tui answer ok", 8.0)
        raw_text = bytes(s.raw).decode("utf-8", "ignore")
        sgr = re.findall(r"\x1b\[([0-9;]*)m", raw_text)
        distinct = {code for code in sgr if code}
        ok_colors = ok_colors_answer and len(distinct) >= 4 and any("38;5;167" in code for code in distinct)
        checks.append(
            (
                "output-colors-pty",
                bool(ok_colors),
                f"rendered output carries distinct SGR roles including the crimson accent (answer={ok_colors_answer} styles={len(distinct)})",
            )
        )
        s.quit()
    finally:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            failures.append(name)
    print(f"summary: {len(checks) - len(failures)}/{len(checks)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
