#!/usr/bin/env python3
"""Reproducible OMP-vs-Bloodpi benchmark suite.

Measures process startup, a direct tool call (`read`), a headless one-turn
agent run with a deterministic local OpenAI-compatible stub provider (text and
tool-call round trips), TUI startup-to-composer latency in a real PTY, and
source/binary size. All provider traffic stays on loopback and is deterministic;
no real model or network endpoint is used.

Usage (from the repository root after `blood build`):

    python3 benchmarks/benchmark.py --omp-bin /path/to/omp

Defaults: OMP binary from `--omp-bin` / `OMP_BIN` / `omp` on PATH; Bloodpi
binary `./bloodpi`; OMP source tree optional via `--omp-src` for codebase size
comparison. Results are printed and optionally written with `--write-json`.
"""

from __future__ import annotations

import argparse
import fcntl
import http.server
import json
import os
import pty
import select
import signal
import socketserver
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def percentile(values: list[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    idx = (len(ordered) - 1) * pct
    lo = int(idx)
    hi = min(lo + 1, len(ordered) - 1)
    frac = idx - lo
    return ordered[lo] * (1 - frac) + ordered[hi] * frac


def summarize(values: list[float]) -> dict[str, float]:
    return {
        "n": len(values),
        "median": round(statistics.median(values), 4),
        "mean": round(statistics.mean(values), 4),
        "p95": round(percentile(values, 0.95), 4),
        "min": round(min(values), 4),
        "max": round(max(values), 4),
    }


def clean_env(extra: dict[str, str]) -> dict[str, str]:
    """Drop inherited OMP/PI/HARNESS/BLOOD state so runs are isolated."""
    env = {
        k: v
        for k, v in os.environ.items()
        if not k.startswith(("OMP", "PI_", "HARNESS", "BLOOD"))
    }
    env.update(
        {
            "PATH": os.environ.get("PATH", ""),
            "LANG": "C.UTF-8",
            "LC_ALL": "C.UTF-8",
            "NO_COLOR": "1",
        }
    )
    env.update(extra)
    return env


def run_timed(
    cmd: list[str], env: dict[str, str], cwd: Path, timeout: float = 60.0
) -> tuple[int, float, int, str, str]:
    """Run a child; return (exit code, wall seconds, max RSS KiB, stdout, stderr)."""
    out_f = tempfile.TemporaryFile()
    err_f = tempfile.TemporaryFile()
    start = time.perf_counter()
    proc = subprocess.Popen(cmd, cwd=cwd, env=env, stdout=out_f, stderr=err_f)
    deadline = time.monotonic() + timeout
    status = 0
    rusage = None
    while True:
        pid, status, rusage = os.wait4(proc.pid, os.WNOHANG)
        if pid == proc.pid:
            break
        if time.monotonic() > deadline:
            proc.kill()
            pid, status, rusage = os.wait4(proc.pid, 0)
            break
        time.sleep(0.002)
    elapsed = time.perf_counter() - start
    proc.returncode = os.waitstatus_to_exitcode(status)
    out_f.seek(0)
    err_f.seek(0)
    out = out_f.read().decode("utf-8", "replace")
    err = err_f.read().decode("utf-8", "replace")
    out_f.close()
    err_f.close()
    return proc.returncode, elapsed, int(rusage.ru_maxrss), out, err


class StubState:
    mode = "text"


class StubHandler(http.server.BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args: object) -> None:
        pass

    def _send_json(self, payload: dict) -> None:
        body = json.dumps(payload).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _send_sse(self, chunks: list[dict]) -> None:
        body = b"".join(
            b"data: " + json.dumps(c).encode() + b"\n\n" for c in chunks
        ) + b"data: [DONE]\n\n"
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        if self.path.endswith("/models"):
            self._send_json({"data": [{"id": "stub-model", "object": "model"}]})
        else:
            self._send_json({})

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length)
        try:
            request = json.loads(raw or b"{}")
        except json.JSONDecodeError:
            request = {}
        messages = request.get("messages", []) if isinstance(request, dict) else []
        has_tool_result = any(m.get("role") == "tool" for m in messages)
        if self.server.state.mode == "tool" and not has_tool_result:  # type: ignore[attr-defined]
            chunks = [
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": "stub-model",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {
                                "role": "assistant",
                                "tool_calls": [
                                    {
                                        "index": 0,
                                        "id": "call_stub_1",
                                        "type": "function",
                                        "function": {
                                            "name": "write",
                                            "arguments": json.dumps(
                                                {
                                                    "path": "bench-out.txt",
                                                    "content": "ok",
                                                }
                                            ),
                                        },
                                    }
                                ],
                            },
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": "stub-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "tool_calls"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                },
            ]
        else:
            text = "done" if self.server.state.mode == "tool" else "hello"  # type: ignore[attr-defined]
            chunks = [
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": "stub-model",
                    "choices": [
                        {
                            "index": 0,
                            "delta": {"role": "assistant", "content": text},
                            "finish_reason": None,
                        }
                    ],
                },
                {
                    "id": "chatcmpl-stub",
                    "object": "chat.completion.chunk",
                    "created": 1700000000,
                    "model": "stub-model",
                    "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 10, "completion_tokens": 2, "total_tokens": 12},
                },
            ]
        self._send_sse(chunks)


