# Parity Verification Report — Wave 11 Closure

Date: 2026-12-26

> Historical Wave 11 snapshot from the parity campaign. Current repository verification (2026-12-26): `blood test` **1608/1608 passed**, `cli_acceptance.py` **36/36 passed**, `tui_pty_acceptance.py` **38/38 passed**; see `docs/VERIFICATION.md`.
Reference: `oh-my-pi/packages/coding-agent` (OMP v19.8.12)
Implementation: `bloodpi/` (`bloodpi`)

## Capability inventory and status distribution

Independent capability inventory: **185 rows** (`BEHAVIORAL_PARITY_MATRIX.json`, Markdown mirror). Distribution changes in this campaign pass:

| Behavioral status | Initial campaign audit | Wave 2 audited | Wave 10 final | Counted complete? |
|---|---:|---:|---:|---|
| VerifiedBehavioralParity | 46 | 127 | 127 | yes |
| VerifiedIntentionalDeviation | 10 | 41 | 43 | yes |
| ExplicitlyOutOfScope | 15 | 15 | 15 | no (outside scope) |
| Missing | 43 | 1 | 0 | no |
| AccessibleBehaviorMismatch | 22 | 1 | 0 | no |
| AccessibleUnverified | 35 | 0 | 0 | no |

Complete in-scope: **170 / 170 in-scope** (127 behavioral + 43 intentional deviation). 15 rows are ExplicitlyOutOfScope with documented reasons (image pipeline, RPC/ACP server modes, Anthropic/Gemini wire refusal, model-driven `find`, Claude command compatibility, marketplace/collab, subagent batch/steps/speculative/IRC, vim mode, themes/keybinding customization, QoL polish).

Integrity gate: `python3 tests/acceptance/check_parity_integrity.py` → **ok** (vocabulary, unique ids, dependencies, metadata counts, Markdown summary/rows).

## Independent verification

An independent adversarial reviewer agent (`Wave2Verifier`) inspected live source, ran the full Blood suite, rebuilt from source, ran both acceptance harnesses, and ran direct CLI/OSC probes.

- **No false Verified statuses found** in sampled high-risk slices.
- **Matrix hygiene finding:** ~28 `blood_implementation` descriptions were stale (pre-Wave-2) while statuses were already correct. Fixed by regenerating those descriptions from live source (`update_parity_matrix.py`).
- **Binary freshness finding:** the committed binary was older than the latest source at verification time. Rebuilt after the final source changes; both harnesses rerun against the rebuilt binary.
- **Vocabulary note:** integration/discoverability columns reuse status terms from the shared vocabulary; the integrity checker validates the vocabulary only. This is a known modeling limitation of the historical matrix schema, not a status falsehood.
- **Source doc nit:** `tui.blood` Ctrl+C doc comment was stale (two-step arming); behavior/tests were correct.

### Commands and results (current source/binary)

| Check | Result |
|---|---|
| `BLOOD_NO_VERDICT_CACHE=1 blood check` | **ok** |
| `BLOOD_NO_VERDICT_CACHE=1 blood test` | **1550/1550 passed, 0 failed** (Wave 11) |
| `BLOOD_NO_VERDICT_CACHE=1 blood build` | **ok** (`bloodpi/bloodpi`) |
| `python3 tests/acceptance/cli_acceptance.py` | **36/36 passed** |
| `python3 tests/acceptance/tui_pty_acceptance.py` | **35/35 passed** (includes flow-box edit rendering, visible turn-limit stop, fresh per-prompt budget) |
| `python3 tests/acceptance/check_parity_integrity.py` | **ok (185 rows)** |
| Focused hooks/tools suites | **hooks_runtime 14/14, hooks_bridge 12/12, tools 66/66** |
| Focused subagent tools | **37/37 passed** |
| `blood bench bench.blood` (100 samples) | prefix guard 2333 ns, SSE parser 2484 ns, transcript window 2731 ns (within noise of baseline 2303 / 2498 / 2729 ns) |

### End-to-end acceptance evidence

