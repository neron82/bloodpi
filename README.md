<p align="center">
  <img src="assets/bloodpi-banner.png" alt="Bloodpi — Crimson terminal launch banner" width="100%">
</p>

# Bloodpi

> **Blood work** for your coding agent: a fast, local-first agent harness rewritten in Blood — same practical workflows as Oh My Pi (OMP), with a much smaller body count and a stronger pulse.

Bloodpi is a behavioral-parity rewrite of OMP in the Blood language. It ships as one native binary, keeps its configuration and sessions under `~/.bloodpi/`, and preserves OMP's everyday CLI, TUI, session, provider, profile, tool and agent workflows while cutting startup, memory and turn latency. The name is a bloodline joke: it is OMP's circulatory system, rebuilt with thinner blood and faster clotting.

Reference implementation: **OMP v19.8.12** (`omp/19.8.12`).
Current package: **Bloodpi 0.2.0**.

## Blood ritual: build and run

Requirements: a Blood compiler (`blood` on `PATH`, or `$HOME/.blood/bin/blood`) and a POSIX-like Linux environment.

```sh
git clone https://github.com/neron82/bloodpi.git
cd bloodpi
blood build          # builds the native ./bloodpi binary
./bloodpi            # launches the TUI with defaults; no extra flags needed
./bloodpi --cwd /path/to/project   # launch in a specific project directory
```

The default launch is the interactive TUI. Common one-liners:

```sh
./bloodpi "fix the failing test"
./bloodpi --continue                 # resume the newest saved session
./bloodpi --resume PATH              # resume a session path or selector
./bloodpi --session=PATH             # OMP-compatible alias; long value flags accept "="
./bloodpi --print -o json "summarize README.md"
./bloodpi --print @README.md "summarize the attached file"
./bloodpi completions bash   # also: zsh, fish
printf 'list the project files' | ./bloodpi --print
printf 'raw context' | ./bloodpi --print "summarize the input"  # both reach one turn
./bloodpi --config config.json       # use the shipped generic config explicitly
```

Copy `config.json` to `~/.bloodpi/config.json` (or pass `--config`) and replace the generic local placeholder endpoint/model/key names with your local setup. `config-examples/minimal-local.json` and `config-examples/advanced-local.json` show local-only and profiles/agents/task-profile setups; they load directly with `./bloodpi config <path>`.

Bare launches accept `@path` arguments for UTF-8 text files (1 MiB total). A missing or unreadable attachment stops the launch before a provider request. Put a literal `@word` after `--` to pass it as prompt text instead.

The binary is intentionally ignored by git; build it after cloning. `blood build` is a one-command transfusion from source to executable.

## Blood work: measured speed

Measured on Linux x64 against OMP `omp/19.8.12`, clean environment, warm cache, deterministic local OpenAI-compatible SSE stub (no real inference or network). Medians; full methodology, raw samples and caveats in `docs/PERFORMANCE.md` and `benchmarks/results.json`.

| Benchmark | OMP | Bloodpi | Bloodpi advantage |
|---|---:|---:|---:|
| Process startup (`--version`) | 21.04 ms | 2.56 ms | **8.2× faster** |
| TUI launch → composer ready (PTY) | 1132.75 ms | 5.36 ms | **211× faster** |
| Direct `read` tool call (2000 lines) | 213.67 ms | 4.90 ms | **43.6× faster** |
| Headless agent: one text turn | 431.16 ms | 7.36 ms | **58.6× faster** |
| Headless agent: text + tool-call round trip | 491.65 ms | 51.76 ms | **9.5× faster** |
| Peak RSS: direct `read` tool | 191,536 KiB | 21,864 KiB | **8.8× lower** |
| Peak RSS: headless agent (text / tool) | 278,120 / 282,962 KiB | 21,864 KiB | **12.7× / 12.9× lower** |
| Peak RSS: TUI | 313,864 KiB | 9,100 KiB | **34.5× lower** |
| Built binary size | 403.5 MB | 7.85 MB | **51.4× smaller** |
| Source lines | 2,336,885 | 108,232 | **21.6× fewer** |
| Source files | 6,154 | 136 | **45.2× fewer** |