class StubServer(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True

    def __init__(self) -> None:
        self.state = StubState()
        super().__init__(("127.0.0.1", 0), StubHandler)

    @property
    def port(self) -> int:
        return self.server_address[1]

    def set_mode(self, mode: str) -> None:
        self.state.mode = mode


def start_stub() -> StubServer:
    server = StubServer()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server


def make_omp_agent_dir(root: Path, port: int) -> Path:
    agent = root / "omp-agent"
    agent.mkdir(parents=True, exist_ok=True)
    (agent / "models.yml").write_text(
        f"""providers:
  stub:
    baseUrl: http://127.0.0.1:{port}/v1
    apiKey: STUB_API_KEY
    api: openai-completions
    models:
      - id: stub-model
        name: Stub Model
        api: openai-completions
        contextWindow: 8192
        maxTokens: 1024
        reasoning: false
        input: [text]
"""
    )
    return agent


def make_bloodpi_config(root: Path, port: int) -> Path:
    path = root / "bloodpi-config.json"
    path.write_text(
        json.dumps(
            {
                "provider": "openai-compatible",
                "provider_url": f"http://127.0.0.1:{port}/v1",
                "model": "stub-model",
                "api_key_env": "STUB_API_KEY",
                "allow_http": True,
                "allow_private_ips": True,
                "providers": [
                    {
                        "id": "stub",
                        "kind": "openai_compatible",
                        "base_url": f"http://127.0.0.1:{port}/v1",
                        "api_key_env": "STUB_API_KEY",
                    }
                ],
                "models": [
                    {
                        "id": "stub-model",
                        "display_name": "Stub Model",
                        "provider": "stub",
                        "context_window": 8192,
                        "max_output_tokens": 1024,
                        "local": True,
                    }
                ],
            }
        )
    )
    return path


def make_omp_env(root: Path, agent_dir: Path) -> dict[str, str]:
    home = root / "omp-home"
    home.mkdir(parents=True, exist_ok=True)
    return clean_env(
        {
            "HOME": str(home),
            "PI_CODING_AGENT_DIR": str(agent_dir),
            "STUB_API_KEY": "stub-key",
            "OMP_SKIP_SETUP": "1",
        }
    )


def make_bloodpi_env(root: Path) -> dict[str, str]:
    home = root / "bloodpi-home"
    home.mkdir(parents=True, exist_ok=True)
    return clean_env({"HOME": str(home), "STUB_API_KEY": "stub-key"})


def measure_tui(
    cmd: list[str],
    env: dict[str, str],
    cwd: Path,
    marker: bytes,
    timeout: float = 10.0,
) -> tuple[float | None, float | None, int | None]:
    """Launch in a real PTY; return (first output s, composer-ready s, VmHWM KiB)."""
    master, slave = pty.openpty()
    fcntl.ioctl(slave, termios.TIOCSWINSZ, struct.pack("HHHH", 30, 120, 0, 0))
    start = time.perf_counter()
    proc = subprocess.Popen(
        cmd,
        cwd=cwd,
        env=env,
        stdin=slave,
        stdout=slave,
        stderr=slave,
        close_fds=True,
    )
    os.close(slave)
    data = b""
    first: float | None = None
    ready: float | None = None
    peak_kb: int | None = None
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        r, _, _ = select.select([master], [], [], 0.02)
        if r:
            try:
                chunk = os.read(master, 65536)
            except OSError:
                chunk = b""
            if chunk:
                now = time.perf_counter() - start
                if first is None:
                    first = now
                data += chunk
                if marker in data:
                    ready = now
                    try:
                        status = Path(f"/proc/{proc.pid}/status").read_text()
                        for line in status.splitlines():
                            if line.startswith("VmHWM:"):
                                peak_kb = int(line.split()[1])
                    except OSError:
                        pass
                    break
        if proc.poll() is not None and not r:
            break
    try:
        proc.send_signal(signal.SIGTERM)
        proc.wait(timeout=2)
    except Exception:
        try:
            proc.kill()
        except Exception:
            pass
    try:
        os.close(master)
    except OSError:
        pass
    return first, ready, peak_kb


def codebase_size(bloodpi_root: Path, omp_root: Path | None) -> dict:
    blood_exts = {".blood", ".py"}
    blood_files = []
    for p in sorted(bloodpi_root.rglob("*")):
        if not p.is_file():
            continue
        if ".blood" in p.parts or "__pycache__" in p.parts or "benchmarks" in p.parts or "docs" in p.parts:
            continue
        if p.suffix in blood_exts:
            blood_files.append(p)
    blood_lines = sum(len(p.read_text(errors="ignore").splitlines()) for p in blood_files)
    blood_blood_lines = sum(
        len(p.read_text(errors="ignore").splitlines())
        for p in blood_files
        if p.suffix == ".blood"
    )
    result = {
        "bloodpi": {
            "source_files": len(blood_files),
            "source_lines": blood_lines,
            "blood_lines": blood_blood_lines,
            "python_broker_lines": blood_lines - blood_blood_lines,
        },
        "omp": None,
    }
    if omp_root is not None:
        exts = {".ts", ".tsx", ".js", ".mjs", ".cjs", ".kdl", ".rs", ".c", ".cc", ".cpp", ".h", ".hpp"}
        skip = {"node_modules", "target", "dist", "build", "vendor", ".git", "tests", "test", "__tests__", "fixtures", "bazel-out"}
        omp_files = []
        by_group = {"packages": 0, "crates": 0}
        for group in ("packages", "crates"):
            base = omp_root / group
            if not base.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(base):
                dirnames[:] = [d for d in dirnames if d not in skip]
                for fn in filenames:
                    p = Path(dirpath) / fn
                    if p.suffix in exts:
                        omp_files.append(p)
        omp_lines = sum(len(p.read_text(errors="ignore").splitlines()) for p in omp_files)
        for p in omp_files:
            group = "crates" if "crates" in p.parts else "packages"
            by_group[group] += len(p.read_text(errors="ignore").splitlines())
        result["omp"] = {
            "source_files": len(omp_files),
            "source_lines": omp_lines,
            "packages_lines": by_group["packages"],
            "crates_lines": by_group["crates"],
            "methodology": "packages/ + crates/ source files (.ts/.tsx/.js/.mjs/.cjs/.kdl/.rs/.c/.cc/.cpp/.h/.hpp), excluding node_modules/target/dist/build/vendor/tests/fixtures; Bloodpi .blood sources + debug_broker.py (benchmarks/docs excluded)",
        }
    return result


def parity_summary(repo_root: Path) -> dict:
    out = {}
    for name in ("BEHAVIORAL_PARITY_MATRIX.json", "CONFIGURATION_PARITY_MATRIX.json"):
        path = repo_root / "docs" / name
        if not path.exists():
            path = repo_root.parent / name
        if not path.exists():
            continue
        data = json.loads(path.read_text())
        caps = data.get("capabilities", [])
        if name.startswith("BEHAVIORAL"):
            status_key = "behavioral_status"
        else:
            status_key = "status"
        counts: dict[str, int] = {}
        for cap in caps:
            key = cap.get(status_key, "Unknown")
            counts[key] = counts.get(key, 0) + 1
        out[name.split("_")[0].lower()] = {
            "capabilities": len(caps),
            "status_counts": counts,
        }
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--omp-bin", default=os.environ.get("OMP_BIN", "omp"))
    parser.add_argument("--bloodpi-bin", default=str(REPO_ROOT / "bloodpi"))
    parser.add_argument("--omp-src", default=None)
    parser.add_argument("--startup-samples", type=int, default=15)
    parser.add_argument("--tool-samples", type=int, default=12)
    parser.add_argument("--agent-samples", type=int, default=8)
    parser.add_argument("--tui-samples", type=int, default=4)
    parser.add_argument("--write-json", type=Path, default=None)
    parser.add_argument("--quiet", action="store_true")
    args = parser.parse_args()

    omp_bin = Path(args.omp_bin)
    bloodpi_bin = Path(args.bloodpi_bin)
    if not omp_bin.exists():
        print(f"OMP binary not found: {omp_bin}", file=sys.stderr)
        return 2
    if not bloodpi_bin.exists():
        print(f"Bloodpi binary not found: {bloodpi_bin}", file=sys.stderr)
        return 2
    omp_real = Path(os.path.realpath(omp_bin))
    bloodpi_real = Path(os.path.realpath(bloodpi_bin))

    tmp = Path(tempfile.mkdtemp(prefix="bloodpi-bench-"))
    cwd = tmp / "cwd"
    cwd.mkdir()
    server = start_stub()
    port = server.port
    omp_agent = make_omp_agent_dir(tmp, port)
    bp_cfg = make_bloodpi_config(tmp, port)
    omp_env = make_omp_env(tmp, omp_agent)
    bp_env = make_bloodpi_env(tmp)
    omp_common = [
        str(omp_bin),
        "--no-session",
        "--no-extensions",
        "--no-skills",
        "--no-rules",
        "--no-context-files",
        "--no-lsp",
        "--no-pty",
        "--no-title",
        "--model",
        "stub/stub-model",
    ]
    bp_common = [str(bloodpi_bin), "agent", str(bp_cfg)]

    results: dict = {
        "environment": {
            "host": "linux x64",
            "omp_version": "unknown",
            "bloodpi_version": "unknown",
        },
        "benchmarks": {},
    }

    # Binary size
    results["benchmarks"]["binary_size"] = {
        "omp_bytes": omp_real.stat().st_size,
        "bloodpi_bytes": bloodpi_real.stat().st_size,
        "ratio": round(omp_real.stat().st_size / bloodpi_real.stat().st_size, 2),
    }

    # Startup --version
    startup = {"omp": [], "bloodpi": []}
    for _ in range(3):
        run_timed([str(omp_bin), "--version"], omp_env, cwd)
        run_timed([str(bloodpi_bin), "--version"], bp_env, cwd)
    for _ in range(args.startup_samples):
        rc, sec, rss, out, _ = run_timed([str(omp_bin), "--version"], omp_env, cwd)
        if rc != 0:
            raise RuntimeError(f"omp --version failed rc={rc}")
        if results["environment"]["omp_version"] == "unknown":
            results["environment"]["omp_version"] = out.strip()
        startup["omp"].append(sec * 1000)
        rc, sec, rss, out, _ = run_timed([str(bloodpi_bin), "--version"], bp_env, cwd)
        if rc != 0:
            raise RuntimeError(f"bloodpi --version failed rc={rc}")
        if results["environment"]["bloodpi_version"] == "unknown":
            results["environment"]["bloodpi_version"] = out.strip()
        startup["bloodpi"].append(sec * 1000)
    results["benchmarks"]["startup_version_ms"] = {
        k: summarize(v) for k, v in startup.items()
    }

    # Direct read tool (OMP read vs Bloodpi tool read)
    sample_file = tmp / "sample.txt"
    sample_file.write_text("\n".join(f"line {i:04d} " + "x" * 40 for i in range(2000)) + "\n")
    read_cmd_omp = [str(omp_bin), "read", str(sample_file)]
    read_cmd_bp = [str(bloodpi_bin), "tool", "read", json.dumps({"path": str(sample_file)})]
    read_times = {"omp": [], "bloodpi": []}
    read_rss = {"omp": [], "bloodpi": []}
    for _ in range(2):
        run_timed(read_cmd_omp, omp_env, cwd)
        run_timed(read_cmd_bp, bp_env, cwd)
    for _ in range(args.tool_samples):
        rc, sec, rss, out, err = run_timed(read_cmd_omp, omp_env, cwd)
        if rc != 0 or not out:
            raise RuntimeError(f"omp read failed rc={rc} err={err[:200]}")
        read_times["omp"].append(sec * 1000)
        read_rss["omp"].append(rss)
        rc, sec, rss, out, err = run_timed(read_cmd_bp, bp_env, cwd)
        if rc != 0 or not out:
            raise RuntimeError(f"bloodpi tool read failed rc={rc} err={err[:200]}")
        read_times["bloodpi"].append(sec * 1000)
        read_rss["bloodpi"].append(rss)
    results["benchmarks"]["read_tool_ms"] = {k: summarize(v) for k, v in read_times.items()}
    results["benchmarks"]["read_tool_rss_kib"] = {
        k: {"median": round(statistics.median(v), 0)} for k, v in read_rss.items()
    }

    # Headless agent text turn
    server.set_mode("text")
    omp_agent_cmd = omp_common + ["--print", "--mode", "text", "say hi"]
    bp_agent_cmd = bp_common + ["say hi"]
    text_times = {"omp": [], "bloodpi": []}
    text_rss = {"omp": [], "bloodpi": []}
    for _ in range(2):
        run_timed(omp_agent_cmd, omp_env, cwd)
        run_timed(bp_agent_cmd, bp_env, cwd)
    for _ in range(args.agent_samples):
        rc, sec, rss, out, err = run_timed(omp_agent_cmd, omp_env, cwd)
        if rc != 0 or "hello" not in out:
            raise RuntimeError(f"omp text turn failed rc={rc} out={out[:200]} err={err[:200]}")
        text_times["omp"].append(sec * 1000)
        text_rss["omp"].append(rss)
        rc, sec, rss, out, err = run_timed(bp_agent_cmd, bp_env, cwd)
        if rc != 0 or "hello" not in out:
            raise RuntimeError(f"bloodpi text turn failed rc={rc} out={out[:200]} err={err[:200]}")
        text_times["bloodpi"].append(sec * 1000)
        text_rss["bloodpi"].append(rss)
    results["benchmarks"]["agent_text_turn_ms"] = {k: summarize(v) for k, v in text_times.items()}
    results["benchmarks"]["agent_text_rss_kib"] = {
        k: {"median": round(statistics.median(v), 0)} for k, v in text_rss.items()
    }

    # Headless agent tool-call round trip (write tool + final answer)
    server.set_mode("tool")
    omp_tool_cmd = omp_common + ["--print", "--mode", "text", "write ok"]
    bp_tool_cmd = bp_common + ["write ok"]
    tool_times = {"omp": [], "bloodpi": []}
    tool_rss = {"omp": [], "bloodpi": []}
    for _ in range(2):
        run_timed(omp_tool_cmd, omp_env, cwd)
        run_timed(bp_tool_cmd, bp_env, cwd)
    for _ in range(args.agent_samples):
        out_file = cwd / "bench-out.txt"
        if out_file.exists():
            out_file.unlink()
        rc, sec, rss, out, err = run_timed(omp_tool_cmd, omp_env, cwd)
        if rc != 0 or "done" not in out or out_file.read_text() != "ok":
            raise RuntimeError(f"omp tool turn failed rc={rc} out={out[:200]} err={err[:200]}")
        tool_times["omp"].append(sec * 1000)
        tool_rss["omp"].append(rss)
        if out_file.exists():
            out_file.unlink()
        rc, sec, rss, out, err = run_timed(bp_tool_cmd, bp_env, cwd)
        if rc != 0 or "done" not in out or out_file.read_text() != "ok":
            raise RuntimeError(f"bloodpi tool turn failed rc={rc} out={out[:200]} err={err[:200]}")
        tool_times["bloodpi"].append(sec * 1000)
        tool_rss["bloodpi"].append(rss)
    results["benchmarks"]["agent_tool_turn_ms"] = {k: summarize(v) for k, v in tool_times.items()}
    results["benchmarks"]["agent_tool_rss_kib"] = {
        k: {"median": round(statistics.median(v), 0)} for k, v in tool_rss.items()
    }

    # TUI startup-to-composer latency in a real PTY
    tui_env_omp = dict(omp_env)
    tui_env_omp["TERM"] = "xterm-256color"
    tui_env_bp = dict(bp_env)
    tui_env_bp["TERM"] = "xterm-256color"
    omp_tui_cmd = omp_common
    bp_tui_cmd = [str(bloodpi_bin), "tui", str(bp_cfg)]
    tui_ready = {"omp": [], "bloodpi": []}
    tui_peak = {"omp": [], "bloodpi": []}
    for _ in range(1):
        measure_tui(omp_tui_cmd, tui_env_omp, cwd, b"Stub Model")
        measure_tui(bp_tui_cmd, tui_env_bp, cwd, b"Type a prompt below")
    for _ in range(args.tui_samples):
        _, ready, peak = measure_tui(omp_tui_cmd, tui_env_omp, cwd, b"Stub Model")
        if ready is None:
            raise RuntimeError("omp TUI did not reach composer")
        tui_ready["omp"].append(ready * 1000)
        if peak:
            tui_peak["omp"].append(peak)
        _, ready, peak = measure_tui(bp_tui_cmd, tui_env_bp, cwd, b"Type a prompt below")
        if ready is None:
            raise RuntimeError("bloodpi TUI did not reach composer")
        tui_ready["bloodpi"].append(ready * 1000)
        if peak:
            tui_peak["bloodpi"].append(peak)
    results["benchmarks"]["tui_composer_ms"] = {k: summarize(v) for k, v in tui_ready.items()}
    if tui_peak["omp"] and tui_peak["bloodpi"]:
        results["benchmarks"]["tui_peak_rss_kib"] = {
            k: {"median": round(statistics.median(v), 0)} for k, v in tui_peak.items()
        }

    # Source size and parity artifacts
    omp_src = Path(args.omp_src) if args.omp_src else None
    results["benchmarks"]["codebase"] = codebase_size(REPO_ROOT, omp_src)
    results["benchmarks"]["parity"] = parity_summary(REPO_ROOT)

    server.shutdown()
    server.server_close()

    if args.write_json:
        args.write_json.parent.mkdir(parents=True, exist_ok=True)
        args.write_json.write_text(json.dumps(results, indent=2, sort_keys=True) + "\n")
    if not args.quiet:
        print(json.dumps(results, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
