#!/usr/bin/env python3
"""Persistent DAP broker for the Blood debug tool.

The Blood harness has no long-lived in-process daemon between tool calls, so this
small stdlib-only broker owns the debug adapter process across calls. Requests
and responses are exchanged through atomic JSON files in a project state
directory:

    req-<id>.json   Blood writes one action request
    resp-<id>.json  broker writes the formatted result
    broker.pid      running broker pid
    adapter-<id>.log captured adapter stderr

Protocol support covers the OMP debug action surface: launch, attach, source /
function / instruction / data breakpoints, continue and stepping, pause,
evaluate, stack/threads/scopes/variables, disassemble, memory reads/writes,
modules, loaded sources, custom DAP requests, output, terminate and sessions.
Adapters are resolved from PATH using the same defaults as OMP (gdb, lldb-dap,
debugpy, js-debug-adapter, netcoredbg, php-debug-adapter, bash-debug-adapter);
socket-only adapters (dlv, rdbg) report an explicit unsupported-transport error
instead of pretending to work.
"""

import base64
import json
import os
import select
import shutil
import signal
import subprocess
import sys
import time
import traceback

VERSION = "1"
DEFAULT_TIMEOUT = 30.0
MIN_TIMEOUT = 5.0
MAX_TIMEOUT = 300.0
CAPTURE_TIMEOUT = 5.0
IDLE_POLL = 0.02


class DapError(Exception):
    pass


def adapter_table():
    return {
        "gdb": {
            "command": ["gdb", "-q", "-i", "dap"],
            "languages": ["c", "cpp", "rust"],
            "file_types": [".c", ".cc", ".cpp", ".cxx", ".h", ".hh", ".hpp", ".hxx", ".rs"],
            "launch_defaults": {
                "request": "launch",
                "stopOnEntry": True,
                "stopAtBeginningOfMainSubprogram": True,
            },
            "attach_defaults": {"request": "attach"},
        },
        "lldb-dap": {
            "command": ["lldb-dap"],
            "languages": ["c", "cpp", "objc", "swift", "rust", "zig"],
            "file_types": [".c", ".cc", ".cpp", ".cxx", ".m", ".mm", ".swift", ".rs", ".zig"],
            "launch_defaults": {"request": "launch", "stopOnEntry": True},
            "attach_defaults": {"request": "attach"},
        },
        "debugpy": {
            "command": None,
            "languages": ["python"],
            "file_types": [".py"],
            "launch_defaults": {
                "request": "launch",
                "justMyCode": False,
                "stopOnEntry": True,
            },
            "attach_defaults": {"request": "attach", "justMyCode": False},
        },
        "js-debug-adapter": {
            "command": ["js-debug-adapter"],
            "languages": ["javascript", "typescript"],
            "file_types": [".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"],
            "launch_defaults": {"request": "launch", "stopOnEntry": True},
            "attach_defaults": {"request": "attach"},
        },
        "netcoredbg": {
            "command": ["netcoredbg", "--interpreter=vscode"],
            "languages": ["csharp", "fsharp"],
            "file_types": [".cs", ".csx", ".fs", ".fsx"],
            "launch_defaults": {"request": "launch", "stopAtEntry": True},
            "attach_defaults": {"request": "attach"},
        },
        "php-debug-adapter": {
            "command": ["php-debug-adapter"],
            "languages": ["php"],
            "file_types": [".php", ".phtml"],
            "launch_defaults": {"request": "launch", "stopOnEntry": True},
            "attach_defaults": {"request": "attach"},
        },
        "bash-debug-adapter": {
            "command": ["bash-debug-adapter"],
            "languages": ["bash", "shell"],
            "file_types": [".sh", ".bash"],
            "launch_defaults": {"request": "launch", "stopOnEntry": True},
            "attach_defaults": {"request": "attach"},
        },
        "dlv": {
            "command": ["dlv", "dap"],
            "languages": ["go"],
            "file_types": [".go"],
            "socket": True,
        },
        "rdbg": {
            "command": ["rdbg", "--open", "--command", "--"],
            "languages": ["ruby"],
            "file_types": [".rb", ".rake", ".gemspec"],
            "socket": True,
        },
    }


ADAPTER_UNAVAILABLE_MESSAGES = {
    "debugpy": "adapter 'debugpy' is not available: python not found in PATH",
    "dlv": "adapter 'dlv' is not available: install with 'go install github.com/go-delve/delve/cmd/dlv@latest'",
    "rdbg": "adapter 'rdbg' is not available: install with 'gem install debug'",
    "js-debug-adapter": "adapter 'js-debug-adapter' is not available: download it from https://github.com/microsoft/vscode-js-debug",
}


def clamp_timeout(value):
    if value is None:
        return DEFAULT_TIMEOUT
    try:
        number = float(value)
    except (TypeError, ValueError):
        return DEFAULT_TIMEOUT
    if number != number:  # NaN
        return DEFAULT_TIMEOUT
    return max(MIN_TIMEOUT, min(MAX_TIMEOUT, number))


def resolve_command(name, spec):
    if name == "debugpy":
        python = shutil.which("python3") or shutil.which("python")
        if not python:
            return None
        return [python, "-m", "debugpy.adapter"]
    command = spec.get("command")
    if not command:
        return None
    resolved = shutil.which(command[0])
    if not resolved:
        return None
    return [resolved] + list(command[1:])


def available_adapters():
    found = []
    for name, spec in adapter_table().items():
        if spec.get("socket"):
            continue
        if resolve_command(name, spec) is not None:
            found.append(name)
    return found


def adapter_unavailable(name, spec):
    if name in ADAPTER_UNAVAILABLE_MESSAGES:
        return ADAPTER_UNAVAILABLE_MESSAGES[name]
    command = spec.get("command")
    display = command[0] if command else name
    return f"adapter '{name}' is not available: configured command '{display}' did not resolve"


def select_adapter(params, program, base_cwd):
    adapters = adapter_table()
    requested = params.get("adapter")
    if isinstance(requested, str) and requested.strip():
        name = requested.strip()
        spec = adapters.get(name)
        if not spec:
            raise DapError(f"adapter '{name}' is not available. Installed adapters: {', '.join(available_adapters()) or 'none'}")
        if spec.get("socket"):
            raise DapError(
                f"adapter '{name}' uses socket transport and is not supported by the Blood debug broker; "
                "install/use gdb, lldb-dap, or debugpy"
            )
        cmd = resolve_command(name, spec)
        if not cmd:
            raise DapError(adapter_unavailable(name, spec))
        return name, spec, cmd
    ext = os.path.splitext(program or "")[1].lower()
    preferred = []
    if ext == ".py":
        preferred = ["debugpy", "gdb"]
    elif ext in (".js", ".jsx", ".ts", ".tsx", ".mjs", ".cjs"):
        preferred = ["js-debug-adapter"]
    elif ext in (".cs", ".csx", ".fs", ".fsx"):
        preferred = ["netcoredbg"]
    elif ext in (".php", ".phtml"):
        preferred = ["php-debug-adapter"]
    elif ext in (".sh", ".bash"):
        preferred = ["bash-debug-adapter"]
    elif ext in (".c", ".cc", ".cpp", ".cxx", ".rs", ".h", ".hpp", ".hxx", ".m", ".mm", ".swift", ".zig"):
        preferred = ["gdb", "lldb-dap"]
    else:
        preferred = ["gdb", "lldb-dap", "debugpy"]
    for name in preferred:
        spec = adapters.get(name)
        if not spec or spec.get("socket"):
            continue
        cmd = resolve_command(name, spec)
        if cmd:
            return name, spec, cmd
    installed = available_adapters()
    if not installed:
        raise DapError("No debugger adapter available. Installed adapters: none")
    name = installed[0]
    return name, adapters[name], resolve_command(name, adapters[name])