Bloodpi source: 106,630 `.blood` lines + 1,602 lines of Python DAP broker (`debug_broker.py`), excluding `benchmarks/`, `docs/`, cache and `__pycache__`. OMP source counts `packages/` + `crates/` source files, excluding `node_modules`/`target`/`dist`/`build`/`vendor`/`tests`/`fixtures`.

Reproduce it yourself (requires OMP installed separately for comparison):

```sh
python3 benchmarks/benchmark.py \
  --omp-bin "$(command -v omp)" \
  --omp-src /path/to/oh-my-pi \
  --startup-samples 20 --tool-samples 15 --agent-samples 10 --tui-samples 5 \
  --write-json benchmarks/results.json
```

The benchmark script has a deterministic local stub server and no user config/credential dependency. See `docs/PERFORMANCE.md` for exact per-run statistics and caveats.

## Blood test: verification and parity

Current verification snapshot (current checkout):

```sh
BLOOD_NO_VERDICT_CACHE=1 blood check   # ok
BLOOD_TOOLCHAIN=0.0.24 BLOOD_NO_VERDICT_CACHE=1 blood test    # 1886/1886 passed
BLOOD_NO_VERDICT_CACHE=1 blood build   # ok
python3 tests/acceptance/cli_acceptance.py      # 68/68 passed
python3 tests/acceptance/tui_pty_acceptance.py  # 63/64 passed; flow-box-edit also fails on unmodified HEAD
python3 tests/acceptance/check_parity_integrity.py  # ok: 198 capability rows
```

Parity is tracked by two independent inventories, both shipped in `docs/`:

| Inventory | Total | Verified parity | Intentional deviations / improvements | Explicitly out of scope | Missing / unverified |
|---|---:|---:|---:|---:|---:|
| Behavioral (`BEHAVIORAL_PARITY_MATRIX.{md,json}`) | 198 | 138 | 45 | 15 | 0 |
| Configuration (`CONFIGURATION_PARITY_MATRIX.{md,json}`) | 46 | 40 | 4 | 2 | 0 |

**In-scope complete: 183 / 183 behavioral capabilities and 44 / 44 configuration capabilities.** Only verified parity and verified intentional deviation/improvement count as complete; the 15 + 2 out-of-scope rows carry documented reasons. See `docs/FEATURE_PARITY.md`, `docs/VERIFICATION.md`, `docs/PARITY_VERIFICATION_REPORT.md`, and `docs/CONFIGURATION_VERIFICATION_REPORT.md`.

## Blood is thicker than YAML: configuration

One canonical, versioned JSON configuration lives at `~/.bloodpi/config.json` (or `$HARNESS_CONFIG_PATH` / `--config PATH`). No YAML, no per-feature config-file sprawl:

```text
~/.bloodpi/
├── config.json                         # global config (default launch target)
├── prompts/                            # referenced system prompt files
├── history.jsonl                       # global prompt history shared across sessions
├── projects/<cwd-slug>/config.json     # optional central project override
└── sessions/<timestamp>/               # one folder per session, timestamp = start
    └── session.jsonl                   # append-only journal
```

Precedence (low → high): built-in defaults < global < project < explicit target < active user-profile chain < default agent chain < `HARNESS_*` env < launch flags. Named collections (`providers`/`models` by id, `profiles`/`agents`/`task_profiles` by name, `model_prices` by model) merge by identity across layers; unnamed arrays replace wholesale; `disabled: true` entries are tombstones (their own validation is skipped, but referencing a disabled profile/agent fails closed). Missing global/project files are inert; malformed files fail closed with location/field diagnostics.