CLI harness (real binary + deterministic local SSE stub): version/help/command help, unknown-flag exit 2, usage exit 2, runtime exit 1, `--print` text/JSON/NDJSON, request/journal creation, `--model` wire override with no disk persistence, piped stdin auto-print, `agent` command, multi-token prompt join, session new/list/rename/export/fork/delete, settings persistence for web_search/tool_approval/github (+ invalid approval rejection), end-to-end web_search tool round-trip, approval deny blocking before HTTP, `--resume` resume, `--fork` journal creation/selection.

PTY harness (real pseudo-terminal + actual keyboard writes + deterministic local SSE/SearXNG stub): launch/header, `/status`, `/help` overlay, clean Ctrl-C exit, `/model` picker, resize reflow, multiline Shift+Enter prompt reaching provider, session JSONL persistence, reload transcript, `--resume`, `--continue`, `/settings`, `/provider discover`, custom command help scrolling and expansion/dispatch, session picker overlay, busy Esc cancellation and recovery after slow stream.

## Implemented/changed in this pass

- CLI: typed flag parser + help + headless print/stdin/JSON/NDJSON + exit codes + session launch flags + `--export` fast path; tool CLI honors config file/env now; agent command accepts global flags/order and `--config`; headless model qualifier normalization and `max_tokens` wire field.
- Extensibility: magic-keyword notices now inject hidden system messages for CLI/TUI prompts (ultrathink/chillax/orchestrate; workflowz/jevify suppressed intentionally); `/commit` prompt workflow added.
- TUI: paste chips preserving full content, scrollable help, popup navigation/dismiss/accept, Ctrl+C arm/quit, notifications, resume recap, in-place `/clear`, tools inventory picker, live compaction status callback.
- Sessions: compaction-aware append, control-char title sanitization, export/fork/rename/delete/new/list verified, session picker.
- Config/providers: env overlay/origin truth, drift guard, provider kind normalization, key source cascade, model roles/resolver, max token/context propagation, new web_search/github/tool_approval settings and CLI/TUI apply paths.
- Tools: web_search (SearXNG + HN; grounded refused), github (`gh` readonly adapter; PR writes explicit unsupported), approval policy + fail-closed dispatch enforcement, builtin inventory wiring, orphan tool_wire_name removal, search alias documented deviation.
- Runtime/extensibility: prefix `observe_turn`, reasoning journal e2e, argument merge edges, RULES.md/@import context expansion, custom command rewire through command_args, magic-keyword detector/notice module, subagent parent linkage/cleanup/env-leak fixes.
- Tools/extensibility component ports: edit patch engine + edit_tool patch mode (47 engine tests + integration); LSP protocol/client/actions with real pyright/rust-analyzer diagnostics (16 tests); ast_grep external CLI adapter with gating/integration (18 tests, live host binary absent).
- Wave 4 TUI/session portability: kill ring, fenced code highlighting, unified diff row styling, @path Tab mentions, destructive-action busy gates, dynamic OSC 2 titles + notification tests; session pack/unpack JSON bundle, move/moved markers, bounded Claude import; TUI and session/main focused suites pass.
- Wave 7 interactive channel + extensibility + live PTY: ask tool + approval interactive broker/TUI pending prompts; memory_store wired as retain/recall tools + gate + system-prompt recall; hooks_runtime + hooks_bridge wired Pre/PostToolUse fail-closed; custom_tools config-declared executable tools; live background subagent spawn/list/cancel PTY; manual/pre-turn compaction PTY; `/usage`+cost ledger, headless usage stderr, `bench` CLI, `/roles`+`/profile` routing UI.
- Wave 8 remaining-gap closure: all five hook lifecycle events wired fail-closed in CLI/TUI; memory_edit/reflect/learn + memory:// readback; MCP stdio client + .mcp.json bridge (mcp__server_tool specs/dispatch/approval) with real python server tests; `/plan`/`/mode` read-only plan mode with spec filtering and dispatch enforcement; output modes VI classification; prefix guard live in TUI; GitHub pr_create/pr_update added; audit-found resume plan-mode desync fixed and PTY-verified; CLI 36/36, PTY 31/31, full 1525/1525 (one unrelated rust-analyzer LSP test flaked once and passed on rerun).

## Independent adversarial audit (Wave 7)