class DapClient:
    def __init__(self, proc, session, log_path):
        self.proc = proc
        self.session = session
        self.seq = 0
        self.buffer = b""
        self.responses = {}
        self.events = []
        self.log_path = log_path
        self.fd = proc.stdout.fileno()
        self.closed = False

    def send_request(self, command, arguments=None):
        if self.closed:
            raise DapError("debug adapter is not running")
        self.seq += 1
        seq = self.seq
        message = {"seq": seq, "type": "request", "command": command}
        if arguments is not None:
            message["arguments"] = arguments
        self._write(message)
        return seq

    def send_response(self, request, success, body=None, message=None):
        self.seq += 1
        response = {
            "seq": self.seq,
            "type": "response",
            "request_seq": request.get("seq"),
            "command": request.get("command", ""),
            "success": success,
        }
        if body is not None:
            response["body"] = body
        if message is not None:
            response["message"] = message
        self._write(response)

    def _write(self, message):
        payload = json.dumps(message, separators=(",", ":")).encode("utf-8")
        frame = f"Content-Length: {len(payload)}\r\n\r\n".encode("ascii") + payload
        try:
            self.proc.stdin.write(frame)
            self.proc.stdin.flush()
        except (BrokenPipeError, OSError) as exc:
            self.closed = True
            raise DapError(f"debug adapter connection closed: {exc}")

    def _parse_frame(self):
        marker = self.buffer.find(b"\r\n\r\n")
        if marker < 0:
            return None
        header = self.buffer[:marker].decode("ascii", "replace")
        length = None
        for line in header.split("\r\n"):
            if line.lower().startswith("content-length:"):
                try:
                    length = int(line.split(":", 1)[1].strip())
                except ValueError:
                    raise DapError("debug adapter sent an invalid Content-Length")
        if length is None:
            raise DapError("debug adapter frame has no Content-Length")
        start = marker + 4
        if len(self.buffer) < start + length:
            return None
        body = self.buffer[start : start + length]
        self.buffer = self.buffer[start + length :]
        try:
            return json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise DapError(f"debug adapter sent malformed JSON: {exc}")

    def _read_once(self, timeout):
        if self.closed:
            raise DapError("debug adapter is not running")
        ready, _, _ = select.select([self.fd], [], [], max(0.0, timeout))
        if not ready:
            return False
        try:
            chunk = os.read(self.fd, 65536)
        except OSError as exc:
            self.closed = True
            raise DapError(f"debug adapter read failed: {exc}")
        if not chunk:
            self.closed = True
            self.session.on_adapter_closed()
            raise DapError("debug adapter closed the connection")
        self.buffer += chunk
        return True

    def dispatch(self, message):
        if not isinstance(message, dict):
            return
        kind = message.get("type")
        if kind == "response":
            self.responses[message.get("request_seq")] = message
        elif kind == "event":
            self.events.append(message)
            self.session.on_event(message)
        elif kind == "request":
            # Reverse requests such as runInTerminal are not supported in the
            # file-brokered local harness; respond honestly so adapters do not
            # stall waiting for an answer.
            self.send_response(message, False, message="Blood debug broker does not support reverse DAP requests")

    def pump_one(self, timeout):
        frame = self._parse_frame()
        if frame is not None:
            self.dispatch(frame)
            return True
        if not self._read_once(timeout):
            return False
        while True:
            frame = self._parse_frame()
            if frame is None:
                break
            self.dispatch(frame)
        return True

    def poll_available(self):
        if self.closed:
            return False
        drained = False
        while True:
            frame = self._parse_frame()
            if frame is not None:
                self.dispatch(frame)
                drained = True
                continue
            try:
                ready, _, _ = select.select([self.fd], [], [], 0)
            except (OSError, ValueError):
                self.closed = True
                self.session.on_adapter_closed()
                return drained
            if not ready:
                break
            try:
                chunk = os.read(self.fd, 65536)
            except OSError:
                self.closed = True
                self.session.on_adapter_closed()
                break
            if not chunk:
                self.closed = True
                self.session.on_adapter_closed()
                break
            self.buffer += chunk
            frame = self._parse_frame()
            if frame is not None:
                self.dispatch(frame)
                drained = True
        return drained

    def wait_response(self, seq, deadline):
        while True:
            if seq in self.responses:
                response = self.responses.pop(seq)
                if not response.get("success", False):
                    raise DapError(response.get("message") or f"DAP request failed: {response.get('command')}")
                return response.get("body") or {}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("DAP request timed out")
            try:
                self.pump_one(min(0.1, remaining))
            except DapError:
                if seq in self.responses:
                    continue
                raise

    def wait_event(self, name, deadline):
        start = 0
        while start < len(self.events):
            if self.events[start].get("event") == name:
                return self.events.pop(start)
            start += 1
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return None
            try:
                self.pump_one(min(0.1, remaining))
            except DapError:
                return None
            start = 0
            while start < len(self.events):
                if self.events[start].get("event") == name:
                    return self.events.pop(start)
                start += 1

    def take_event_since(self, start_index, names):
        for i in range(start_index, len(self.events)):
            if self.events[i].get("event") in names:
                event = self.events[i]
                del self.events[i]
                return event
        return None


def source_of(frame):
    source = frame.get("source") if isinstance(frame, dict) else None
    if not isinstance(source, dict):
        return None
    return {"path": source.get("path"), "name": source.get("name")}