- **Profiles and agents**: `profiles[]` and `agents[]` are named, inheritable (`extends`) overlays validated against the same schema; `active_profile` / `default_agent` select them. Use `bloodpi profile ...` and `bloodpi agents ...` CLI verbs or `/profiles` and `/agents` in the TUI.
- **Local providers first-class**: named providers, custom endpoints, API-key env/file references, Codex OAuth credential files, custom headers, multiple models per provider, aliases, context/output limits, reasoning effort, request params, retries and timeouts all live in the same config. The model selector is a collapsible provider/model tree (Up/Down to move, Left/Right or Tab to collapse/expand, Enter to descend) that live-refreshes rosters when the picker opens: the configured current provider is probed against `/v1/models` and implicit local engines are probed too, while other provider groups stay intact and a failed or empty probe never wipes the list. `/provider refresh` (or `/model refresh`) manually refreshes every configured provider plus implicit local engines. `/provider discover` persists local discovery results.
- **Bulk model replacement**: `bloodpi replace-model CONFIG_PATH FROM TO [--yes]` rewrites matching model references across profiles, agents, task profiles, compaction/advisor/subagent assignments and defaults, with preview and validation.
- **Advisor off by default**: global persistent switch; re-enable explicitly with `advisor ... on` or `settings set advisor_enabled true`.
- **KV-aligned compaction (opt-in)**: set `compaction_kv_aligned` or `HARNESS_COMPACTION_KV_ALIGNED=1` to replay the live prompt/tool prefix for same-model compaction. Different compaction models and unsafe alignments retain the independent summarizer.
- **Durable recovery**: interrupted empty requests retry within the retry budget. Tool recovery writes pending/start/completion journal records and refuses to repeat a started call without a complete result set.
- **Structured subagents and jobs**: `outputSchema` validates a bounded JSON Schema subset for foreground and background tasks; `isolated: true` uses a detached Git worktree with explicit patch preservation/apply semantics. Enable the owner-scoped `jobs` tool with `jobs_enabled` or `HARNESS_JOBS_ENABLED=1`.
- **Interactive settings**: `/settings` opens the OMP-style menu with page tabs, section sidebar, effective values, origin tags (`default`/`config`/`project`/`global`/`profile`/`env`), provenance block, and live search (`/` or start typing). `settings` and `settings-tui` provide the same operations from CLI / standalone TUI.
- **Effective-config inspection**: `bloodpi config PATH --provenance` prints layers, profile keys and per-setting origin codes with redacted credentials.

Full reference: `docs/CONFIGURATION_ARCHITECTURE.md`, `docs/CONFIGURATION_REFERENCE.md`, `docs/PROFILE_GUIDE.md`, `docs/OMP_MIGRATION_GUIDE.md`.

## Pumping through the veins: the TUI

The default `./bloodpi` launch opens a responsive interactive TUI with OMP's information flow and Bloodpi's visual identity:

- **Header**: brand, active model, provider, reasoning effort (when set), active profile, turn number, and KV-fill gauge with cache percentage.
- **Composer**: focused blinking hardware cursor that follows caret-only moves (arrow/Home/End/word/vertical) immediately, multiline drafting with upward expansion/wrapping, `Enter` submit, `Shift+Enter`/`Alt+Enter`/`Ctrl+J` newline, prompt history (`Up`/`Down` from an empty draft, including multiline recalls, `Ctrl+P`/`Ctrl+N`, `Ctrl+R` search), `Tab` UNIX-style file/folder path completion (`src/ma` → `src/main.blood`, `~/Doc` → `~/Documents/`, `/etc/ho` → `/etc/hostname`; ambiguous prefixes extend to the longest common prefix and list candidates) plus `@path` mention completion and slash completion, `Ctrl+B` session list, paste chips (`📄 #N`) preserving full text, kill-ring chords. Drag across draft text to select and copy via OSC 52; Ctrl+Shift+C copies again.
- **Turn control & follow-ups**: prompts have separate queued, injected and processing states. `Esc` during a running turn aborts it promptly — the partial reply is kept, the UI returns to ready, and the next prompt works; it does not cancel later queued instructions. Prompts submitted while the agent is busy are queued, then injected into the live conversation as part of the next request once the current tool batch settles, unless there is no further request or a queued control takes precedence. `Ctrl+C` quits: one press on an empty idle composer; otherwise the first press clears the draft and arms a second press.
- **Restart**: interactive launches remember the last journal per working directory. A configured journal from another workspace is left alone; Bloodpi opens the local session or starts a new one. Explicit resume and headless requests still enforce workspace ownership.
- **Subagents**: open `/tasks` and press Enter to inspect a child transcript without switching sessions. Press `r` to refresh, Esc to return, or `q` to close. Use `/tasks cancel ID` to stop a running background task. Saved child journals remain available after `wait`.
- **Session list**: `Ctrl+B` (or `/sidebar`) toggles a left-hand list of saved sessions beside the transcript, and `/sessions` opens the saved-session picker. The current session is marked `●` and highlighted; `↑`/`↓` move the selection, `Enter` resumes it, a click selects a row and a second click resumes it, `Esc` closes the list. `Delete` then `y` removes the selected journal, but only when it is inactive and has no unsettled background tasks. Narrow terminals (< 72 cols) keep the list hidden so the transcript stays legible.
- **Transcript**: wrapped rows, visible-tail windowing, live streaming that reveals assistant text line-at-a-time as it arrives (word-boundary flushes keep long single-line paragraphs flowing), OMP-style role-based model-output coloring kept crimson (headings by depth, strong/emphasis crimson-rose, inline code green, fenced code blue with keyword/string/number/function/type/comment syntax hues, links blue, bullets crimson, diff rows green/red, thinking blocks following the reasoning-effort ink ladder, tool cards on pending/success/error surfaces), `PgUp`/`PgDn`/`Ctrl+Home`/`Ctrl+End` and mouse-wheel scrolling, mouse drag selection with OSC 52 auto-copy.
- **Tool flow**: completed tool calls render as full-width bordered boxes with blank-line separation, action title, input preview (`$ command`, path/edit preview), `Output` section and timed footer; edit/write calls use a distinct double-line box on the raised surface, ordinary calls use rounded single-line boxes on the sunken surface. Resumed transcripts reconstruct the same boxes from assistant calls + tool results.
- **Settings menu**: page tabs (Models · Agents · Context · Tools · Perf · Security · Advanced), section sidebar, effective values/origin tags, provenance description, choice submenus, text editors, reset-to-default (`Ctrl+D`), advanced toggle (`Ctrl+A`), and live search.
- **Slash commands**: `/help`, `/model`, `/provider`, `/effort`, `/settings`, `/sessions`, `/sidebar`, `/new`, `/clear`, `/compact`, `/status`, `/tools`, `/skills`, `/agents`, `/roles`, `/profile`, `/profiles`, `/prompt`, `/advisor`, `/thinking`, `/tasks`, `/retry`, `/commit`, `/usage`, `/plan`, `/goal`, `/mode`, `/mcp`, `/export [PATH]`, `/quit` — plus project custom Markdown commands. `/goal` supports persistent objectives and `set`, `show`, `pause`, `resume`, `drop`, and `budget N|off`.
- **Reasoning effort switch**: `/effort` opens a picker over `off · minimal · low · medium · high · xhigh · max` (plus `(default)`/inherit), `/effort <level>` sets it directly, `/effort next|prev` cycles, `/effort status` reports the effective value. The choice persists as `reasoning_effort` (clearing a masking model-profile override so the wire value really changes) and reaches the provider as `reasoning_effort` (`off` is sent as `none`).
- **Thinking display**: `thinking_display` (`minimal` default · `full`) controls how reasoning renders: `minimal` replaces each thinking block with a `∴ Thinking...` indicator plus a spinner while it streams (settling to a static indicator and replayed per block on resume), `full` shows the complete thinking text. `/thinking on|off|status` overrides the mode for the session, `/status` reports it, and the Tools → Display settings row plus `HARNESS_THINKING_DISPLAY` set the default.
- **Background tasks**: `/tasks` tracks background subagents; Enter or `/tasks cancel ID` requests SIGTERM and reports honestly if nothing was signalled.
- **Todos**: the bottom status line shows closed/total tasks and the next active task; opening a saved session restores its own todo list.

- **Terminal title**: deduped OSC `2` title tracks model/session updates; `HARNESS_NOTIFY` enables OSC 9/777 notifications when desired.

Custom Markdown slash commands are available in completion, help, and dispatch. Project `.omp/commands/` and `.blood/commands/` take precedence over user `~/.bloodpi/commands/` and `~/.omp/agent/commands/`.