A read-only independent reviewer re-ran the focused suites, full suite (1428/1428), integrity gate, CLI acceptance (32/32), and PTY acceptance (25/25), and inspected the memory/tool/approval/task/compaction wiring end to end. Runtime behavior: no functional defects found in the challenged rows. Four parity-record defects were found and fixed:

1. `i.subagent-cancel-status` had `intentional_deviation` corrupted to a string by an extra updater argument; fixed to `false` and the integrity gate now requires a boolean for every row.
2. `c.cmd-compact` and `c.cmd-retry` retained stale "POST-AUDIT DRIFT / NOT audit-verified" prose beside Verified statuses; replaced with live-verified implementation evidence.
3. `c.cmd-tasks` overstated status-line content (exit codes are in task/wait output, not overlay status lines); text corrected while live list/cancel parity remains verified.
4. `j.memory` implementation status was aligned to `PartiallyImplemented` alongside its PartiallyImplemented behavioral status (memory_edit/reflect/learn unported), while retain/recall wiring remains verified.

## Independent adversarial audit (Wave 9)

A read-only reviewer re-ran full suite (1525/1525), CLI (36/36), PTY acceptance, parity integrity, live layered-config/fail-closed probes, and source checks. It found and we fixed:
1. TUI launch overrides were lost on prompt reload — `apply_launch_overrides` now reapplied after every TUI config reload (PTY `tui-launch-overrides` passes).
2. Standalone `settings-tui` edit/cycle prefilled from raw target instead of merged layer file view — now uses `settings_files_view` while keeping env out of file edits.
3. Built `--help` omitted new flags — help now lists `--max-turns`, `--system-prompt`, `--append-system-prompt`, `--profile`, `--yolo`.
4. GitHub unsupported-op message/comment claimed pr_create/pr_update deferred — reworded to defer only pr_checkout/pr_push and draft/state transitions; test updated.
5. Stale counts/command totals in docs/matrix refreshed (test/acceptance counts, command count, evidence totals).
6. Known limitation retained: whole-struct config saves can materialize default-valued keys into the target and shadow lower layers when an unrelated setting is saved; documented in matrix/HANDOFF.

All Wave 9 intentional-deviation classifications were independently judged defensible; the remaining open rows (bash PTY/services/notify, debug DAP) were confirmed honest; ast-grep was subsequently live-verified with an installed CLI.

## Wave 10 closure (bash PTY/notify/services + debug DAP)

Two previously open rows were implemented and independently verified against real processes:

- **`h.tool-bash` (VerifiedIntentionalDeviation):**
  - PTY: `pty: true` runs via util-linux `script`; real tests assert terminal mode (`test -t 1`), with explicit `[pty unavailable; ran without]` fallback.
  - Notify: literal substring matching and ripgrep-backed regex line matching; matching lines are emitted live as `Status` events while the command runs; invalid regex fails before spawn.
  - Named services: `name`/`ready`/`notify` on bash plus embedded `o2ctl services` (`add`, `list`/`ls`, `status`, `logs`, `restart`, `stop`, `detach`, `help`); project-local `.blood/services` registry/logs, detached guardian with exit marker, recursive TERM→wait→KILL process-tree stop, log regex readiness, TCP `/dev/tcp` readiness, invalid-name/timeout/ready notices matching OMP rules, and adoption/detach.
  - Evidence: `bash_notify.blood`, `bash_services.blood`, `bash_parity_tests.blood` (5/5 real-process tests), built-binary PTY/service/TCP/stop probes; full suite.
  - Documented deviations: util-linux `script` PTY dependency; finite notify as Status events rather than queued user follow-ups; named-service notify not pushed after start returns (no daemon session channel); project-local service registry vs daemon leases; restart does not re-arm readiness; `o2ctl add` numeric pid only (no `%job`).