class DebugSession:
    def __init__(self, sid, adapter_name, cwd, program, log_path, proc, cmd):
        self.id = sid
        self.adapter = adapter_name
        self.cwd = cwd
        self.program = program
        self.log_path = log_path
        self.proc = proc
        self.cmd = cmd
        self.client = DapClient(proc, self, log_path)
        self.capabilities = {}
        self.status = "launching"
        self.stop = {}
        self.stop_reason = None
        self.exit_code = None
        self.needs_configuration_done = False
        self.initialized_seen = False
        self.configuration_done_sent = False
        self.output_chunks = []
        self.breakpoints = {}
        self.function_breakpoints = []
        self.instruction_breakpoints = []
        self.data_breakpoints = []
        self.last_stack_frames = []

    def on_event(self, message):
        event = message.get("event")
        body = message.get("body") or {}
        if event == "initialized":
            self.initialized_seen = True
        elif event == "stopped":
            self.status = "stopped"
            self.stop = {
                "threadId": body.get("threadId"),
                "reason": body.get("reason"),
                "description": body.get("description"),
                "text": body.get("text"),
            }
            self.stop_reason = body.get("reason")
            self.last_stack_frames = []
        elif event == "continued":
            self.status = "running"
            self.stop = {}
            self.stop_reason = None
        elif event == "exited":
            if isinstance(body.get("exitCode"), int):
                self.exit_code = body.get("exitCode")
        elif event == "terminated":
            self.status = "terminated"
            self.stop = {}
        elif event == "output":
            category = body.get("category")
            text = body.get("output")
            if isinstance(text, str) and category != "telemetry":
                self.output_chunks.append(text)

    def on_adapter_closed(self):
        if self.status not in ("terminated", "exited"):
            self.status = "terminated"

    def summary(self):
        stop = self.stop or {}
        source = stop.get("source") or {}
        return {
            "id": self.id,
            "adapter": self.adapter,
            "status": self.status,
            "cwd": self.cwd,
            "program": self.program,
            "stopReason": self.stop_reason,
            "frameName": stop.get("frameName"),
            "instructionPointerReference": stop.get("instructionPointerReference"),
            "source": {"path": source.get("path")} if source.get("path") else None,
            "line": stop.get("line"),
            "column": stop.get("column"),
            "needsConfigurationDone": self.needs_configuration_done and not self.configuration_done_sent,
            "exitCode": self.exit_code,
        }

    def request(self, command, arguments, timeout):
        seq = self.client.send_request(command, arguments)
        return self.client.wait_response(seq, time.monotonic() + timeout)

    def poll(self):
        if self.proc.poll() is not None:
            if self.status not in ("terminated", "exited"):
                self.status = "terminated"
            self.client.closed = True
            return
        try:
            self.client.poll_available()
        except Exception:
            self.status = "terminated"

    def dispose(self):
        try:
            if self.proc.poll() is None:
                if self.capabilities.get("supportsTerminateRequest") and self.status not in ("terminated", "exited"):
                    try:
                        seq = self.client.send_request("terminate", {})
                        self.client.wait_response(seq, time.monotonic() + 1.0)
                    except Exception:
                        pass
                try:
                    seq = self.client.send_request("disconnect", {"terminateDebuggee": True})
                    self.client.wait_response(seq, time.monotonic() + 0.5)
                except Exception:
                    pass
                try:
                    os.killpg(os.getpgid(self.proc.pid), signal.SIGTERM)
                except Exception:
                    try:
                        self.proc.terminate()
                    except Exception:
                        pass
                try:
                    self.proc.wait(timeout=1.0)
                except Exception:
                    try:
                        os.killpg(os.getpgid(self.proc.pid), signal.SIGKILL)
                    except Exception:
                        try:
                            self.proc.kill()
                        except Exception:
                            pass
        finally:
            try:
                self.proc.stdin.close()
            except Exception:
                pass
            try:
                self.proc.stdout.close()
            except Exception:
                pass
            self.client.closed = True


def format_location(summary):
    source = summary.get("source")
    if not source or not source.get("path") or summary.get("line") is None:
        return None
    column = summary.get("column")
    if column is not None:
        return f"{source['path']}:{summary['line']}:{column}"
    return f"{source['path']}:{summary['line']}"


def format_snapshot(summary):
    lines = [
        f"Session {summary['id']}",
        f"Adapter: {summary['adapter']}",
        f"Status: {summary['status']}",
        f"CWD: {summary['cwd']}",
    ]
    if summary.get("program"):
        lines.append(f"Program: {summary['program']}")
    if summary.get("stopReason"):
        lines.append(f"Stop reason: {summary['stopReason']}")
    if summary.get("frameName"):
        lines.append(f"Frame: {summary['frameName']}")
    if summary.get("instructionPointerReference"):
        lines.append(f"Instruction pointer: {summary['instructionPointerReference']}")
    location = format_location(summary)
    if location:
        lines.append(f"Location: {location}")
    if summary.get("needsConfigurationDone"):
        lines.append("Configuration: pending configurationDone; set breakpoints, then continue.")
    if summary.get("exitCode") is not None:
        lines.append(f"Exit code: {summary['exitCode']}")
    return lines


def format_breakpoints(source_path, records):
    lines = [f"Breakpoints for {source_path}:"]
    if not records:
        lines.append("(none)")
        return "\n".join(lines)
    for bp in records:
        verified = "verified" if bp.get("verified") else "pending"
        suffix = ""
        if bp.get("condition"):
            suffix += f" if {bp['condition']}"
        if bp.get("message"):
            suffix += f" ({bp['message']})"
        lines.append(f"- line {bp.get('line')}: {verified}{suffix}")
    return "\n".join(lines)


def format_function_breakpoints(records):
    lines = ["Function breakpoints:"]
    if not records:
        lines.append("(none)")
        return "\n".join(lines)
    for bp in records:
        verified = "verified" if bp.get("verified") else "pending"
        suffix = ""
        if bp.get("condition"):
            suffix += f" if {bp['condition']}"
        if bp.get("message"):
            suffix += f" ({bp['message']})"
        lines.append(f"- {bp.get('name')}: {verified}{suffix}")
    return "\n".join(lines)


def format_instruction_breakpoints(records):
    lines = ["Instruction breakpoints:"]
    if not records:
        lines.append("(none)")
        return "\n".join(lines)
    for bp in records:
        ref = bp.get("instructionReference") or ""
        if bp.get("offset") is not None:
            ref += f"+{bp['offset']}"
        verified = "verified" if bp.get("verified") else "pending"
        suffix = ""
        if bp.get("condition"):
            suffix += f" if {bp['condition']}"
        if bp.get("hitCondition"):
            suffix += f" after {bp['hitCondition']}"
        if bp.get("message"):
            suffix += f" ({bp['message']})"
        lines.append(f"- {ref}: {verified}{suffix}")
    return "\n".join(lines)


def format_data_breakpoint_info(info):
    lines = [f"Data breakpoint info: {info.get('description', '')}"]
    lines.append(f"Data ID: {info.get('dataId') or '(not available)'}")
    access = info.get("accessTypes") or []
    if access:
        lines.append(f"Access types: {', '.join(str(x) for x in access)}")
    if info.get("canPersist") is not None:
        lines.append(f"Persistent: {'yes' if info.get('canPersist') else 'no'}")
    return "\n".join(lines)


def format_data_breakpoints(records):
    lines = ["Data breakpoints:"]
    if not records:
        lines.append("(none)")
        return "\n".join(lines)
    for bp in records:
        verified = "verified" if bp.get("verified") else "pending"
        suffix = ""
        if bp.get("accessType"):
            suffix += f" ({bp['accessType']})"
        if bp.get("condition"):
            suffix += f" if {bp['condition']}"
        if bp.get("hitCondition"):
            suffix += f" after {bp['hitCondition']}"
        if bp.get("message"):
            suffix += f" ({bp['message']})"
        lines.append(f"- {bp.get('dataId')}: {verified}{suffix}")
    return "\n".join(lines)