## The circulatory system: tools and runtime

Always-advertised tools: `bash`, `read`, `write`, `search` (legacy alias of `grep` for prompt-prefix stability), `edit`, `glob`, `grep`, `todo`, `task`, `wait`, `eval`. When enabled, `jobs` lists, collects, and cancels owner-visible background work. `task` accepts a single prompt or a batch (`context` plus up to 16 `tasks`). Independent foreground tasks run up to the configured `workers` limit, and the report keeps request order. Background tasks can be collected with `wait` or the owner-scoped `jobs` tool. `outputSchema` provides validated structured results, and `isolated: true` opts into Git worktree isolation with explicit merge/preservation behavior. Advertised tool schemas carry per-field documentation, including `bash`'s `timeout` in seconds (1–3600; `0` disables) versus the legacy `timeout_ms` in milliseconds.

Edit behaviour is controlled by `edit_mode` (or `HARNESS_EDIT_MODE`): `sloppy` (default; uses an `@@:open` script), `hashline` (uses read tags with PUT/CUT), `patch` (takes a `path` plus an `edits` array), `replace` (takes `old_string` / `new_string`), and `apply_patch` (uses a multi-file `*** Begin Patch` envelope).

Config-gated tools activate only when enabled: `web_search` (keyless SearXNG or Hacker News; cloud/grounded refused), `github` (`gh` CLI adapter; PR writes explicit unsupported), `gitlab` (`glab` CLI adapter for projects, issues, merge requests, search, and CI pipelines; checkout/push ops report an explicit unsupported error), `lsp` (stdlib server discovery), `debug` (28-action DAP debugger via Python broker, default enabled), `ast_grep` and `ast_edit` (external `ast-grep` CLI; `ast_edit` stages every rewrite through a dry-run pass before writing), `manage_skill` (create/update/delete managed `SKILL.md` files under the skills root), `context_notes`/`new_context` (journal-backed session notes plus forced fresh-context rollover), `checkpoint`/`rewind` (mark conversation state and roll back with a findings report), memory tools (`retain`/`recall`/`memory_edit`/`reflect`/`learn`), and custom tools declared in config.

A project `.mcp.json` is ignored unless `HARNESS_MCP_CONFIG_PATH` explicitly names a trusted config. Its entries can use stdio (`command`/`args`) or Streamable HTTP (`url`, optional `headers`). The latter obeys the same HTTP and private-address policy as providers. Tools appear as `mcp__<server>_<tool>`; `/mcp` lists configured transports, and discovery failures are reported without inventing tool specs.

When enabled, LSP uses its built-in registry unless `HARNESS_LSP_CONFIG_PATH` selects a trusted JSON file, e.g. `{"servers":[{"extensions":["py"],"language":"python","command":"pyright-langserver","args":["--stdio"],"root":"."}]}`; relative `root` and command paths containing `/` are relative to that config, and unmatched extensions still use built-ins.

Bash supports PTY execution, live `notify` patterns, named project-local services with readiness probes/logs/restart/stop/detach, and `o2ctl services` control. Approval policy defaults to auto-run (`yolo`); deny/prompt fail closed without an interactive UI. Large tool outputs spill to `local://<id>.log` artifacts with `:raw` readback. Session journals are bounded append-only JSONL under `~/.bloodpi/sessions/<timestamp>/`. `bloodpi session history PATH` prints the validated raw JSONL (including pre-compaction entries), and `bloodpi session export PATH` produces readable Markdown for the active context.

## Reliability and delegation additions

See [docs/RELIABILITY.md](docs/RELIABILITY.md) for the current recovery, cache-alignment, structured-subagent, job-registry, isolation, and completion contracts. The older parity matrices remain a historical OMP v19.8.12 inventory, not a list of missing features in this checkout.

## Cold-blooded deviations: local-first scope

Bloodpi deliberately refuses or omits some OMP surfaces rather than faking them:

- **Providers**: OpenAI-compatible local/cloud kinds and the OpenAI Codex Responses wire (`openai_codex`, OAuth credential JSON with automatic token refresh) are supported; Anthropic and Google wire protocols are explicitly refused before requests are built. No encrypted SQLite/account-pool credential store.
- **Web search**: keyless SearXNG or Hacker News Algolia only; cloud/grounded providers refused.
- **Images**: `@path` attachments are text-only; no image, audio, or document conversion pipeline.
- **MCP**: stdio and Streamable HTTP initialize and close a session per operation. Legacy standalone SSE, OAuth, and persistent MCP sessions are not implemented.
- **Debug**: Python-hosted project-local DAP broker (`debug_broker.py`) with one active session; socket-only adapters and custom `dap.json` definitions refused explicitly.
- **Services**: project-local `.blood/services` records and util-linux `script` PTY; `restart` reuses command/cwd/PTY but not readiness conditions.
- **`find`**: not faked with a static search; OMP's model-driven `find` remains out of scope.
- **Compaction/advisor**: concrete-request validation against effective context limits; advisor defaults off and performs one review per run.
- **Subagents**: task profiles, agent roles, model routing, parallel foreground batches, background tracking/cancel, structured `outputSchema`, and opt-in Git worktree isolation are implemented. OMP speculative, steps, and IRC batch modes remain out of scope.
- **External CLI tools**: `github`/`gitlab`/`ast_grep`/`ast_edit` delegate to `gh`/`glab`/`ast-grep` on PATH and report an honest install error when the binary is missing; `grep` resolves `ripgrep` the same way.

Full list with row-level evidence is in `docs/BEHAVIORAL_PARITY_MATRIX.md` and `docs/CONFIGURATION_PARITY_MATRIX.md`.

## Transfusion: migrating from OMP

Existing OMP users can preview and apply a semantic migration without touching OMP's files:

```sh
bloodpi migrate-omp --from ~/.omp                 # dry run; reports translated/omitted/ambiguous settings
bloodpi migrate-omp --from ~/.omp --apply         # write to ~/.bloodpi/config.json
bloodpi migrate-omp --from ~/.omp --to PATH --force --apply
```

OMP files are read-only; providers, models, aliases, profiles, agent roles, prompts, tool/skill settings, compaction/advisor settings are translated or reported. Credentials are preserved securely or referenced by their existing source and redacted in reports/logs. See `docs/OMP_MIGRATION_GUIDE.md`.

## Bloodline: repository map

```text
bloodpi/
├── *.blood                 # Blood source package (agent loop, TUI, tools, config, sessions…)
├── package.blood           # package manifest
├── debug_broker.py         # Python DAP broker for the debug tool
├── config.json             # generic default config (copy to ~/.bloodpi/config.json)
├── config-examples/        # minimal-local + advanced-local examples, prompts/, instructions/
├── assets/                 # README banner image
├── docs/                   # parity matrices, configuration guides, reports, verification
├── benchmarks/             # benchmark.py + results.json (OMP vs Bloodpi measurements)
├── LICENSE                 # MITNC-1.0 (MIT + NO CLAUDE)
└── tests/acceptance/       # CLI/PTY acceptance harnesses + parity integrity checker
```

No credentials, private model names, or personal model URLs are committed; examples use generic local placeholders (`local-model`, `http://127.0.0.1:8080/v1`, `API_KEY`). The `.blood/` cache, `__pycache__`, `*.key`, `.env`, and built `/bloodpi` binary are git-ignored.

## Blood type: MITNC-1.0 (Non-Claude)

Released under the **MIT + NO CLAUDE License (MITNC-1.0)** — free to use, modify, distribute, and sell, except by Anthropic and its affiliates, agents, and Claude systems. See [LICENSE](LICENSE) for the complete license text and the [MITNC license guide](https://mitnc.com/#text) for the Non-Claude rationale. SPDX identifier: `LicenseRef-MITNC-1.0`.

## Blood donors: acknowledgements

Bloodpi stands on OMP's shoulders — its workflows, tools, session model and local-first lessons — and rejects OMP's configuration sprawl, YAML proliferation and accumulated bloat. The rewrite is a bloodline, not a transplant: same circulation, thinner blood, stronger heartbeat.

*Blood work. Blood test. Blood ritual. Blood is thicker than YAML.*