- **`h.tool-debug` (VerifiedIntentionalDeviation):**
  - 28-action DAP tool schema/validation, config gate `debug_enabled` (default true), read/exec approval tiering by action, plan-mode read-only handling, broker lifecycle/RPC, output cap, and builtin inventory/wire/config/settings/main integration.
  - `debug_broker.py` (stdlib Python) hosts adapter processes in `<PWD>/.blood/debug`, owning DAP framing and session state across tool calls; broker lifetime is tied to the owning harness process and disposes active adapters on harness exit.
  - Actions verified with a real `gdb -i dap` session: launch (stopOnEntry), threads, stack trace, scopes, function and source breakpoints, continue to breakpoint, variables, evaluate, step-over, disassemble, modules, loaded sources, custom request, capability error, output, sessions, terminate.
  - Evidence: `debug_tool.blood` validation/tier tests, `debug_parity_tests.blood` (2/2, real gdb session + gate/approval/plan tests), built-binary manual gdb sweep.
  - Documented deviations: Python-hosted local broker vs OMP in-process session manager; one active session per project (prior summaries in `sessions`); stdio adapters wired (gdb, lldb-dap, debugpy, js-debug-adapter, netcoredbg, php-debug-adapter, bash-debug-adapter) while socket-only `dlv`/`rdbg` and custom `dap.json` definitions return explicit unsupported/unavailable errors; reverse adapter requests (e.g. `runInTerminal`) refused.

### Wave 10 verification (current source/binary)

| Check | Result |
|---|---|
| `BLOOD_NO_VERDICT_CACHE=1 blood check` | **ok** |
| `BLOOD_NO_VERDICT_CACHE=1 blood test` | **1550/1550 passed, 0 failed** |
| `BLOOD_NO_VERDICT_CACHE=1 blood build` | **ok** |
| `python3 tests/acceptance/cli_acceptance.py` | **36/36 passed** |
| `python3 tests/acceptance/tui_pty_acceptance.py` | **35/35 passed** |
| `python3 tests/acceptance/check_parity_integrity.py` | **ok (185 rows)** |
| `bash_parity_tests.blood` focused | **5/5 passed** |
| `debug_parity_tests.blood` focused | **2/2 passed** |

## Wave 11 closure — Bloodpi rename, home state, flow boxes

- Renamed project package/directory/binary/namespace to `bloodpi` (`bloodpi 0.1.0`).
- Centralized default state under `~/.bloodpi`: global config, central project-layer config (`projects/<cwd-slug>/config.json`), and one timestamped folder per session (`sessions/<ISO-timestamp>/session.jsonl` + `history.jsonl` + `.artifacts`). Explicit config/session path overrides remain.
- Migrated user config and prior session/history into `~/.bloodpi` and removed old `~/.blood-harness/`.
- Added `tui_flow.blood`: full-width bordered tool boxes with title/input/Output/timed footer, blank-line separation, call-id pairing for parallel tools and resumed history, and double-line raised-background edit boxes distinct from ordinary tool boxes and agent summaries.
- Verification: `check` ok; full suite **1550/1550**; `build` ok; CLI **36/36**; PTY **35/35** including `flow-box-edit`; fresh-home PTY probe created `~/.bloodpi/sessions/<timestamp>/{session.jsonl,history.jsonl}` with zero files in the project; parity integrity **ok (185 rows)**.

## Remaining blockers / open capabilities

No non-Verified in-scope rows remain (`170/170` complete: 127 VerifiedBehavioralParity + 43 VerifiedIntentionalDeviation; 15 ExplicitlyOutOfScope with documented reasons). The intentional deviations for `h.tool-bash` and `h.tool-debug` are recorded in the matrix rows and above; they are local-first architecture constraints rather than hidden gaps. Historical Wave 9 notes above (1 Missing, 1 AccessibleBehaviorMismatch) reflect the pre-Wave-10 state and are superseded by this closure section.

## Launch and use

```sh
cd bloodpi
./bloodpi

# one-shot TUI prompt / headless
./bloodpi "inspect this repo"
./bloodpi --print --output json "summarize README.md"
printf 'list files' | ./bloodpi --print

# sessions
./bloodpi --continue
./bloodpi --resume SESSION_ID_OR_PATH
./bloodpi --fork SESSION_ID_OR_PATH

# verification
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood check
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood test
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood build
cd ..
python3 tests/acceptance/cli_acceptance.py
python3 tests/acceptance/tui_pty_acceptance.py
python3 tests/acceptance/check_parity_integrity.py
```

Inside the TUI: `/help` for commands, `/model` model picker, `/provider` providers/local presets/discover, `/settings` settings, `/sessions` browsing/rename/fork/delete, `/tasks` background subagents, `/thinking` reasoning toggle.