def format_stack_frames(frames):
    lines = ["Stack trace:"]
    if not frames:
        lines.append("(empty)")
        return "\n".join(lines)
    for frame in frames:
        source = frame.get("source") or {}
        path = source.get("path") or "<unknown>"
        line = frame.get("line", 0)
        column = frame.get("column", 0)
        lines.append(f"- #{frame.get('id')} {frame.get('name')} @ {path}:{line}:{column}")
    return "\n".join(lines)


def format_threads(threads):
    lines = ["Threads:"]
    if not threads:
        lines.append("(none)")
        return "\n".join(lines)
    for thread in threads:
        lines.append(f"- {thread.get('id')}: {thread.get('name')}")
    return "\n".join(lines)


def format_scopes(scopes):
    lines = ["Scopes:"]
    if not scopes:
        lines.append("(none)")
        return "\n".join(lines)
    for scope in scopes:
        extra = f", expensive={'yes' if scope.get('expensive') else 'no'}"
        if scope.get("presentationHint"):
            extra += f", hint={scope['presentationHint']}"
        lines.append(f"- {scope.get('name')}: ref={scope.get('variablesReference')}{extra}")
    return "\n".join(lines)


def format_variables(variables):
    lines = ["Variables:"]
    if not variables:
        lines.append("(none)")
        return "\n".join(lines)
    for variable in variables:
        suffix = ""
        if variable.get("type"):
            suffix += f" ({variable['type']})"
        if variable.get("variablesReference", 0) > 0:
            suffix += f" [ref={variable['variablesReference']}]"
        lines.append(f"- {variable.get('name')} = {variable.get('value')}{suffix}")
    return "\n".join(lines)


def format_disassembly(instructions):
    lines = ["Disassembly:"]
    if not instructions:
        lines.append("(empty)")
        return "\n".join(lines)
    addr_width = max(len(str(i.get("address", ""))) for i in instructions)
    bytes_width = max([2] + [len(str(i.get("instructionBytes", ""))) for i in instructions])
    for ins in instructions:
        parts = [
            str(ins.get("address", "")).ljust(addr_width),
            str(ins.get("instructionBytes", "")).ljust(bytes_width),
            str(ins.get("instruction", "")),
        ]
        if ins.get("symbol"):
            parts.append(f"<{ins['symbol']}>")
        loc = ins.get("location") or {}
        if loc.get("path") or loc.get("name"):
            path = loc.get("path") or loc.get("name")
            if ins.get("line") is not None:
                path += f":{ins['line']}"
                if ins.get("column") is not None:
                    path += f":{ins['column']}"
            parts.append(f"[{path}]")
        lines.append("  ".join(p for p in parts if p).rstrip())
    return "\n".join(lines)


def format_memory_read(address, data, unreadable):
    lines = [f"Memory at {address}:"]
    try:
        raw = base64.b64decode(data or "")
    except Exception:
        raw = b""
    if not raw:
        lines.append("(no readable bytes)")
    else:
        for offset in range(0, len(raw), 16):
            chunk = raw[offset : offset + 16]
            hex_text = " ".join(f"{b:02x}" for b in chunk)
            ascii_text = "".join(chr(b) if 32 <= b < 127 else "." for b in chunk)
            label = address if offset == 0 else f"+0x{offset:x}"
            lines.append(f"{label:<18} {hex_text:<47} |{ascii_text}|")
    if unreadable is not None and unreadable > 0:
        lines.append(f"Unreadable bytes: {unreadable}")
    return "\n".join(lines)


def format_modules(modules):
    if not modules:
        return "Modules:\n(none)"
    headers = ["ID", "Name", "Path", "Symbols", "Range"]
    rows = []
    for module in modules:
        rows.append([
            str(module.get("id", "")),
            str(module.get("name", "")),
            str(module.get("path", "") or ""),
            str(module.get("symbolStatus", "") or ""),
            str(module.get("addressRange", "") or ""),
        ])
    widths = [len(h) for h in headers]
    for row in rows:
        for i, cell in enumerate(row):
            widths[i] = max(widths[i], len(cell))
    def fmt(row):
        return "  ".join(cell.ljust(widths[i]) for i, cell in enumerate(row))
    lines = ["Modules:", fmt(headers), fmt(["-" * w for w in widths])]
    lines.extend(fmt(row) for row in rows)
    return "\n".join(lines)


def format_sources(sources):
    lines = ["Loaded sources:"]
    if not sources:
        lines.append("(none)")
        return "\n".join(lines)
    for source in sources:
        label = source.get("path") or source.get("name") or "<unknown>"
        if source.get("sourceReference") is not None:
            label += f" [ref={source['sourceReference']}]"
        lines.append(f"- {label}")
    return "\n".join(lines)


def format_evaluation(evaluation):
    lines = [f"Result: {evaluation.get('result')}"]
    if evaluation.get("type"):
        lines.append(f"Type: {evaluation['type']}")
    if evaluation.get("variablesReference", 0) > 0:
        lines.append(f"Variables ref: {evaluation['variablesReference']}")
    return "\n".join(lines)


def format_sessions(summaries):
    if not summaries:
        return "No debug sessions."
    blocks = []
    for summary in summaries:
        lines = [f"{summary['id']}: {summary['status']}", f"  adapter={summary['adapter']}", f"  cwd={summary['cwd']}"]
        if summary.get("program"):
            lines.append(f"  program={summary['program']}")
        location = format_location(summary)
        if location:
            lines.append(f"  location={location}")
        if summary.get("stopReason"):
            lines.append(f"  reason={summary['stopReason']}")
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


