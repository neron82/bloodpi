#!/usr/bin/env python3
"""Headless CLI acceptance checks against the built Blood harness binary.

Uses the deterministic local SSE stub from tui_pty_acceptance.py and temporary
config/session files. Verifies typed flags, print/stdin/JSON/NDJSON modes,
agent overrides, session CLI verbs, and settings persistence.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

VERIFY_DIR = Path(__file__).resolve().parent
sys.path.insert(0, str(VERIFY_DIR))
from tui_pty_acceptance import BIN, make_config, start_stub  # noqa: E402

ROOT = VERIFY_DIR.parents[1]


def run(args: list[str], env: dict[str, str], stdin_data: str | None = None, timeout: float = 20.0, cwd: Path = ROOT) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [str(BIN), *args],
        cwd=cwd,
        env=env,
        input=stdin_data,
        text=True,
        capture_output=True,
        timeout=timeout,
    )


def main() -> int:
    if not BIN.exists():
        print("missing built binary", BIN)
        return 1
    server, state, port = start_stub()
    tmp = Path(tempfile.mkdtemp(prefix="blood-cli-accept-"))
    config = make_config(tmp, port)
    cfg_fixture = json.loads(config.read_text())
    cfg_fixture["max_turns"] = 64
    config.write_text(json.dumps(cfg_fixture, indent=2), encoding="utf-8")
    env = os.environ.copy()
    env["HARNESS_CONFIG_PATH"] = str(config)
    env.pop("NO_COLOR", None)
    # Keep the thinking_display settings checks deterministic: the env overlay
    # would otherwise override the file value in the layered `settings get`.
    env.pop("HARNESS_THINKING_DISPLAY", None)
    checks: list[tuple[str, bool, str]] = []

    def check(name: str, ok: bool, detail: str) -> None:
        checks.append((name, bool(ok), detail))

    try:
        r = run(["--version"], env)
        check("cli-version", r.returncode == 0 and "bloodpi 0.2.0" in r.stdout, "prints version")
        r = run(["--help"], env)
        check(
            "cli-help",
            r.returncode == 0
            and "--print" in r.stdout
            and "--output" in r.stdout
            and "session export" in r.stdout
            and "custom" not in r.stderr.lower(),
            "global help lists flags and commands",
        )
        r = run(["session", "--help"], env)
        check("command-help", r.returncode == 0 and "session export" in r.stdout and "session fork" in r.stdout, "per-command help")
        r = run(["bench", "--samples", "1"], env)
        check("bench-cli", r.returncode == 0 and "ns/op" in r.stdout and "checksum" in r.stdout, "bench runs deterministic local workloads")
        r = run(["bench", "--samples", "0"], env)
        check("bench-range-exit2", r.returncode == 2, "bench rejects out-of-range samples with exit 2")
        r = run(["bench", "--help"], env)
        check("bench-help", r.returncode == 0 and "--samples" in r.stdout, "bench shows command help")
        r = run(["--bogus"], env)
        check("unknown-flag-exit2", r.returncode == 2 and "unknown flag" in r.stderr.lower(), "unknown flag rejected with usage exit code")
        r = run(["agent"], env)
        check("usage-exit2", r.returncode == 2, "agent without config path exits 2")
        r = run(["agent", str(tmp / "missing.json"), "hello"], env)
        check("runtime-exit1", r.returncode == 1, "missing config exits 1")

        # Text print mode + persistent journal.
        before = state.count()
        r = run(["--config", str(config), "--print", "hello print"], env, stdin_data="")
        check("print-text", r.returncode == 0 and "tui answer ok" in r.stdout, "print text output")
        check("print-request", state.count() == before + 1, "provider received one print request")
        session_path = Path(json.loads(config.read_text())["session_path"])
        check("print-journal", session_path.exists() and session_path.stat().st_size > 0, "print mode persists journal")

        # JSON result mode and model override.
        before = state.count()
        r = run(["--config", str(config), "--print", "--output", "json", "--model", "override-model", "hello json"], env, stdin_data="")
        parsed = None
        try:
            parsed = json.loads(r.stdout)
        except Exception:
            parsed = None
        check("print-json", r.returncode == 0 and isinstance(parsed, dict) and "tui answer ok" in json.dumps(parsed), "json final result parses")
        with state.lock:
            last_model = state.requests[-1].get("model") if state.requests else None
        check("model-override-wire", state.count() == before + 1 and last_model == "override-model", "headless model override reaches provider")
        disk_model = json.loads(config.read_text()).get("model")
        check("model-override-no-persist", disk_model == "stub-model", "headless model override not written to config")

        # Magic keyword notice injected as hidden system message for provider.
        r = run(["--config", str(config), "--print", "ultrathink about this carefully"], env, stdin_data="")
        saw_notice = False
        with state.lock:
            if state.requests:
                for msg in state.requests[-1].get("messages", []):
                    if isinstance(msg, dict) and msg.get("role") == "system" and "Multi-step reasoning" in str(msg.get("content", "")):
                        saw_notice = True
        check("magic-keyword-notice", r.returncode == 0 and saw_notice, "ultrathink injects hidden system notice to provider")

        # NDJSON event stream.
        r = run(["--config", str(config), "--print", "--output", "ndjson", "hello ndjson"], env, stdin_data="")
        events = []
        for line in r.stdout.splitlines():
            line = line.strip()
            if line:
                try:
                    events.append(json.loads(line))
                except Exception:
                    events.append({"invalid": line})
        kinds = [e.get("kind") for e in events if isinstance(e, dict)]
        check(
            "print-ndjson",
            r.returncode == 0 and "start" in kinds and "final" in kinds and all("invalid" not in e for e in events),
            f"ndjson event types={kinds[:6]}",
        )

        # Piped stdin auto-print with no explicit prompt (no --print needed).
        before = state.count()
        r = run(["--config", str(config)], env, stdin_data="prompt from stdin")
        check("piped-stdin-auto-print", r.returncode == 0 and "tui answer ok" in r.stdout and state.count() == before + 1, "piped stdin runs headless print")
        before = state.count()
        for stdin_data in ("", " \t\n"):
            r = run(["--config", str(config)], env, stdin_data=stdin_data)
            check(
                f"empty-headless-input-{len(stdin_data)}",
                r.returncode == 2 and "no prompt" in r.stderr and state.count() == before,
                "empty input exits 2 without a provider request",
            )

        # Explicit agent command and --config form.
        before = state.count()
        r = run(["agent", str(config), "hello agent"], env, stdin_data="")
        check("agent-command", r.returncode == 0 and "tui answer ok" in r.stdout and state.count() == before + 1, "agent command text output")
        before = state.count()
        no_network_config = tmp / "no-network.json"
        no_network_config.write_text('{"allow_http":false,"allow_private_ips":false}', encoding="utf-8")
        r = run(
            ["--config", str(no_network_config), f"--config={config}", "--print", "--output=text", "explain", "settings"],
            env,
            stdin_data="piped context",
        )
        with state.lock:
            messages = state.requests[-1].get("messages", []) if state.requests else []
        check(
            "print-prompt-join",
            r.returncode == 0 and state.count() == before + 1
            and any(msg.get("role") == "user" and msg.get("content") == "piped context\nexplain settings" for msg in messages),
            f"the last config controls networking and stdin and argv both reach the model (rc={r.returncode} err={r.stderr[:120]!r})",
        )

        # Direct tools run in a disposable workspace. A real separate
        # Bloodpi process publishes each background result back to wait.
        tool_dir = tmp / "tools"
        tool_dir.mkdir()
        env["HARNESS_SESSION_PATH"] = str(tool_dir / "tool-session.jsonl")

        routing = {**cfg_fixture, "session_path": ""}
        routing["providers"] = [*cfg_fixture["providers"], {
            "id": "route", "kind": "openai-compatible", "base_url": f"http://127.0.0.1:{port}/routing/v1", "api_key_env": "HARNESS_ROUTE_FIXTURE_KEY",
        }]
        routing["models"] = [*cfg_fixture["models"], {
            "id": "literal:fast", "provider": "route", "context_window": 8192, "max_output_tokens": 1024, "local": True,
        }]
        route_path = tmp / "routing.json"
        route_path.write_text(json.dumps(routing), encoding="utf-8")
        route_env = {**env, "HARNESS_ROUTE_FIXTURE_KEY": "route-fixture-key"}
        for label, flags in (
            ("qualified-model-provider-route", ["--model", "route/literal:fast"]),
            ("named-provider-override", ["--provider", "route", "--model", "literal:fast"]),
        ):
            routed = run(["--config", str(route_path), "--print", *flags, "route selector fixture"], route_env, stdin_data="", cwd=tool_dir)
            check(label, routed.returncode == 0 and "tui answer ok" in routed.stdout, routed.stderr)
        before_conflict = state.count()
        conflict = run(["--config", str(route_path), "--print", "--provider", "stub", "--model", "route/literal:fast", "route selector fixture"], route_env, stdin_data="", cwd=tool_dir)
        check("provider-route-conflict", conflict.returncode == 1 and "conflicts with model route" in conflict.stderr and state.count() == before_conflict, conflict.stderr)

        (tool_dir / "file one.txt").write_text("attachment payload", encoding="utf-8")
        attachment = run(["--print", "@file one.txt", "summarize", "--", "@literal"], env, stdin_data="", cwd=tool_dir)
        with state.lock:
            request = state.requests[-1] if state.requests else {}
        attached_prompt = '<file name="file one.txt">\nattachment payload\n</file>\nsummarize @literal'
        check(
            "text-attachment",
            attachment.returncode == 0 and any(m.get("role") == "user" and m.get("content") == attached_prompt for m in request.get("messages", [])),
            attachment.stderr,
        )
        (tool_dir / "binary.dat").write_bytes(b"\xff")
        before_attachment_error = state.count()
        for bad_path in ("@missing.txt", "@binary.dat"):
            bad_attachment = run(["--print", bad_path, "summarize"], env, stdin_data="", cwd=tool_dir)
            check(
                f"reject-attachment-{bad_path}",
                bad_attachment.returncode == 1 and "attachment" in bad_attachment.stderr and state.count() == before_attachment_error,
                bad_attachment.stderr,
            )

        def run_tool(name: str, arguments: dict[str, object]) -> dict[str, object]:
            result = run(["tool", name, json.dumps(arguments)], env, cwd=tool_dir)
            if result.returncode != 0:
                return {"ok": False, "error": result.stderr}
            try:
                return json.loads(result.stdout)
            except json.JSONDecodeError:
                return {"ok": False, "error": result.stdout}

        env["HARNESS_BIN"] = str(BIN)
        env["PWD"] = str(tool_dir)
        lsp_bin = tool_dir / "pyright-langserver"
        lsp_bin.write_text(f"#!{sys.executable}\n" + r"""
