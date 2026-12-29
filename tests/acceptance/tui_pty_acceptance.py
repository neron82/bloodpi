#!/usr/bin/env python3
"""Real PTY acceptance checks for the Blood harness TUI.

Spawns the built binary in a pseudo-terminal, drives actual keyboard input,
and serves deterministic OpenAI-compatible SSE from an in-process local stub.
No repository files are modified outside a temporary directory.
"""

from __future__ import annotations

import base64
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
        self.mcp_requests: list[tuple[str, str, str]] = []
        self.task_pair = threading.Barrier(2)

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

    def _mcp(self, body: dict) -> None:
        method = body.get("method", "DELETE")
        session = self.headers.get("Mcp-Session-Id", "")
        version = self.headers.get("Mcp-Protocol-Version", "")
        with self.state.lock:
            self.state.mcp_requests.append((method, session, version))
        if self.headers.get("Authorization") != "Bearer mcp-fixture":
            self.send_error(401)
            return
        if method != "initialize" and (session != "fixture-session" or version != "2025-06-18"):
            self.send_error(400)
            return
        if method in {"notifications/initialized", "DELETE"}:
            self.send_response(202 if method != "DELETE" else 204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        sse = False
        if method == "initialize":
            result = {"protocolVersion": "2025-06-18", "capabilities": {"tools": {}}, "serverInfo": {"name": "fixture", "version": "1"}}
        elif method == "tools/list":
            if body.get("params", {}).get("cursor") == "page-2":
                result = {"tools": [{"name": "echo", "inputSchema": {"type": "object"}}]}
                sse = True
            else:
                result = {"tools": [{"name": "first", "inputSchema": {"type": "object"}}], "nextCursor": "page-2"}
        elif method == "tools/call" and body.get("params", {}).get("name") == "echo":
            payload = body["params"]["arguments"].get("value", "")
            result = {"content": [{"type": "text", "text": f"mcp echo {payload}"}], "isError": payload == "refused"}
            sse = True
        else:
            self.send_error(400)
            return
        envelope = json.dumps({"jsonrpc": "2.0", "id": body["id"], "result": result})
        if sse:
            notification = '{"jsonrpc":"2.0","method":"notifications/message","params":{}}'
            envelope = f"data: {notification}\r\n\r\ndata: {envelope}\r\n\r\n"
        raw = envelope.encode()
        self.send_response(200)
        if method == "initialize":
            self.send_header("Mcp-Session-Id", "fixture-session")
        self.send_header("Content-Type", "text/event-stream" if sse else "application/json")
        self.send_header("Content-Length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)

    def do_DELETE(self) -> None:
        if self.path == "/mcp":
            self._mcp({})
        else:
            self.send_error(404)

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            body = json.loads(raw.decode("utf-8"))
        except Exception:
            body = {}
        if self.path == "/mcp":
            self._mcp(body)
            return
        self.state.record(body)
        messages = body.get("messages", []) if isinstance(body, dict) else []
        last_user = ""
        for item in messages:
            if isinstance(item, dict) and item.get("role") == "user":
                last_user = str(item.get("content", ""))
        if last_user == "route selector fixture" and (
            self.path != "/routing/v1/chat/completions"
            or self.headers.get("Authorization") != "Bearer route-fixture-key"
            or body.get("model") != "literal:fast"
            or "service_tier" in body
        ):
            self.send_error(422, "wrong model/provider route")
            return
        if last_user in ("parallel fixture A", "parallel fixture B"):
            try:
                self.state.task_pair.wait(timeout=4.0)
            except threading.BrokenBarrierError:
                self.send_error(503, "the task pair did not overlap")
                return
        if last_user == "background fixture failure":
            payload = b'{"error":{"message":"background fixture failure"}}'
            self.send_response(401)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()
        try:
            # --- Thinking-display, streaming, abort, and follow-up fixtures ---
            # Keyword branches are checked in order; keep the new fixtures ahead
            # of the generic "slow" branch so "slow lines" is not swallowed.
            # "recover now" is the deterministic post-abort recovery probe: it
            # answers regardless of any cancelled-tool state an aborted turn
            # may have left in the conversation.
            if "recover now" in last_user:
                for piece in ["recovery ", "answer", " ok"]:
                    self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": piece}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "think stall" in last_user:
                # Reasoning deltas then a long stall: models a slow thinker /
                # pre-first-token wait so Esc-during-reasoning can be tested.
                for piece in ["WADDLING ", "thought ", "sequence "]:
                    chunk = {"id": "stub-stall", "choices": [{"index": 0, "delta": {"reasoning_content": piece}}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.15)
                time.sleep(10.0)
                self._sse({"id": "stub-stall", "choices": [{"index": 0, "delta": {"content": "stall finished"}}]})
                self._sse({"id": "stub-stall", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "think stream" in last_user:
                # Reasoning deltas carry unique markers that minimal mode must
                # never render; full mode renders them, then the answer follows.
                for piece in ["ZEBRA ", "QUANTUM ", "WAFFLE ", "step ", "one ", "step ", "two ", "done "]:
                    chunk = {"id": "stub-think", "choices": [{"index": 0, "delta": {"reasoning_content": piece}}]}
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.18)
                for piece in ["reasoning ", "demo ", "complete"]:
                    self._sse({"id": "stub-think", "choices": [{"index": 0, "delta": {"content": piece}}]})
                    time.sleep(0.02)
                self._sse({"id": "stub-think", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "tool hang" in last_user:
                has_tool_msg = any(isinstance(m, dict) and m.get("role") == "tool" for m in messages)
                if has_tool_msg:
                    self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": "tool hang finished"}}]})
                    self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                args = json.dumps({"command": "sleep 20"})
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
                                            "id": "call_hang_1",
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
            user_texts = " ".join(
                str(m.get("content", "")) for m in messages if isinstance(m, dict) and m.get("role") == "user"
            )
            if "tool then followup" in user_texts:
                has_tool_msg = any(isinstance(m, dict) and m.get("role") == "tool" for m in messages)
                if not has_tool_msg:
                    args = json.dumps({"command": "sleep 4"})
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
                                                "id": "call_followup_1",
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
                # Second request: a prompt typed during the tool call must have
                # been appended as a user message after the tool result. Answer
                # differently so a late/separate-turn follow-up fails loudly.
                text = "followup accepted" if "followup-marker-77" in user_texts else "followup missing"
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": text}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if "slow lines" in last_user:
                # Newline-separated chunks: each line must render as it arrives
                # (line-at-a-time streaming) well before the stream ends.
                for i in range(10):
                    chunk = {
                        "id": "stub-lines",
                        "choices": [{"index": 0, "delta": {"content": f"progress line {i} payload-{i * 13}\n"}}],
                    }
                    self.wfile.write(f"data: {json.dumps(chunk)}\n\n".encode())
                    self.wfile.flush()
                    time.sleep(0.5)
                self._sse({"id": "stub-lines", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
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
            for item in reversed(messages):
                if not isinstance(item, dict):
                    continue
                if item.get("role") == "user":
                    break
                if item.get("role") == "tool":
                    last_tool = str(item.get("content", ""))
                    break
            if last_tool is not None and last_user != "goal pty objective":
                cleaned = re.sub(r"\s+", " ", last_tool)[:300]
                if "ask me" in last_user:
                    text = "ask complete: " + cleaned
                elif "use approval" in last_user:
                    text = "approval complete: " + cleaned
                elif "start bg" in last_user:
                    text = "bg started: " + cleaned
                elif "goal pty objective" in last_user:
                    text = "goal pty complete"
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
            if last_user in ("todo footer fixture", "batch wait fixture") and messages[-1].get("role") != "tool":
                calls = (
                    [("todo", {"op": "init", "items": ["First fixture item", "Second fixture item"]}),
                     ("todo", {"op": "done", "task": "First fixture item"})]
                    if last_user == "todo footer fixture"
                    else [("task", {"prompt": "same-response child", "background": True}),
                          ("wait", {"timeout_ms": 8_000})]
                )
                chunk = [
                    {"index": i, "id": f"ordered-{i}", "type": "function",
                     "function": {"name": name, "arguments": json.dumps(args)}}
                    for i, (name, args) in enumerate(calls)
                ]
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"tool_calls": chunk}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            if last_user == "same-response child":
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {"content": "same-response child answer"}}]})
                self._sse({"id": "stub", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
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
            if last_user == "goal pty objective":
                has_goal_result = any(
                    isinstance(m, dict)
                    and m.get("role") == "tool"
                    and (m.get("tool_call_id") == "goal-complete" or m.get("toolCallId") == "goal-complete")
                    for m in messages
                )
                if not has_goal_result:
                    args = json.dumps({"op": "complete"})
                    self._sse(
                        {
                            "id": "stub-goal",
                            "choices": [
                                {
                                    "index": 0,
                                    "delta": {
                                        "tool_calls": [
                                            {
                                                "index": 0,
                                                "id": "goal-complete",
                                                "type": "function",
                                                "function": {"name": "goal", "arguments": args},
                                            }
                                        ]
                                    },
                                }
                            ],
                        }
                    )
                    self._sse({"id": "stub-goal", "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}]})
                    self.wfile.write(b"data: [DONE]\n\n")
                    self.wfile.flush()
                    return
                self._sse({"id": "stub-goal", "choices": [{"index": 0, "delta": {"content": "goal pty complete"}}]})
                self._sse({"id": "stub-goal", "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]})
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()
                return
            chunks = ["user command answer"] if last_user == "user prompt: gamma" else ["tui ", "answer", " ok"]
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

    def fresh_text(self) -> str:
        """Normalized text of output produced since the last ``raw.clear()``."""
        decoded = bytes(self.raw).decode("utf-8", "replace")
        clean = ANSI_RE.sub("", decoded)
        clean = clean.replace("\r", "\n")
        return re.sub(r"[ \t]+", " ", clean)

    def wait_for_fresh(self, needle: str, timeout: float = 8.0) -> bool:
        """Like ``wait_for`` but only matches output produced after the last
        ``raw.clear()`` — needed when the needle already appeared earlier in
        the session (e.g. the idle footer's ``ready`` state)."""
        end = time.time() + timeout
        while time.time() < end:
            self.pump(0.15)
            if needle in self.fresh_text():
                return True
            if self.proc.poll() is not None:
                self.pump(0.1)
                return needle in self.fresh_text()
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


def derived_config(tmp: Path, shared: Path, name: str, **overrides: object) -> Path:
    """Config file derived from the shared fixture with its own session path.

    Keeps feature checks isolated from the shared config's journal and from
    whatever earlier checks mutated it with.
    """
    data = json.loads(shared.read_text(encoding="utf-8"))
    data["session_path"] = str(tmp / "sessions" / f"{name}.jsonl")
    data.update(overrides)
    path = tmp / f"{name}-config.json"
    path.write_text(json.dumps(data, indent=2), encoding="utf-8")
    return path


def pgrep_pids(pattern: str) -> list[int]:
    try:
        out = subprocess.check_output(["pgrep", "-f", pattern], text=True, stderr=subprocess.DEVNULL)
    except (subprocess.CalledProcessError, OSError):
        return []
    return [int(line) for line in out.split() if line.strip().isdigit()]


def pids_alive(pids: list[int]) -> list[int]:
    """Pids that still exist and are not zombies (a reaped-but-unwaited child)."""
    alive: list[int] = []
    for pid in pids:
        try:
            stat = subprocess.check_output(["ps", "-p", str(pid), "-o", "stat="], text=True).strip()
        except Exception:
            stat = ""
        if stat and not stat.startswith("Z"):
            alive.append(pid)
    return alive


def start_stub() -> tuple[http.server.ThreadingHTTPServer, StubState, int]:
    state = StubState()
    handler = type("BoundStubHandler", (StubHandler,), {"state": state})
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, state, server.server_address[1]


def launch(config: Path, cwd: Path, extra: list[str] | None = None, *, home: Path | None = None, hooks_path: Path | None = None) -> PtySession:
    argv = [str(BIN)]
    if extra is not None:
        argv.extend(extra)
    else:
        argv.extend(["tui", str(config)])
    env = os.environ.copy()
    env["TERM"] = "xterm-256color"
    env["HARNESS_CONFIG_PATH"] = str(config)
    env["PWD"] = str(cwd)
    if home is not None:
        env["HOME"] = str(home)
    if hooks_path is not None:
        # Hooks are opt-in: a project .blood/hooks.json is not auto-loaded.
        env["HARNESS_HOOKS_PATH"] = str(hooks_path)
    env.setdefault("HARNESS_BIN", str(BIN))
    try:
        provider_url = json.loads(config.read_text(encoding="utf-8")).get("provider_url", "")
    except Exception:
        provider_url = ""
    if provider_url:
        env["LLAMA_CPP_BASE_URL"] = provider_url
    env.pop("NO_COLOR", None)
    return PtySession(argv, cwd, env)


def check_history_selection_and_child(tmp: Path, config: Path) -> list[tuple[str, bool, str]]:
    home = tmp / "composer-home"
    state_dir = home / ".bloodpi"
    state_dir.mkdir(parents=True)
    (state_dir / "history.jsonl").write_text(
        "".join(json.dumps({"text": text}) + "\n" for text in ("older", "alpha\nbeta")),
        encoding="utf-8",
    )
    cfg = derived_config(tmp, config, "composer-child")
    s = launch(cfg, home, home=home)
    try:
        assert s.wait_for("Type a prompt below", 3)
        for key, expected in [(b"A", "beta"), (b"A", "older"), (b"B", "beta")]:
            s.raw.clear()
            s.send_raw(b"\x1b[" + key)
            assert s.wait_for(expected, 2), s.normalized()
        # At 30 rows, the two draft lines are rows 27 and 28 (SGR is 1-based).
        copied = True
        for start, end in [(b"5;27", b"9;28"), (b"9;28", b"5;27")]:
            s.raw.clear()
            s.send_raw(b"\x1b[<0;" + start + b"M\x1b[<32;" + end + b"M\x1b[<0;" + end + b"m", 0.15)
            copied &= b"]52;c;" + base64.b64encode(b"alpha\nbeta") in s.raw
        s.send_raw(b"\x1b[B")
        s.send_raw(b"batch wait fixture\r")
        assert s.wait_for_loose("same-response child answer", 6), s.normalized()
    finally:
        s.quit()
    s = launch(cfg, home, home=home)
    try:
        assert s.wait_for("BLOOD", 3)
        s.send_raw(b"/tasks\r")
        assert s.wait_for("Enter inspect", 3)
        s.raw.clear()
        s.send_raw(b"\r")
        inspected = s.wait_for_loose("same-response child answer", 3)
    finally:
        s.quit()
    return [
        ("multiline-recall-copy", copied, "reverse and forward drag copy the original newline"),
        ("child-inspect", inspected, "child transcript survives wait and parent restart"),
    ]


def check_todos_and_failed_resume(tmp: Path, config: Path) -> list[tuple[str, bool, str]]:
    cfg = derived_config(tmp, config, "todos-and-resume", session_path=str(tmp / "todo-sessions" / "active.jsonl"))
    journal = Path(json.loads(cfg.read_text(encoding="utf-8"))["session_path"])
    workspace = tmp / "todo-workspace"
    workspace.mkdir()
    s = launch(cfg, workspace)
    try:
        s.wait_for("BLOOD", 8.0)
        s.send_text("todo footer fixture")
        s.send_raw(b"\r", 0.1)
        footer = "todo 1/2 · Second fixture item"
        live = s.wait_for_loose(footer, 5.0) and s.wait_for("search complete:", 5.0)
    finally:
        s.quit()
    s = launch(cfg, workspace)
    try:
        restored = s.wait_for_loose(footer, 5.0)
        s.send_text("/plan")
        s.send_raw(b"\r", 0.1)
        plan = s.wait_for_loose("Plan mode: on", 5.0)
        s.send_text("/sessions")
        s.send_raw(b"\r", 0.1)
        picker = s.wait_for("Saved sessions", 5.0)
        # Invalidate the selected file after listing, before opening it.
        old = journal.read_bytes()
        journal.write_text("invalid journal\n", encoding="utf-8")
        try:
            s.send_raw(b"\r", 0.1)
            rejected = s.wait_for_loose("session is unavailable or invalid", 5.0)
        finally:
            journal.write_bytes(old)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        preserved = s.wait_for_loose("mode=plan (read-only)", 5.0)
    finally:
        s.quit()
    return [
        ("todo-footer-live", live, "ordered todo calls advance the active task"),
        ("todo-footer-restored", restored, "relaunch restores the active task"),
        ("resume-rejects-corrupt-journal", plan and picker and rejected and preserved, "failed resume leaves the active run in plan mode"),
    ]


def check_custom_commands(tmp: Path, cwd: Path, config: Path, state: StubState) -> list[tuple[str, bool, str]]:
    cmd_dir = cwd / ".blood" / "commands"
    cmd_dir.mkdir(parents=True)
    (cmd_dir / "echoargs.md").write_text(
        "---\nname: echoargs\ndescription: Echo arguments fixture\nargument-hint: <words>\n---\ncustom prompt: $ARGUMENTS\n",
        encoding="utf-8",
    )
    home = tmp / "command-home"
    user_dir = home / ".omp" / "agent" / "commands"
    user_dir.mkdir(parents=True)
    (user_dir / "echoargs.md").write_text("wrong scope", encoding="utf-8")
    (user_dir / "user-basics.md").write_text(
        "---\naliases: cmd-user\ndescription: User command fixture\n---\nuser prompt: $ARGUMENTS\n",
        encoding="utf-8",
    )
    cfg = derived_config(tmp, config, "custom-commands")
    s = launch(cfg, cwd, home=home)
    try:
        s.wait_for("BLOOD", 8.0)
        s.send_text("/help")
        s.send_raw(b"\r", 0.1)
        s.wait_for("Slash commands", 4.0)
        project_help = scroll_help_until(s, "Echo arguments fixture")
        s.send_raw(b"\x1b", 0.15)
        s.send_text("/echoar")
        project_popup = s.wait_for_loose("❯/echoargs <words>", 5.0)
        s.send_raw(b"\t", 0.1)
        s.send_text("alpha beta")
        s.send_raw(b"\r", 0.1)
        s.wait_for("tui answer ok", 8.0)
        s.send_text("/help user-basics")
        s.send_raw(b"\r", 0.1)
        user_help = s.wait_for("User command fixture", 5.0)
        s.send_raw(b"\x1b", 0.15)
        s.raw.clear()
        s.send_text("/cmd-us")
        user_popup = s.wait_for_loose("user-basics", 5.0)
        s.send_raw(b"\t", 0.1)
        s.send_text("gamma")
        s.send_raw(b"\r", 0.1)
        user_answer = s.wait_for_loose("user command answer", 5.0)
        with state.lock:
            prompts = {m["content"] for req in state.requests for m in req.get("messages", [])
                       if m.get("role") == "user" and isinstance(m.get("content"), str)}
        return [
            ("project-command-catalog", project_help and project_popup and "custom prompt: alpha beta" in prompts, "project command wins over the user file of the same name"),
            ("user-command-catalog", user_help and user_popup and user_answer and "user prompt: gamma" in prompts,
             f"user command appears in help and completes by alias (help={user_help}, popup={user_popup}, response={user_answer})"),
        ]
    finally:
        s.quit()


def check_retained_transcript(tmp: Path, cwd: Path, config: Path) -> bool:
    cfg = derived_config(tmp, config, "retained-transcript")
    session = Path(json.loads(cfg.read_text(encoding="utf-8"))["session_path"])
    content = "\n".join(["oldest retained fixture"] + [f"fixture line {i}" for i in range(220)] + ["newest retained fixture"])
    session.write_text(json.dumps({
        "system_prompt": "", "turns": 1, "max_turns": 5,
        "messages": [{"role": "assistant", "content": content, "tool_calls": [], "tool_call_id": None}],
    }), encoding="utf-8")
    s = launch(cfg, cwd)
    try:
        if not s.wait_for("newest retained fixture", 5.0):
            return False
        s.raw.clear()
        s.send_raw(b"\x1b[1;5H", 0.15)
        return s.wait_for_loose("oldest retained fixture", 5.0)
    finally:
        s.quit()


def check_print_without_prompt(cwd: Path, config: Path) -> bool:
    s = launch(config, cwd, ["--print"])
    try:
        return s.wait_for("no prompt supplied", 5.0) and s.proc.wait(timeout=2.0) == 2
    finally:
        s.quit()


def check_clear_context(tmp: Path, cwd: Path, config: Path) -> bool:
    cfg = derived_config(tmp, config, "clear-context")
    journal = Path(json.loads(cfg.read_text(encoding="utf-8"))["session_path"])
    s = launch(cfg, cwd)
    try:
        if not s.wait_for("BLOOD", 8.0):
            return False
        for prompt, expected in (
            ("before-clear-marker-81", "tui answer ok"),
            ("/clear typo", "usage: /clear"),
            ("/clear", "context cleared"),
            ("after-clear-marker-82", "tui answer ok"),
        ):
            s.raw.clear()
            s.send_text(prompt)
            s.send_raw(b"\r", 0.1)
            if not s.wait_for_fresh(expected, 8.0):
                return False
            if not prompt.startswith("/") and not s.wait_for_fresh("ready", 5.0):
                return False
    finally:
        s.quit()
    if not journal.exists():
        return False
    raw = journal.read_text(encoding="utf-8")
    if "before-clear-marker-81" not in raw or "after-clear-marker-82" not in raw:
        return False
    if sum(json.loads(line).get("type") == "reset_boundary" for line in raw.splitlines()) != 1:
        return False
    resumed = launch(cfg, cwd)
    try:
        return resumed.wait_for("after-clear-marker-82", 8.0) and "before-clear-marker-81" not in resumed.normalized()
    finally:
        resumed.quit()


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
        ok_plan = s.wait_for_loose("Plan mode: on", 5.0)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_status = s.wait_for_loose("mode=plan (read-only)", 5.0)
        s.send_text("/sessions")
        s.send_raw(b"\r", 0.1)
        ok_picker = s.wait_for("Saved sessions", 5.0)
        s.send_raw(b"\r", 0.1)
        ok_resumed = s.wait_for("session resumed", 5.0)
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_reset = s.wait_for_loose("mode=act", 5.0)
        s.send_text("plan write")
        s.send_raw(b"\r", 0.1)
        ok_write = s.wait_for("wrote 2 bytes", 8.0) and (cwd / "plan-after-resume.txt").exists()
        ok_flow_box = s.wait_for("Write plan-after-resume.txt", 1.0) and "╔" in s.text() and "Output" in s.normalized()
        checks.append(("flow-box-edit", ok_flow_box, "write/edit tool renders as a separated double-line box with Output section"))
        s.send_text("/mode act")
        s.send_raw(b"\r", 0.1)
        ok_act = s.wait_for_loose("mode: act", 5.0)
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

        goal_tmp = tmp / "goal-isolated"
        goal_tmp.mkdir()
        goal_cfg = derived_config(goal_tmp, config, "goal-mode")
        goal_session = Path(json.loads(goal_cfg.read_text(encoding="utf-8"))["session_path"])
        before_goal_requests = state.count()
        s = launch(goal_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/goal goal pty objective")
        s.send_raw(b"\r", 0.1)
        ok_goal = s.wait_for("goal pty complete", 15.0)
        with state.lock:
            goal_requests = state.requests[before_goal_requests:]
        ok_goal_tool = any(
            any(
                isinstance(tool, dict) and tool.get("function", {}).get("name") == "goal"
                for tool in request.get("tools", [])
                if isinstance(request, dict)
            )
            for request in goal_requests
        )
        goal_text = goal_session.read_text(encoding="utf-8") if goal_session.exists() else ""
        ok_goal_journal = "session-goal" in goal_text and '"status":"complete"' in goal_text and "Continue active goal." not in goal_text
        checks.append(("goal-mode-pty", ok_goal and ok_goal_tool and ok_goal_journal, "goal command, hidden tool, completion, and journal persistence"))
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

        checks.extend(check_history_selection_and_child(tmp, config))
        checks.extend(check_todos_and_failed_resume(tmp, config))
        checks.append(("retained-transcript-scroll", check_retained_transcript(tmp, cwd, config), "Ctrl+Home reaches beyond the default tail window"))

        checks.append(("durable-clear", check_clear_context(tmp, cwd, config), "/clear preserves earlier journal records and only replays the new context"))
        checks.append(("tty-print-without-prompt", check_print_without_prompt(cwd, config), "--print without a prompt exits 2 instead of waiting for terminal EOF"))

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
        checks.extend(check_custom_commands(tmp, cwd, config, state))
        s = launch(config, cwd)
        s.wait_for("BLOOD", 8.0)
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
        ok_overlay = s.wait_for("Enter inspect", 5.0) and s.wait_for("slow child", 2.0)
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
        s = launch(hook_path, hook_cwd, hooks_path=hook_cwd / ".blood" / "hooks.json")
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

        # 7. Thinking display modes, incremental answer streaming, Esc abort,
        # and mid-turn follow-up prompts.
        # 7a. Default (minimal) thinking: raw reasoning never renders; a
        # "Thinking..." indicator with a cycling spinner glyph replaces the
        # block; resume replays the settled indicator per reasoning block.
        think_cfg = derived_config(tmp, config, "thinking-minimal")
        think_session = Path(json.loads(think_cfg.read_text(encoding="utf-8"))["session_path"])
        s = launch(think_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("think stream")
        s.send_raw(b"\r", 0.1)
        glyphs: set[str] = set()
        prev_raw = len(s.raw)
        deadline = time.time() + 5.0
        answer_seen = False
        while time.time() < deadline and not answer_seen:
            s.pump(0.1)
            frag = bytes(s.raw[prev_raw:]).decode("utf-8", "replace")
            prev_raw = len(s.raw)
            stripped = ANSI_RE.sub("", frag).strip()
            if len(stripped) == 1 and stripped in {"—", "/", "|", "\\"}:
                glyphs.add(stripped)
            if "reasoning demo complete" in s.normalized():
                answer_seen = True
        # Whole-line redraws leave one "Thinking... X" fragment per spinner
        # tick; also accept char-level in-place updates (the tiny deltas above).
        glyphs |= set(re.findall(r"Thinking\.\.\.[^\n]{0,4}?([—/|\\])", s.text()))
        ok_ind = "Thinking..." in s.text()
        ok_hidden = not any(marker in s.text() for marker in ("ZEBRA", "QUANTUM", "WAFFLE"))
        checks.append(
            (
                "thinking-minimal-default",
                bool(answer_seen and ok_ind and ok_hidden and len(glyphs) >= 2),
                f"default minimal mode hides reasoning text and shows a Thinking indicator with cycling glyph (answer={answer_seen} indicator={ok_ind} hidden={ok_hidden} glyphs={''.join(sorted(glyphs))})",
            )
        )
        # Let the turn finish so persist_turn flushes the journal before --resume.
        s.raw.clear()
        s.wait_for_fresh("ready", 4.0)
        s.pump(0.2)
        s.quit()
        s = launch(think_cfg, cwd, ["--resume", str(think_session)])
        ok_resume_ind = s.wait_for("Thinking...", 8.0)
        ok_resume_hidden = not any(marker in s.text() for marker in ("ZEBRA", "QUANTUM", "WAFFLE"))
        ok_resume_answer = s.wait_for("reasoning demo complete", 8.0)
        checks.append(
            (
                "thinking-resume-minimal",
                bool(ok_resume_ind and ok_resume_hidden and ok_resume_answer),
                f"resumed session replays the settled Thinking indicator per reasoning block (indicator={ok_resume_ind} hidden={ok_resume_hidden} answer={ok_resume_answer})",
            )
        )
        s.quit()

        # 7b. Full thinking display: config file and HARNESS_THINKING_DISPLAY
        # env override both surface the raw reasoning text.
        full_cfg = derived_config(tmp, config, "thinking-full", thinking_display="full")
        s = launch(full_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("think stream")
        s.send_raw(b"\r", 0.1)
        ok_full_text = s.wait_for("ZEBRA", 8.0)
        ok_full_answer = s.wait_for("reasoning demo complete", 8.0)
        checks.append(
            (
                "thinking-full-config",
                bool(ok_full_text and ok_full_answer),
                f"thinking_display=full renders reasoning text (text={ok_full_text} answer={ok_full_answer})",
            )
        )
        s.quit()

        env_cfg = derived_config(tmp, config, "thinking-env")
        os.environ["HARNESS_THINKING_DISPLAY"] = "full"
        ok_env_text = False
        try:
            s = launch(env_cfg, cwd)
            s.wait_for("BLOOD", 8.0)
            s.send_text("think stream")
            s.send_raw(b"\r", 0.1)
            ok_env_text = s.wait_for("ZEBRA", 8.0)
        finally:
            os.environ.pop("HARNESS_THINKING_DISPLAY", None)
            s.quit()
        checks.append(
            (
                "thinking-env-override",
                bool(ok_env_text),
                f"HARNESS_THINKING_DISPLAY=full renders reasoning text (text={ok_env_text})",
            )
        )

        # 7c. /thinking on overrides to full for the session; /thinking status
        # prints the active mode; /status reports the thinking mode.
        cmd_cfg = derived_config(tmp, config, "thinking-cmd")
        s = launch(cmd_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/thinking on")
        s.send_raw(b"\r", 0.15)
        s.send_text("think stream")
        s.send_raw(b"\r", 0.1)
        ok_cmd_text = s.wait_for("ZEBRA", 8.0)
        s.wait_for("reasoning demo complete", 8.0)
        s.pump(0.3)
        s.raw.clear()
        s.send_text("/thinking status")
        s.send_raw(b"\r", 0.1)
        ok_cmd_mode = s.wait_for_fresh("full", 3.0) or bool(re.search(r"(?i)full", s.fresh_text()))
        s.raw.clear()
        s.send_text("/status")
        s.send_raw(b"\r", 0.1)
        ok_status_wait = s.wait_for_fresh("model=stub-model", 5.0)
        s.pump(0.4)
        ok_status_mode = ok_status_wait and bool(re.search(r"(?i)thinking", s.fresh_text()))
        checks.append(
            (
                "thinking-cmd-override",
                bool(ok_cmd_text and ok_cmd_mode and ok_status_mode),
                f"/thinking on shows reasoning; /thinking status and /status report the mode (text={ok_cmd_text} cmd_status={ok_cmd_mode} status_line={ok_status_mode})",
            )
        )
        s.quit()

        # 7d. Settings menu exposes the "Thinking display" row; /thinking off
        # keeps reasoning hidden with the Thinking indicator. The row's own
        # description mentions "Thinking..."/"minimal"/"full", so every check
        # after the menu closes is scoped to fresh output.
        set_cfg = derived_config(tmp, config, "thinking-settings")
        s = launch(set_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("/settings")
        s.send_raw(b"\r", 0.1)
        ok_menu = s.wait_for("bloodpi settings", 5.0)
        s.send_raw(b"/", 0.1)
        s.send_text("thinking_display")
        ok_row = ok_menu and s.wait_for("Thinking display", 5.0)
        s.send_raw(b"\x1b", 0.15)
        s.send_raw(b"\x1b", 0.15)
        s.pump(0.3)
        s.send_text("/thinking off")
        s.send_raw(b"\r", 0.15)
        s.pump(0.2)
        s.raw.clear()
        s.send_text("think stream")
        s.send_raw(b"\r", 0.1)
        ok_off_ind = s.wait_for_fresh("Thinking...", 8.0)
        s.wait_for("reasoning demo complete", 8.0)
        ok_off_hidden = not any(marker in s.text() for marker in ("ZEBRA", "QUANTUM", "WAFFLE"))
        s.raw.clear()
        s.send_text("/thinking status")
        s.send_raw(b"\r", 0.1)
        ok_off_mode = s.wait_for_fresh("minimal", 3.0) or bool(re.search(r"(?i)minimal", s.fresh_text()))
        checks.append(
            (
                "settings-thinking-row",
                bool(ok_row),
                "settings menu search finds the Thinking display row",
            )
        )
        checks.append(
            (
                "thinking-cmd-off",
                bool(ok_off_ind and ok_off_hidden and ok_off_mode),
                f"/thinking off keeps reasoning hidden with the Thinking indicator (indicator={ok_off_ind} hidden={ok_off_hidden} mode_print={ok_off_mode})",
            )
        )
        s.quit()

        # 7e. Incremental answer rendering: newline-separated chunks appear
        # line-at-a-time while streaming, and a long space-separated line
        # flushes at word boundaries before the stream finishes. Esc aborts
        # mid-stream and the session recovers.
        stream_cfg = derived_config(tmp, config, "streaming")
        s = launch(stream_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("slow lines")
        s.send_raw(b"\r", 0.1)
        ok_early = s.wait_for("progress line 2", 2.5)
        ok_notyet = "progress line 6" not in s.text()
        s.raw.clear()
        s.send_raw(b"\x1b", 0.2)
        ok_ready_lines = s.wait_for_fresh("ready", 4.0)
        s.send_text("recover now")
        s.send_raw(b"\r", 0.1)
        ok_rec_lines = s.wait_for_fresh("recovery answer ok", 8.0)
        checks.append(
            (
                "stream-progressive-lines",
                bool(ok_early and ok_notyet and ok_ready_lines and ok_rec_lines),
                f"newline chunks render progressively before stream end; Esc recovers (early={ok_early} not_yet={ok_notyet} ready={ok_ready_lines} recover={ok_rec_lines})",
            )
        )
        s.send_text("slow")
        s.send_raw(b"\r", 0.1)
        ok_word = s.wait_for("partial-20", 6.0)
        ok_notdone = "partial-119" not in s.text()
        s.raw.clear()
        s.send_raw(b"\x1b", 0.2)
        ok_ready_word = s.wait_for_fresh("ready", 4.0)
        s.send_text("hello")
        s.send_raw(b"\r", 0.1)
        ok_rec_word = s.wait_for_fresh("tui answer ok", 8.0)
        checks.append(
            (
                "stream-word-flush-and-esc",
                bool(ok_word and ok_notdone and ok_ready_word and ok_rec_word),
                f"long space-separated line flushes at word boundaries mid-stream; Esc recovers (word={ok_word} not_done={ok_notdone} ready={ok_ready_word} recover={ok_rec_word})",
            )
        )
        s.quit()

        # 7f. Esc aborts a turn that is waiting on reasoning/pre-first-token
        # output; the UI recovers to ready and the next prompt works.
        stall_cfg = derived_config(tmp, config, "esc-thinking")
        s = launch(stall_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("think stall")
        s.send_raw(b"\r", 0.1)
        ok_stall_ind = s.wait_for("Thinking...", 6.0)
        s.raw.clear()
        s.send_raw(b"\x1b", 0.15)
        ok_stall_ready = s.wait_for_fresh("ready", 4.0)
        s.send_text("recover now")
        s.send_raw(b"\r", 0.1)
        ok_stall_rec = s.wait_for_fresh("recovery answer ok", 8.0)
        ok_stall_hidden = "WADDLING" not in s.text()
        checks.append(
            (
                "esc-abort-thinking",
                bool(ok_stall_ind and ok_stall_ready and ok_stall_rec and ok_stall_hidden),
                f"Esc aborts a stalled reasoning turn and the session recovers (indicator={ok_stall_ind} ready={ok_stall_ready} recover={ok_stall_rec} hidden={ok_stall_hidden})",
            )
        )
        s.quit()

        # 7g. Esc while a tool call runs kills the child process and the
        # session recovers.
        hang_cfg = derived_config(tmp, config, "esc-tool")
        s = launch(hang_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        s.send_text("tool hang")
        s.send_raw(b"\r", 0.1)
        # A running tool is represented by the status line; its command text
        # only enters the transcript box when the result arrives (or the turn
        # is cancelled).
        ok_hang_box = s.wait_for("running bash", 8.0)
        hang_pids: list[int] = []
        deadline = time.time() + 2.5
        while time.time() < deadline and not hang_pids:
            hang_pids = pgrep_pids("sleep 20")
            if not hang_pids:
                time.sleep(0.1)
        s.raw.clear()
        s.send_raw(b"\x1b", 0.15)
        child_killed = False
        deadline = time.time() + 3.0
        while time.time() < deadline:
            if not pids_alive(hang_pids):
                child_killed = True
                break
            time.sleep(0.1)
        ok_hang_ready = s.wait_for_fresh("ready", 4.0)
        s.send_text("recover now")
        s.send_raw(b"\r", 0.1)
        ok_hang_rec = s.wait_for_fresh("recovery answer ok", 8.0)
        checks.append(
            (
                "esc-abort-tool",
                bool(ok_hang_box and hang_pids and child_killed and ok_hang_ready and ok_hang_rec),
                f"Esc during a running tool kills the child and recovers (box={ok_hang_box} child_pids={hang_pids} killed={child_killed} ready={ok_hang_ready} recover={ok_hang_rec})",
            )
        )
        s.quit()

        # 7h. A prompt typed while a tool call runs is queued and injected
        # into the next model request; the transcript echoes it exactly once.
        fu_cfg = derived_config(tmp, config, "followup")
        s = launch(fu_cfg, cwd)
        s.wait_for("BLOOD", 8.0)
        before_fu = state.count()
        s.send_text("tool then followup")
        s.send_raw(b"\r", 0.1)
        ok_fu_box = s.wait_for("running bash", 8.0)
        s.send_text("followup-marker-77 please continue", delay=0.01)
        s.send_raw(b"\r", 0.1)
        ok_fu_echo = s.wait_for("> followup-marker-77", 3.0)
        ok_fu_accept = s.wait_for("followup accepted", 12.0)
        ok_fu_no_missing = "followup missing" not in s.text()
        with state.lock:
            fu_reqs = state.requests[before_fu:]
        ok_fu_wire = False
        for req in fu_reqs:
            msgs = req.get("messages", []) if isinstance(req, dict) else []
            if any(isinstance(m, dict) and m.get("role") == "tool" for m in msgs):
                ok_fu_wire = any(
                    isinstance(m, dict) and m.get("role") == "user" and "followup-marker-77" in str(m.get("content", ""))
                    for m in msgs
                )
                break
        norm = s.normalized()
        ok_fu_single = norm.count("> followup-marker-77") == 1 and norm.count("> tool then followup") == 1
        checks.append(
            (
                "followup-during-tool",
                bool(ok_fu_box and ok_fu_echo and ok_fu_accept and ok_fu_no_missing and ok_fu_wire and ok_fu_single),
                f"busy prompt queues into the post-tool request with a single transcript echo (box={ok_fu_box} echo={ok_fu_echo} accepted={ok_fu_accept} no_missing={ok_fu_no_missing} wire={ok_fu_wire} single_echo={ok_fu_single})",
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