class Broker:
    def __init__(self, state_dir, owner_pid=0):
        self.state_dir = os.path.abspath(state_dir)
        self.owner_pid = owner_pid
        self.req_dir = os.path.join(self.state_dir, "requests")
        self.resp_dir = os.path.join(self.state_dir, "responses")
        self.log_dir = os.path.join(self.state_dir, "logs")
        os.makedirs(self.req_dir, exist_ok=True)
        os.makedirs(self.resp_dir, exist_ok=True)
        os.makedirs(self.log_dir, exist_ok=True)
        self.active = None
        self.sessions = []
        self.next_id = 1
        self.pid = os.getpid()

    def write_atomic(self, path, text):
        tmp = f"{path}.tmp.{self.pid}"
        with open(tmp, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)

    def require_session(self):
        if self.active is None:
            raise DapError("No active debug session. Launch or attach first.")
        return self.active

    def require_capability(self, capability, description):
        session = self.require_session()
        if session.capabilities.get(capability) is not True:
            raise DapError(f"Current adapter does not support {description}")
        return session

    def fetch_top_frame(self, session, timeout=CAPTURE_TIMEOUT):
        thread_id = session.stop.get("threadId")
        if thread_id is None:
            return
        try:
            body = session.request("stackTrace", {"threadId": thread_id, "levels": 1}, min(timeout, CAPTURE_TIMEOUT))
            frames = body.get("stackFrames") or []
            session.last_stack_frames = frames
            if frames:
                frame = frames[0]
                session.stop["frameId"] = frame.get("id")
                session.stop["frameName"] = frame.get("name")
                session.stop["instructionPointerReference"] = frame.get("instructionPointerReference")
                session.stop["source"] = source_of(frame)
                session.stop["line"] = frame.get("line")
                session.stop["column"] = frame.get("column")
        except Exception:
            pass

    def ensure_thread_id(self, session, timeout):
        if session.stop.get("threadId") is not None:
            return session.stop.get("threadId")
        try:
            body = session.request("threads", {}, timeout)
            threads = body.get("threads") or []
            if threads:
                return threads[0].get("id")
        except Exception:
            pass
        return None

    def record_summary(self, session):
        summary = session.summary()
        for index, existing in enumerate(self.sessions):
            if existing["id"] == summary["id"]:
                self.sessions[index] = summary
                return
        self.sessions.append(summary)

    def start_session(self, name, spec, cmd, cwd, program, notify_timeout):
        log_path = os.path.join(self.log_dir, f"adapter-{self.next_id}.log")
        log_handle = open(log_path, "wb")
        env = dict(os.environ)
        env.update({k: v for k, v in (self._request_env or {}).items()})
        proc = subprocess.Popen(
            cmd,
            cwd=cwd if os.path.isdir(cwd) else None,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=log_handle,
            bufsize=0,
            start_new_session=True,
            env=env,
        )
        log_handle.close()
        sid = f"dbg-{self.next_id}"
        self.next_id += 1
        session = DebugSession(sid, name, cwd, program, log_path, proc, cmd)
        init_args = {
            "clientID": "bloodpi",
            "adapterID": name,
            "locale": "en-US",
            "linesStartAt1": True,
            "columnsStartAt1": True,
            "pathFormat": "path",
            "supportsVariableType": True,
            "supportsVariablePaging": True,
            "supportsRunInTerminalRequest": False,
            "supportsMemoryReferences": True,
            "supportsProgressReporting": False,
            "supportsInvalidatedEvent": True,
        }
        deadline = time.monotonic() + notify_timeout
        init_seq = session.client.send_request("initialize", init_args)
        session.capabilities = session.client.wait_response(init_seq, deadline) or {}
        session.needs_configuration_done = bool(session.capabilities.get("supportsConfigurationDoneRequest"))
        return session, deadline

    def complete_config_handshake(self, session, deadline):
        if session.configuration_done_sent:
            return
        if not session.needs_configuration_done:
            if session.status in ("launching", "configuring"):
                session.status = "running"
            return
        if not session.initialized_seen:
            session.client.wait_event("initialized", min(deadline, time.monotonic() + CAPTURE_TIMEOUT))
        if session.initialized_seen:
            seq = session.client.send_request("configurationDone", {})
            session.client.wait_response(seq, deadline)
            session.configuration_done_sent = True
            if session.status in ("launching", "configuring"):
                session.status = "running"

    def start_request(self, session, command, arguments, deadline):
        start_seq = session.client.send_request(command, arguments)
        try:
            self.complete_config_handshake(session, deadline)
        except Exception as first_error:
            # If launch already failed, surface its error message preferentially.
            if start_seq in session.client.responses:
                response = session.client.responses.pop(start_seq)
                if not response.get("success", False):
                    raise DapError(response.get("message") or f"DAP {command} failed")
            raise first_error
        session.client.wait_response(start_seq, deadline)
        # Capture an initial stop (launch stopOnEntry / attach at a breakpoint).
        outcome = self.wait_for_stop(session, min(deadline, time.monotonic() + CAPTURE_TIMEOUT))
        if outcome == "stopped":
            self.fetch_top_frame(session, CAPTURE_TIMEOUT)
        elif session.status == "launching":
            session.status = "running" if session.configuration_done_sent else "configuring"
        return session.summary()

    def wait_for_stop(self, session, deadline):
        if session.status in ("stopped", "terminated", "exited"):
            return session.status
        while True:
            if session.status in ("stopped", "terminated", "exited"):
                return session.status
            if session.proc.poll() is not None:
                session.status = "terminated"
                return "terminated"
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return "running"
            try:
                session.client.pump_one(min(0.1, remaining))
            except TimeoutError:
                return "running"
            except DapError:
                if session.client.closed:
                    session.status = "terminated"
                    return "terminated"
                raise

    def dispose_active(self):
        if self.active is not None:
            self.record_summary(self.active)
            self.active.dispose()
            self.active = None

    def handle(self, params):
        self._request_env = params.get("_env") or {}
        action = params.get("action")
        if not isinstance(action, str):
            raise DapError("action is required")
        action = action.lower()
        timeout = clamp_timeout(params.get("timeout"))
        base_cwd = params.get("_cwd") or os.getcwd()
        cwd_param = params.get("cwd")
        if cwd_param:
            cwd = os.path.abspath(os.path.join(base_cwd, cwd_param))
        else:
            cwd = os.path.abspath(base_cwd)

        if action == "launch":
            program = params.get("program")
            if not isinstance(program, str) or not program.strip():
                raise DapError("program is required for launch")
            program_abs = os.path.abspath(os.path.join(cwd, program))
            if not os.path.exists(program_abs):
                raise DapError(f"launch program not found: {program_abs}")
            name, spec, cmd = select_adapter(params, program_abs, base_cwd)
            if os.path.isdir(program_abs):
                raise DapError(
                    f"launch program resolves to a directory: {program_abs}. Pass an executable file path or choose an adapter that supports package directories."
                )
            self.dispose_active()
            session, deadline = self.start_session(name, spec, cmd, cwd, program_abs, timeout)
            self.active = session
            args = dict(spec.get("launch_defaults") or {})
            args["program"] = program_abs
            args["cwd"] = cwd
            if isinstance(params.get("args"), list):
                args["args"] = [str(x) for x in params["args"]]
            if name == "debugpy":
                args.setdefault("console", "internalConsole")
            try:
                summary = self.start_request(session, "launch", args, deadline)
            except Exception:
                self.dispose_active()
                raise
            return {
                "output": "\n".join(format_snapshot(summary)),
                "details": {"action": action, "success": True, "snapshot": summary, "adapter": name},
            }

        if action == "attach":
            pid = params.get("pid")
            port = params.get("port")
            if pid is None and port is None and not params.get("adapter"):
                raise DapError("attach requires pid or port")
            name, spec, cmd = select_adapter(params, "", base_cwd)
            self.dispose_active()
            session, deadline = self.start_session(name, spec, cmd, cwd, None, timeout)
            self.active = session
            args = dict(spec.get("attach_defaults") or {})
            args["cwd"] = cwd
            if pid is not None:
                args["pid"] = int(pid)
                args["processId"] = int(pid)
            if port is not None:
                args["port"] = int(port)
            if params.get("host"):
                args["host"] = str(params["host"])
            try:
                summary = self.start_request(session, "attach", args, deadline)
            except Exception:
                self.dispose_active()
                raise
            return {
                "output": "\n".join(format_snapshot(summary)),
                "details": {"action": action, "success": True, "snapshot": summary, "adapter": name},
            }

        if action == "sessions":
            summaries = list(self.sessions)
            if self.active is not None:
                summary = self.active.summary()
                merged = [summary] + [s for s in summaries if s["id"] != summary["id"]]
                summaries = merged
            return {"output": format_sessions(summaries), "details": {"action": action, "success": True, "sessions": summaries}}
        if action == "terminate":
            if self.active is None:
                return {"output": "No debug session to terminate.", "details": {"action": action, "success": True}}
            session = self.active
            try:
                if session.capabilities.get("supportsTerminateRequest"):
                    try:
                        session.request("terminate", {}, timeout)
                    except Exception:
                        pass
                else:
                    try:
                        session.request("disconnect", {"terminateDebuggee": True}, timeout)
                    except Exception:
                        pass
            finally:
                session.status = "terminated"
                summary = session.summary()
                self.record_summary(session)
                session.dispose()
                self.active = None
            return {
                "output": "\n".join(format_snapshot(summary) + ["Debug session terminated."]),
                "details": {"action": action, "success": True, "snapshot": summary},
            }

        session = self.require_session()
        deadline = time.monotonic() + timeout

        if action == "set_breakpoint":
            function = params.get("function")
            if isinstance(function, str) and function.strip():
                existing = list(session.function_breakpoints)
                existing = [bp for bp in existing if bp.get("name") != function]
                existing.append({"name": function, **({"condition": params["condition"]} if params.get("condition") else {})})
                body = session.request("setFunctionBreakpoints", {"breakpoints": existing}, timeout)
                returned = body.get("breakpoints") or []
                records = []
                for requested, got in zip(existing, returned):
                    records.append({
                        "name": requested["name"],
                        "condition": requested.get("condition"),
                        "verified": bool(got.get("verified")),
                        "message": got.get("message"),
                    })
                session.function_breakpoints = records
                return {"output": format_function_breakpoints(records), "details": {"action": action, "success": True, "snapshot": session.summary(), "functionBreakpoints": records}}
            file_path = params.get("file")
            line = params.get("line")
            if not isinstance(file_path, str) or line is None:
                raise DapError("set_breakpoint requires file+line or function")
            source_path = os.path.abspath(os.path.join(base_cwd, file_path))
            current = [dict(bp) for bp in session.breakpoints.get(source_path, []) if bp.get("line") != int(line)]
            current.append({"line": int(line), **({"condition": params["condition"]} if params.get("condition") else {})})
            current.sort(key=lambda bp: bp["line"])
            args = {
                "source": {"path": source_path, "name": os.path.basename(source_path)},
                "breakpoints": [
                    {"line": bp["line"], **({"condition": bp["condition"]} if bp.get("condition") else {})}
                    for bp in current
                ],
            }
            body = session.request("setBreakpoints", args, timeout)
            returned = body.get("breakpoints") or []
            records = []
            for requested, got in zip(current, returned):
                records.append({
                    "line": requested["line"],
                    "condition": requested.get("condition"),
                    "verified": bool(got.get("verified")),
                    "message": got.get("message"),
                })
            session.breakpoints[source_path] = records
            return {"output": format_breakpoints(source_path, records), "details": {"action": action, "success": True, "snapshot": session.summary(), "breakpoints": records}}

        if action == "remove_breakpoint":
            function = params.get("function")
            if isinstance(function, str) and function.strip():
                existing = [dict(bp) for bp in session.function_breakpoints if bp.get("name") != function]
                args = {"breakpoints": [
                    {"name": bp["name"], **({"condition": bp["condition"]} if bp.get("condition") else {})}
                    for bp in existing
                ]}
                body = session.request("setFunctionBreakpoints", args, timeout)
                returned = body.get("breakpoints") or []
                records = []
                for requested, got in zip(existing, returned):
                    records.append({
                        "name": requested["name"],
                        "condition": requested.get("condition"),
                        "verified": bool(got.get("verified")),
                        "message": got.get("message"),
                    })
                session.function_breakpoints = records
                return {"output": format_function_breakpoints(records), "details": {"action": action, "success": True, "snapshot": session.summary(), "functionBreakpoints": records}}
            file_path = params.get("file")
            line = params.get("line")
            if not isinstance(file_path, str) or line is None:
                raise DapError("remove_breakpoint requires file+line or function")
            source_path = os.path.abspath(os.path.join(base_cwd, file_path))
            current = [dict(bp) for bp in session.breakpoints.get(source_path, []) if bp.get("line") != int(line)]
            args = {
                "source": {"path": source_path, "name": os.path.basename(source_path)},
                "breakpoints": [
                    {"line": bp["line"], **({"condition": bp["condition"]} if bp.get("condition") else {})}
                    for bp in current
                ],
            }
            body = session.request("setBreakpoints", args, timeout)
            returned = body.get("breakpoints") or []
            records = []
            for requested, got in zip(current, returned):
                records.append({
                    "line": requested["line"],
                    "condition": requested.get("condition"),
                    "verified": bool(got.get("verified")),
                    "message": got.get("message"),
                })
            session.breakpoints[source_path] = records
            return {"output": format_breakpoints(source_path, records), "details": {"action": action, "success": True, "snapshot": session.summary(), "breakpoints": records}}

        if action in ("set_instruction_breakpoint", "remove_instruction_breakpoint"):
            self.require_capability("supportsInstructionBreakpoints", "instruction breakpoints")
            ref = params.get("instruction_reference")
            if not isinstance(ref, str) or not ref:
                raise DapError("instruction_reference is required for " + action)
            current = [dict(bp) for bp in session.instruction_breakpoints]
            if action == "set_instruction_breakpoint":
                current = [bp for bp in current if bp.get("instructionReference") != ref or bp.get("offset") != params.get("offset")]
                entry = {"instructionReference": ref}
                if params.get("offset") is not None:
                    entry["offset"] = int(params["offset"])
                if params.get("condition"):
                    entry["condition"] = params["condition"]
                if params.get("hit_condition"):
                    entry["hitCondition"] = params["hit_condition"]
                current.append(entry)
            else:
                current = [bp for bp in current if bp.get("instructionReference") != ref]
            body = session.request("setInstructionBreakpoints", {"breakpoints": current}, timeout)
            returned = body.get("breakpoints") or []
            records = []
            for requested, got in zip(current, returned):
                records.append({
                    "instructionReference": requested.get("instructionReference"),
                    "offset": requested.get("offset"),
                    "condition": requested.get("condition"),
                    "hitCondition": requested.get("hitCondition"),
                    "verified": bool(got.get("verified")),
                    "message": got.get("message"),
                })
            session.instruction_breakpoints = records
            return {"output": format_instruction_breakpoints(records), "details": {"action": action, "success": True, "snapshot": session.summary(), "instructionBreakpoints": records}}

        if action == "data_breakpoint_info":
            self.require_capability("supportsDataBreakpoints", "data breakpoints")
            name = params.get("name")
            if not isinstance(name, str) or not name:
                raise DapError("name is required for data_breakpoint_info")
            args = {"name": name}
            var_ref = params.get("variable_ref", params.get("scope_id"))
            if var_ref is not None:
                args["variablesReference"] = int(var_ref)
            if params.get("frame_id") is not None:
                args["frameId"] = int(params["frame_id"])
            body = session.request("dataBreakpointInfo", args, timeout)
            info = {
                "dataId": body.get("dataId"),
                "description": body.get("description", ""),
                "accessTypes": body.get("accessTypes"),
                "canPersist": body.get("canPersist"),
            }
            return {"output": format_data_breakpoint_info(info), "details": {"action": action, "success": True, "snapshot": session.summary(), "dataBreakpointInfo": info}}

        if action in ("set_data_breakpoint", "remove_data_breakpoint"):
            self.require_capability("supportsDataBreakpoints", "data breakpoints")
            data_id = params.get("data_id")
            if not isinstance(data_id, str) or not data_id:
                raise DapError("data_id is required for " + action)
            current = [dict(bp) for bp in session.data_breakpoints if bp.get("dataId") != data_id]
            if action == "set_data_breakpoint":
                entry = {"dataId": data_id}
                if params.get("access_type"):
                    entry["accessType"] = params["access_type"]
                if params.get("condition"):
                    entry["condition"] = params["condition"]
                if params.get("hit_condition"):
                    entry["hitCondition"] = params["hit_condition"]
                current.append(entry)
            body = session.request("setDataBreakpoints", {"breakpoints": current}, timeout)
            returned = body.get("breakpoints") or []
            records = []
            for requested, got in zip(current, returned):
                records.append({
                    "dataId": requested.get("dataId"),
                    "accessType": requested.get("accessType"),
                    "condition": requested.get("condition"),
                    "hitCondition": requested.get("hitCondition"),
                    "verified": bool(got.get("verified")),
                    "message": got.get("message"),
                })
            session.data_breakpoints = records
            return {"output": format_data_breakpoints(records), "details": {"action": action, "success": True, "snapshot": session.summary(), "dataBreakpoints": records}}

        if action in ("continue", "step_over", "step_in", "step_out"):
            command = {"continue": "continue", "step_over": "next", "step_in": "stepIn", "step_out": "stepOut"}[action]
            thread_id = self.ensure_thread_id(session, min(timeout, 5.0))
            if thread_id is None:
                raise DapError("debug adapter has no thread to resume")
            session.stop = {}
            session.last_stack_frames = []
            session.status = "running"
            session.request(command, {"threadId": thread_id}, timeout)
            outcome = self.wait_for_stop(session, deadline)
            if outcome == "stopped":
                self.fetch_top_frame(session, CAPTURE_TIMEOUT)
            summary = session.summary()
            verb = {"continue": "Continue", "step_over": "Step over", "step_in": "Step in", "step_out": "Step out"}[action]
            lines = format_snapshot(summary)
            timed_out = outcome == "running"
            if timed_out:
                lines.append(f"Program is still running after {timeout:g}s. Use pause to interrupt and inspect state.")
            elif outcome == "stopped":
                lines.append(f"{verb} stopped at {format_location(summary) or 'unknown location'}.")
            elif outcome in ("terminated", "exited"):
                suffix = f" with exit code {summary['exitCode']}" if summary.get("exitCode") is not None else ""
                lines.append(f"Program terminated{suffix}.")
            else:
                lines.append("Program is running.")
            return {"output": "\n".join(lines), "details": {"action": action, "success": True, "snapshot": summary, "state": expected_state(outcome), "timedOut": timed_out}}

        if action == "pause":
            if session.status == "stopped":
                return {"output": "\n".join(format_snapshot(session.summary()) + ["Program paused."]), "details": {"action": action, "success": True, "snapshot": session.summary()}}
            thread_id = self.ensure_thread_id(session, min(timeout, 5.0))
            if thread_id is None:
                raise DapError("debug adapter has no thread to pause")
            try:
                session.request("pause", {"threadId": thread_id}, timeout)
            except DapError as exc:
                if str(exc).strip() == "notStopped":
                    raise DapError("The debug adapter refused to pause (notStopped): the target is still running.")
                raise
            self.wait_for_stop(session, deadline)
            if session.status == "stopped":
                self.fetch_top_frame(session, CAPTURE_TIMEOUT)
            summary = session.summary()
            lines = format_snapshot(summary) + ["Program paused."]
            return {"output": "\n".join(lines), "details": {"action": action, "success": True, "snapshot": summary}}

        if action == "evaluate":
            expression = params.get("expression")
            if not isinstance(expression, str) or not expression:
                raise DapError("expression is required for evaluate")
            context = params.get("context") or "repl"
            args = {"expression": expression, "context": context}
            frame_id = params.get("frame_id", session.stop.get("frameId"))
            if frame_id is not None:
                args["frameId"] = int(frame_id)
            body = session.request("evaluate", args, timeout)
            evaluation = {
                "result": body.get("result", ""),
                "type": body.get("type"),
                "variablesReference": body.get("variablesReference", 0),
            }
            return {"output": format_evaluation(evaluation), "details": {"action": action, "success": True, "snapshot": session.summary(), "evaluation": evaluation}}

        if action == "threads":
            body = session.request("threads", {}, timeout)
            threads = body.get("threads") or []
            return {"output": format_threads(threads), "details": {"action": action, "success": True, "snapshot": session.summary(), "threads": threads}}

        if action == "stack_trace":
            thread_id = self.ensure_thread_id(session, min(timeout, 5.0))
            if thread_id is None:
                raise DapError("debug adapter has no thread for stack_trace")
            args = {"threadId": thread_id}
            if params.get("levels") is not None:
                args["levels"] = int(params["levels"])
            body = session.request("stackTrace", args, timeout)
            frames = body.get("stackFrames") or []
            session.last_stack_frames = frames
            if frames:
                top = frames[0]
                session.stop["frameId"] = top.get("id")
                session.stop["frameName"] = top.get("name")
                session.stop["instructionPointerReference"] = top.get("instructionPointerReference")
                session.stop["source"] = source_of(top)
                session.stop["line"] = top.get("line")
                session.stop["column"] = top.get("column")
            return {"output": format_stack_frames(frames), "details": {"action": action, "success": True, "snapshot": session.summary(), "stackFrames": frames}}

        if action == "scopes":
            frame_id = params.get("frame_id", session.stop.get("frameId"))
            if frame_id is None:
                raise DapError("No active stack frame. Run stack_trace first or supply frame_id.")
            body = session.request("scopes", {"frameId": int(frame_id)}, timeout)
            scopes = body.get("scopes") or []
            return {"output": format_scopes(scopes), "details": {"action": action, "success": True, "snapshot": session.summary(), "scopes": scopes}}

        if action == "variables":
            var_ref = params.get("variable_ref", params.get("scope_id"))
            if var_ref is None:
                raise DapError("variables requires variable_ref or scope_id")
            body = session.request("variables", {"variablesReference": int(var_ref)}, timeout)
            variables = body.get("variables") or []
            return {"output": format_variables(variables), "details": {"action": action, "success": True, "snapshot": session.summary(), "variables": variables}}

        if action == "disassemble":
            self.require_capability("supportsDisassembleRequest", "disassembly")
            if params.get("instruction_count") is None:
                raise DapError("instruction_count is required for disassemble")
            ref = params.get("memory_reference") or session.stop.get("instructionPointerReference")
            if not ref:
                raise DapError("disassemble requires memory_reference unless the current stop location has an instruction pointer reference")
            args = {"memoryReference": str(ref), "instructionCount": int(params["instruction_count"])}
            for key in ("offset", "instruction_offset"):
                if params.get(key) is not None:
                    args["offset" if key == "offset" else "instructionOffset"] = int(params[key])
            if params.get("resolve_symbols") is not None:
                args["resolveSymbols"] = bool(params["resolve_symbols"])
            body = session.request("disassemble", args, timeout)
            instructions = body.get("instructions") or []
            return {"output": format_disassembly(instructions), "details": {"action": action, "success": True, "snapshot": session.summary(), "disassembly": instructions}}

        if action == "read_memory":
            self.require_capability("supportsReadMemoryRequest", "memory reads")
            ref = params.get("memory_reference")
            if not isinstance(ref, str) or not ref:
                raise DapError("memory_reference is required for read_memory")
            if params.get("count") is None:
                raise DapError("count is required for read_memory")
            args = {"memoryReference": ref, "count": int(params["count"])}
            if params.get("offset") is not None:
                args["offset"] = int(params["offset"])
            body = session.request("readMemory", args, timeout)
            address = body.get("address", ref)
            data = body.get("data")
            unreadable = body.get("unreadableBytes")
            return {"output": format_memory_read(address, data, unreadable), "details": {"action": action, "success": True, "snapshot": session.summary(), "memoryAddress": address, "memoryData": data, "unreadableBytes": unreadable}}

        if action == "write_memory":
            self.require_capability("supportsWriteMemoryRequest", "memory writes")
            ref = params.get("memory_reference")
            if not isinstance(ref, str) or not ref:
                raise DapError("memory_reference is required for write_memory")
            data = params.get("data")
            if not isinstance(data, str) or not data:
                raise DapError("data is required for write_memory")
            args = {"memoryReference": ref, "data": data}
            if params.get("offset") is not None:
                args["offset"] = int(params["offset"])
            if params.get("allow_partial") is not None:
                args["allowPartial"] = bool(params["allow_partial"])
            body = session.request("writeMemory", args, timeout)
            lines = ["Memory write completed."]
            if body.get("bytesWritten") is not None:
                lines.append(f"Bytes written: {body['bytesWritten']}")
            if body.get("offset") is not None:
                lines.append(f"Offset: {body['offset']}")
            return {"output": "\n".join(lines), "details": {"action": action, "success": True, "snapshot": session.summary(), "bytesWritten": body.get("bytesWritten")}}

        if action == "modules":
            self.require_capability("supportsModulesRequest", "module introspection")
            args = {}
            if params.get("start_module") is not None:
                args["startModule"] = int(params["start_module"])
            if params.get("module_count") is not None:
                args["moduleCount"] = int(params["module_count"])
            body = session.request("modules", args, timeout)
            modules = body.get("modules") or []
            return {"output": format_modules(modules), "details": {"action": action, "success": True, "snapshot": session.summary(), "modules": modules}}

        if action == "loaded_sources":
            self.require_capability("supportsLoadedSourcesRequest", "loaded sources")
            body = session.request("loadedSources", {}, timeout)
            sources = body.get("sources") or []
            return {"output": format_sources(sources), "details": {"action": action, "success": True, "snapshot": session.summary(), "sources": sources}}

        if action == "custom_request":
            command = params.get("command")
            if not isinstance(command, str) or not command:
                raise DapError("command is required for custom_request")
            arguments = params.get("arguments")
            if arguments is not None and not isinstance(arguments, (dict, list)):
                raise DapError("custom_request arguments must be an object or array")
            body = session.request(command, arguments, timeout)
            return {"output": f"{command} response:\n{json.dumps(body, indent=2)}", "details": {"action": action, "success": True, "snapshot": session.summary(), "customBody": body}}

        if action == "output":
            text = "".join(session.output_chunks)
            return {"output": text if text else "(no output captured)", "details": {"action": action, "success": True, "snapshot": session.summary(), "output": text}}

        raise DapError(f"Unsupported debug action: {action}")

    def process_request_file(self, path):
        request_id = None
        try:
            with open(path, "r", encoding="utf-8") as handle:
                request = json.load(handle)
            request_id = request.get("id")
            raw_params = request.get("params")
            if not isinstance(raw_params, dict):
                raise DapError("invalid debug request")
            params = dict(raw_params)
            params["_cwd"] = request.get("cwd_base") or os.getcwd()
            result = self.handle(params)
            response = {"id": request_id, "ok": True, "output": result.get("output", ""), "details": result.get("details")}
        except TimeoutError as exc:
            response = {"id": request_id, "ok": False, "error": str(exc) or "debug operation timed out"}
        except DapError as exc:
            response = {"id": request_id, "ok": False, "error": str(exc)}
        except Exception as exc:
            response = {"id": request_id, "ok": False, "error": f"debug broker error: {exc}"}
        finally:
            try:
                os.remove(path)
            except OSError:
                pass
        if request_id is not None:
            response_path = os.path.join(self.resp_dir, f"resp-{request_id}.json")
            try:
                self.write_atomic(response_path, json.dumps(response, separators=(",", ":")))
            except Exception:
                pass

    def owner_alive(self):
        if not self.owner_pid:
            return True
        try:
            os.kill(self.owner_pid, 0)
            return True
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False

    def run(self):
        pid_path = os.path.join(self.state_dir, "broker.pid")
        self.write_atomic(pid_path, str(self.pid))
        while True:
            if not self.owner_alive():
                if self.active is not None:
                    self.dispose_active()
                try:
                    os.remove(pid_path)
                except OSError:
                    pass
                return
            sent_work = False
            try:
                names = sorted(os.listdir(self.req_dir))
            except OSError:
                names = []
            for name in names:
                if not name.startswith("req-") or not name.endswith(".json"):
                    continue
                path = os.path.join(self.req_dir, name)
                if name.endswith(".tmp"):
                    continue
                # Requests are written atomically, so any visible req file is complete.
                self.process_request_file(path)
                sent_work = True
            if self.active is not None:
                self.active.poll()
            if not sent_work:
                time.sleep(IDLE_POLL)


def expected_state(outcome):
    if outcome == "stopped":
        return "stopped"
    if outcome in ("terminated", "exited"):
        return "terminated"
    return "running"


def main(argv):
    if len(argv) < 2:
        sys.stderr.write("usage: debug_broker.py <state_dir> [owner_pid]\n")
        return 2
    owner_pid = 0
    if len(argv) >= 3:
        try:
            owner_pid = int(argv[2])
        except ValueError:
            owner_pid = 0
    broker = Broker(argv[1], owner_pid)
    try:
        broker.run()
    except KeyboardInterrupt:
        pass
    finally:
        if broker.active is not None:
            broker.active.dispose()
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