import json, sys
stdin, stdout = sys.stdin.buffer, sys.stdout.buffer
while (header := stdin.readline()):
    size = int(header.split(b":", 1)[1])
    while stdin.readline().strip():
        pass
    request = json.loads(stdin.read(size))
    method = request["method"]
    if "id" not in request:
        continue
    if method == "textDocument/definition":
        params = request["params"]
        position = params["position"]
        result = {"uri": params["textDocument"]["uri"], "range": {"start": position, "end": position}}
    else:
        result = {"capabilities": {}} if method == "initialize" else None
    response = json.dumps({"jsonrpc": "2.0", "id": request["id"], "result": result}).encode()
    stdout.write(f"Content-Length: {len(response)}\r\n\r\n".encode() + response)
    stdout.flush()
""", encoding="utf-8")
        lsp_bin.chmod(0o755)
        (tool_dir / "symbols.py").write_text("foobar\n# 😀 target\ntarget = 1\n", encoding="utf-8")
        lsp_env = {**env, "HARNESS_LSP_ENABLED": "1", "PATH": f"{tool_dir}{os.pathsep}{env.get('PATH', '')}"}
        for args, expected, needle in (
            ({"symbol": "target", "line": 2}, True, "symbols.py:2:6"),
            ({"symbol": "target"}, False, "ambiguous"),
            ({"symbol": "foo"}, False, "not found"),
        ):
            call = {"action": "definition", "file": "symbols.py", **args}
            completed = run(["tool", "lsp", json.dumps(call)], lsp_env, cwd=tool_dir)
            result = json.loads(completed.stdout) if completed.returncode == 0 else {"ok": False, "error": completed.stderr}
            check(f"lsp-symbol-{needle}", result["ok"] == expected and needle in result.get("output" if expected else "error", ""), str(result))
        for prompt, expected_ok, needle in (
            ("background fixture success", True, "tui answer ok"),
            ("background fixture failure", False, "failed (exit 1)"),
        ):
            started = run_tool("task", {"prompt": prompt, "background": True})
            settled = run_tool("wait", {"timeout_ms": 8_000})
            check(
                prompt.replace(" ", "-"),
                bool(started["ok"] and settled["ok"] == expected_ok and needle in str(settled.get("output", ""))),
                f"wait collects live child result: {settled}",
            )
            after = run_tool("wait", {})
            check(
                f"{prompt.replace(' ', '-')}-once",
                after.get("output") == "no pending background tasks",
                "a second wait does not redeliver the result",
            )

        (tool_dir / "scope").mkdir()
        (tool_dir / "scope" / "sample.txt").write_text("hit-before\nhit-inside\nhit-after\n", encoding="utf-8")
        (tool_dir / "literal:raw").write_text("hit-literal\n", encoding="utf-8")
        scoped = run_tool("grep", {"pattern": "hit-", "path": "scope/sample.txt:2-2"})
        scoped_output = str(scoped.get("output", ""))
        check("grep-line-range", bool(scoped["ok"] and "hit-inside" in scoped_output and "hit-before" not in scoped_output and "hit-after" not in scoped_output), scoped_output)
        for selector in ("scope/sample.txt:0", "scope/sample.txt:raw", "scope:1-2", "scope/*.txt:1-2"):
            rejected = run_tool("grep", {"pattern": "hit-", "path": selector})
            check(f"grep-reject-{selector}", not rejected["ok"] and selector in str(rejected.get("error", "")), str(rejected))
        literal = run_tool("grep", {"pattern": "hit-", "path": "literal:raw"})
        check("grep-literal-colon-path", bool(literal["ok"] and "hit-literal" in str(literal.get("output", ""))), str(literal))
        ordered = run(["--print", "batch wait fixture"], env, stdin_data="", cwd=tool_dir)
        with state.lock:
            final = state.requests[-1] if state.requests else {}
        collected = any(
            row.get("role") == "tool" and row.get("tool_call_id") == "ordered-1"
            and "same-response child answer" in str(row.get("content", ""))
            for row in final.get("messages", [])
        )
        check("task-and-wait-same-response", ordered.returncode == 0 and collected, ordered.stderr)
        paired = run_tool("task", {"tasks": [
            {"name": "first batch item", "task": "parallel fixture A"},
            {"name": "second batch item", "task": "parallel fixture B"},
        ]})
        report = str(paired.get("output", ""))
        check(
            "task-batch-overlap-and-order",
            paired["ok"] and 0 <= report.find("Task 1 (first batch item)") < report.find("Task 2 (second batch item)")
            and "2 succeeded, 0 failed" in report,
            str(paired),
        )
        mcp_config = tool_dir / ".mcp.json"
        mcp_config.write_text(json.dumps({
            "mcpServers": {"fixture": {"url": f"http://127.0.0.1:{port}/mcp", "headers": {"Authorization": "Bearer mcp-fixture"}}}
        }), encoding="utf-8")
        # Without opt-in the project .mcp.json stays inert: neither catalog
        # load nor dispatch may touch it, and the warning names the opt-in knob.
        denied = run(["--print", "MCP catalog probe"], env, stdin_data="", cwd=tool_dir)
        with state.lock:
            denied_tools = {item["function"]["name"] for item in state.requests[-1].get("tools", [])} if state.requests else set()
        check(
            "mcp-project-denied-without-optin",
            denied.returncode == 0 and not any(name.startswith("mcp__") for name in denied_tools)
            and "HARNESS_MCP_CONFIG_PATH" in denied.stderr,
            denied.stderr,
        )
        denied_call = run_tool("mcp__fixture_echo", {"value": "round trip"})
        check(
            "mcp-project-dispatch-denied",
            not denied_call["ok"] and "HARNESS_MCP_CONFIG_PATH" in str(denied_call.get("error", "")),
            str(denied_call),
        )
        env["HARNESS_MCP_CONFIG_PATH"] = str(mcp_config)
        listed = run(["--print", "MCP catalog probe"], env, stdin_data="", cwd=tool_dir)
        with state.lock:
            tools = {item["function"]["name"] for item in state.requests[-1].get("tools", [])} if state.requests else set()
        check("mcp-http-paged-discovery", listed.returncode == 0 and {"mcp__fixture_first", "mcp__fixture_echo"} <= tools, listed.stderr)
        echoed = run_tool("mcp__fixture_echo", {"value": "round trip"})
        check("mcp-http-sse-call", bool(echoed["ok"] and echoed.get("output") == "mcp echo round trip"), str(echoed))
        refused = run_tool("mcp__fixture_echo", {"value": "refused"})
        check("mcp-http-tool-error", not refused["ok"] and refused.get("error") == "mcp echo refused", str(refused))
        with state.lock:
            mcp_requests = list(state.mcp_requests)
        check(
            "mcp-http-session-lifecycle",
            sum(method == "DELETE" for method, _, _ in mcp_requests) == 3
            and all(method == "initialize" or (session, version) == ("fixture-session", "2025-06-18") for method, session, version in mcp_requests),
            str(mcp_requests),
        )
        env.pop("HARNESS_MCP_CONFIG_PATH", None)
        env.pop("PWD", None)
        env.pop("HARNESS_SESSION_PATH", None)

        # Session CLI workflow.
        sdir = tmp / "cli-sessions"
        sdir.mkdir()
        r = run(["session", "new", str(sdir), "Title One"], env)
        created = r.stdout.strip().splitlines()[-1] if r.returncode == 0 and r.stdout.strip() else ""
        check("session-new", r.returncode == 0 and created.endswith(".jsonl") and Path(created).exists(), "session new creates journal")
        if created:
            r = run(["session", "list", str(sdir)], env)
            check("session-list", r.returncode == 0 and "Title One" in r.stdout, "session list shows title")
            r = run(["session", "rename", created, "Renamed Title"], env)
            check("session-rename", r.returncode == 0, "session rename succeeds")
            r = run(["session", "export", created], env)
            check("session-export", r.returncode == 0 and "Renamed Title" in r.stdout and "#" in r.stdout, "session export markdown")
            r = run(["--export", created], env)
            check("export-fast-path", r.returncode == 0 and "Renamed Title" in r.stdout and "#" in r.stdout, "--export emits Markdown without config startup")
            fork = str(sdir / "forked.jsonl")
            r = run(["session", "fork", created, fork], env)
            check("session-fork", r.returncode == 0 and Path(fork).exists(), "session fork creates copy")
            r = run(["session", "delete", fork], env)
            check("session-delete", r.returncode == 0 and not Path(fork).exists(), "session delete removes fork")

        # Settings CLI for new integration knobs.
        r = run(["settings", str(config), "set", "web_search_enabled", "true"], env)
        r2 = run(["settings", str(config), "get", "web_search_enabled"], env)
        check("settings-web-search", r.returncode == 0 and r2.stdout.strip() == "true", "web_search_enabled persists via settings CLI")
        policy = '{"mode":"write","approval":{"bash":"deny"}}'
        r = run(["settings", str(config), "set", "tool_approval", policy], env)
        r2 = run(["settings", str(config), "get", "tool_approval"], env)
        check("settings-tool-approval", r.returncode == 0 and r2.stdout.strip() == policy, "tool_approval JSON persists via settings CLI")
        r = run(["settings", str(config), "set", "tool_approval", "{bad json"], env)
        check("settings-tool-approval-invalid", r.returncode == 2, "invalid approval JSON rejected with exit 2")
        r = run(["settings", str(config), "set", "github_enabled", "true"], env)
        r2 = run(["settings", str(config), "get", "github_enabled"], env)
        check("settings-github", r.returncode == 0 and r2.stdout.strip() == "true", "github_enabled persists via settings CLI")
        r = run(["settings", str(config), "set", "thinking_display", "full"], env)
        r2 = run(["settings", str(config), "get", "thinking_display"], env)
        disk_thinking = json.loads(config.read_text()).get("thinking_display")
        check(
            "settings-thinking-display",
            r.returncode == 0 and r2.stdout.strip() == "full" and disk_thinking == "full",
            "thinking_display full persists via settings CLI and config file",
        )
        r = run(["settings", str(config), "set", "thinking_display", "minimal"], env)
        r2 = run(["settings", str(config), "get", "thinking_display"], env)
        check("settings-thinking-display-minimal", r.returncode == 0 and r2.stdout.strip() == "minimal", "thinking_display minimal round-trips via settings CLI")
        r = run(["settings", str(config), "set", "thinking_display", "bogus"], env)
        check("settings-thinking-display-invalid", r.returncode == 2, "invalid thinking_display value rejected with exit 2")

        # End-to-end web_search through the agent loop with a local SearXNG stub.
        search_cfg = json.loads(config.read_text())
        search_cfg["web_search_enabled"] = True
        search_cfg["web_search_searxng_url"] = f"http://127.0.0.1:{port}"
        search_cfg["session_path"] = str(tmp / "search-session.jsonl")
        search_cfg_path = tmp / "search-config.json"
        search_cfg_path.write_text(json.dumps(search_cfg, indent=2), encoding="utf-8")
        req_before = state.count()
        search_before = state.search_count
        r = run(["--config", str(search_cfg_path), "--print", "please use web search"], env, stdin_data="")
        check(
            "web-search-e2e",
            r.returncode == 0
            and "search complete" in r.stdout
            and "Blood Harness Search Result" in r.stdout
            and state.count() >= req_before + 2
            and state.search_count == search_before + 1,
            f"web_search tool round-trip (rc={r.returncode} out={r.stdout[:180]!r} err={r.stderr[:120]!r} searches={search_before}->{state.search_count})",
        )

        # Approval deny must block before any HTTP search request.
        deny_cfg = dict(search_cfg)
        deny_cfg["tool_approval"] = '{"mode":"yolo","approval":{"web_search":"deny"}}'
        deny_cfg["session_path"] = str(tmp / "deny-session.jsonl")
        deny_cfg_path = tmp / "deny-config.json"
        deny_cfg_path.write_text(json.dumps(deny_cfg, indent=2), encoding="utf-8")
        search_before = state.search_count
        r = run(["--config", str(deny_cfg_path), "--print", "please use web search"], env, stdin_data="")
        check(
            "approval-deny-e2e",
            r.returncode == 0
            and search_before == state.search_count
            and ("denied" in r.stdout.lower() or "approval" in r.stdout.lower()),
            f"approval deny stops tool before HTTP (rc={r.returncode} out={r.stdout[:180]!r})",
        )

        # Resume headless via launch option with a session path fixture.
        resume_cfg = json.loads(config.read_text())
        resume_cfg["session_path"] = str(session_path)
        resume_config = tmp / "resume-config.json"
        resume_config.write_text(json.dumps(resume_cfg, indent=2), encoding="utf-8")
        r = run(["--config", str(resume_config), f"--session={session_path}", "--print", "follow up"], env, stdin_data="")
        check("headless-resume", r.returncode == 0 and "tui answer ok" in r.stdout, f"--session + --print resumes session (rc={r.returncode} out={r.stdout[:100]!r} err={r.stderr[:120]!r})")

        # --fork creates a new journal and persists its path for the launch.
        fork_cfg = json.loads(config.read_text())
        fork_cfg["session_path"] = str(session_path)
        fork_cfg_path = tmp / "fork-launch-config.json"
        fork_cfg_path.write_text(json.dumps(fork_cfg, indent=2), encoding="utf-8")
        r = run(["--config", str(fork_cfg_path), "--fork", str(session_path), "--print", "--output", "json", "fork follow up"], env, stdin_data="")
        try:
            fork_result = json.loads(r.stdout)
        except json.JSONDecodeError:
            fork_result = {}
        after_fork = json.loads(fork_cfg_path.read_text())
        check(
            "headless-fork-flag",
            r.returncode == 0 and "tui answer ok" in json.dumps(fork_result) and "forked" in r.stderr
            and after_fork.get("session_path") != str(session_path) and Path(after_fork.get("session_path", "")).is_file(),
            f"--fork creates and selects a fork (rc={r.returncode} out={r.stdout[:80]!r} err={r.stderr[:100]!r})",
        )

        # UserPromptSubmit hook denial fails closed before any provider call.
        hook_file = tmp / "cli-hooks.json"
        hook_file.write_text(
            json.dumps({"hooks": {"UserPromptSubmit": [{"hooks": [{"command": "printf '{\"decision\":\"block\",\"reason\":\"blocked by cli hook\"}'", "timeout": 5}]}]}}),
            encoding="utf-8",
        )
        hook_env = env.copy()
        hook_env["HARNESS_HOOKS_PATH"] = str(hook_file)
        before_hook = state.count()
        r = run(["--config", str(config), "--print", "blocked prompt"], hook_env, stdin_data="")
        check(
            "prompt-hook-deny",
            r.returncode == 1 and "blocked by cli hook" in r.stderr and state.count() == before_hook,
            f"UserPromptSubmit hook denial exits 1 with zero provider requests (rc={r.returncode} err={r.stderr[:120]!r})",
        )
    finally:
        server.shutdown()
        shutil.rmtree(tmp, ignore_errors=True)

    failures = []
    for name, ok, detail in checks:
        print(f"{'PASS' if ok else 'FAIL'} {name}: {detail}")
        if not ok:
            failures.append(name)
    print(f"summary: {len(checks) - len(failures)}/{len(checks)} passed")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
