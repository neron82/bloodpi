# Bloodpi Configuration Reference

Primary effective behavior is defined by `Config` (`bloodpi/config.blood`) and inspected with `bloodpi config --provenance`, `bloodpi settings list`, and the TUI `/settings` panel.

## CLI commands

| Command | Purpose |
|---|---|
| `bloodpi` | Interactive TUI; default config `~/.bloodpi/config.json`, fresh timestamped session under `~/.bloodpi/sessions/` |
| `bloodpi --config PATH ...` | Explicit target config for launch/tui/agent/settings |
| `bloodpi config [PATH] [--provenance]` | Print effective config JSON; `--provenance` adds active profile, profile keys, layers, and per-setting origin codes |
| `bloodpi settings [PATH] list [--advanced] / get ID / set ID VALUE / reset ID` | Inspect/edit settings; origin codes `default/config/project/global/profile/env`; target-only atomic writes |
| `bloodpi profile [CONFIG_PATH] <list|show NAME|use NAME|create NAME [--extends BASE] [--settings JSON]|set NAME SETTING VALUE|delete NAME|duplicate SRC DEST|validate>` | Manage user profiles |
| `bloodpi agents [CONFIG_PATH] <list|show NAME|create NAME [--extends BASE] [--settings JSON]|set NAME SETTING VALUE|delete NAME|duplicate SRC DEST|validate>` | Manage agent profiles |
| `bloodpi prompt [CONFIG_PATH] [--sections] [--json]` | Print assembled system prompt or section byte diagnostics |
| `bloodpi migrate-omp [--from DIR] [--to CONFIG_PATH] [--apply] [--force]` | Read-only OMP translation; dry-run by default |
| `bloodpi replace-model CONFIG_PATH FROM TO [--yes]` | Batch model replacement across config/profile references |
| `bloodpi providers CONFIG_PATH <discover\|refresh> [--save]` | `discover` probes local providers and implicit local engines; `refresh` probes every configured provider (local + cloud) and implicit local engines |
| `bloodpi settings-tui CONFIG_PATH` | Standalone interactive settings editor |

### Config discovery

From `bloodpi --help`: built-in defaults < global file (`~/.bloodpi/config.json`) < project layer (`~/.bloodpi/projects/<cwd-slug>/config.json`, slug from `$PWD`) < the launch target (`--config`, `HARNESS_CONFIG_PATH`, or a command `CONFIG_PATH` argument) < `HARNESS_*` environment variables. Missing global/project files are inert; a malformed layer fails closed. XDG variables are never consulted.

### TUI inspection

`/settings` grouped overlay (`/` begins search, Enter commits the filter, Esc cancels), `/model` picker (sorted by provider; auto-polls local providers; warns when the active profile overrides a file-level model pick), `/effort` reasoning-effort picker and direct/next/prev/status forms, `/model refresh` and `/provider refresh` (manual refresh for all configured providers), `/provider` pickers/local presets/discover, `/profiles` picker/use, `/agents`, `/roles`, `/prompt` diagnostics, `/sidebar` (or `Ctrl+B`) session list with current-session highlight, and UNIX-style `Tab` file/folder path completion in the composer; the header and `/status` show the active profile and reasoning effort.

### Examples

Reference examples ship under `bloodpi/config-examples/`: `minimal-local.json`, `advanced-local.json`, plus `prompts/` and `instructions/` subdirectories. Relative `system_prompt_file`/`context_files` paths resolve against the directory of the config file they are copied beside.

## Settings table (schema IDs and env overrides)

The complete machine-readable list is `settings_schema.blood:all_settings()` and `config.blood:config_env_overrides()`. Core groups:

**Models & Providers:** `provider`, `provider_url`/`providers.local_endpoint`, `model`, `context_window`, `max_tokens`, `temperature`, `top_p`, `seed`, `stop`, `reasoning_effort` (`off|minimal|low|medium|high|xhigh|max`; `off` is sent on the wire as `none`; the TUI `/effort` switch persists it and clears a masking model-profile override), `request_params`, `provider`/`active_provider`, `providers`, `models`, `advisor_enabled`, `advisor_model`. Provider kinds include local engines (`ollama`, `llama_cpp`, `lm_studio`, `vllm`), `openai_compatible`, `openai`, `openrouter`, and `openai_codex` (ChatGPT/Codex Responses API with OAuth bearer). Models are scoped by `(provider, id)`, so the same wire id can exist under multiple providers; picker values use `provider/id`.

**Agents & Subagents:** `active_profile`, `profiles`, `agents`, `default_agent`, `task_profiles`, `task_profiles.default_profile`, `subagent_model`, `system_prompt_override`, `system_prompt_append`, `system_prompt_file`, `system_prompt_append_file`, `prompt_context_enabled`, `context_files`, `context_disabled`.

**Context & Compaction:** `compaction_enabled`, `compaction_threshold` (`compaction_threshold_percent`), `compaction_reserve` (`compaction_reserve_tokens`), `compaction_output_reserve` (`compaction_output_reserve_tokens`), `compaction_template_overhead_tokens`, `compaction_model`, `compaction_kv_aligned` (`HARNESS_COMPACTION_KV_ALIGNED`; opt-in same-model live-prefix replay with independent-summary fallback), `checkpoint_enabled` (`HARNESS_CHECKPOINT_ENABLED`; the gated `checkpoint`/`rewind` tools write schema-versioned session-journal markers; rewinding truncates the live conversation to the last checkpoint and appends a rewind report).

**Tools & Files:** `max_output_bytes`, `read_default_limit`, `read_line_numbers`, `edit_mode`, `thinking_display` (`minimal|full`; `minimal` replaces each thinking block with a Thinking... indicator plus a spinner, `full` shows the complete thinking text), `web_search_enabled`, `web_search_searxng_url`, `github_enabled`, `gitlab_enabled` (the `gitlab` tool, `HARNESS_GITLAB_ENABLED`: glab CLI adapter for projects, issues, merge requests, search, and CI pipelines; the binary must be on PATH; checkout/push ops report an explicit unsupported error), `ast_grep_enabled`, `ast_edit_enabled` (`HARNESS_AST_EDIT_ENABLED`; structural multi-file AST rewrites through the external ast-grep CLI; the binary must be on PATH), `lsp_enabled`, `debug_enabled`, `jobs_enabled` (`HARNESS_JOBS_ENABLED`; owner-scoped background job list/collect/cancel), `goal_enabled` (`HARNESS_GOAL_ENABLED`; persistent per-session goal mode and hidden goal tool, default `true`), `ask_enabled`, `memory_enabled`, `manage_skill_enabled` (`HARNESS_MANAGE_SKILL_ENABLED`; create/update/delete managed `SKILL.md` files under the skills root), `context_management_enabled` (`HARNESS_CONTEXT_MANAGEMENT_ENABLED`; the `context_notes`/`new_context` session-journal tools plus the system-prompt context-notes injection; notes stop being injected after a reset boundary; `new_context` forces a compaction rollover when compaction is available), `custom_tools`, `tools_enabled`, `tools_disabled`, `skills_dirs`, `skills_enabled`, `skills_disabled`, `grep_context_before`, `grep_context_after`.

**Performance & Network:** `timeout_ms`, `timeout_connect_ms`, `timeout_headers_ms`, `timeout_first_event_ms`, `timeout_idle_ms`, `timeout_stream_total_ms`, `timeout_tool_ms`, `workers`, `retry_attempts`, `retry_max_delay_ms`.

**Security:** `api_key_env`, `api_key_file`, `allow_http`, `allow_private_ips`, `tool_approval`.

**Advanced:** `max_turns` (0 = unlimited, default; positive = hard cap per prompt), `session_path`, `config_version`.

### Subagent, recovery, and jobs inputs

- `task.outputSchema` is a JSON string describing the structured result contract. It is validated for foreground and background results; unsupported schema keywords fail closed.
- `task.isolated` (and batch-item `isolated`) opts into a detached Git worktree. Failed or conflicting runs preserve the worktree and patch instead of applying them blindly.
- `jobs` accepts `action: list|collect|cancel` and optional `id`. It is available only when `jobs_enabled` is true; service process-tree cancellation remains with `o2ctl services stop`.
- Recovery records are custom entries in the session journal (`recovery`, `recovery-tool-start`, and `recovery-complete`). They are internal state, not a new user-facing session format.

### Defaults and null/empty behavior
### Defaults and null/empty behavior

- `provider = "openai-compatible"`, `provider_url = "http://127.0.0.1:8080/v1"`, `api_key_env = "API_KEY"`, `max_turns = 0` (unlimited), `workers = 4`, `timeout_ms = 30000`, `timeout_connect_ms/headers_ms = 30000`, `timeout_first_event_ms/idle_ms = 900000`, `timeout_tool_ms = 3600000`, `retry_attempts = 5`, `retry_max_delay_ms = 60000`.
- `edit_mode = "sloppy"`, `thinking_display = "minimal"`, `compaction_enabled = true`, `compaction_threshold_percent = 80`, `compaction_kv_aligned = false`, `jobs_enabled = false`, `goal_enabled = true`, `advisor_enabled = false`, `debug_enabled = true`, `ask_enabled = true`, `web_search_enabled/github_enabled/gitlab_enabled/ast_grep_enabled/ast_edit_enabled/lsp_enabled/memory_enabled/manage_skill_enabled/context_management_enabled/checkpoint_enabled = false`. `checkpoint_enabled` gates the `checkpoint`/`rewind` conversation-state tools (checkpoint marks the state before exploration; rewind truncates back to it and retains a findings report).
- `temperature/top_p/seed` are unset by default. `stop = []`. `tools_enabled = []` means all non-disabled; `tools_disabled` wins; skills filters analogous.
- `system_prompt_override`, `system_prompt_file`, appends, `active_profile`, `default_agent` default to empty (none).
- `api_key_file` is trimmed to a path; the file is read bounded (64 KiB); missing/empty file falls through to env key name.

### Env overrides

`HARNESS_*` variables read by `Config.with_env`: provider/URL/model, API key env/file, HTTP/private-IP grants, session path, edit mode (`HARNESS_EDIT_MODE`), thinking display (`HARNESS_THINKING_DISPLAY`; only `full` enables full thinking blocks, anything else resolves to `minimal`), tool gates (`HARNESS_GITLAB_ENABLED`, `HARNESS_AST_GREP_ENABLED`, `HARNESS_AST_EDIT_ENABLED`, `HARNESS_MANAGE_SKILL_ENABLED`, `HARNESS_CONTEXT_MANAGEMENT_ENABLED`, `HARNESS_CHECKPOINT_ENABLED`, …), search URL, approval JSON, context/output limits, timeout/retry knobs, system prompt/append/file, `HARNESS_PROFILE`, `HARNESS_DEFAULT_AGENT`, `HARNESS_REASONING_EFFORT`, `HARNESS_TEMPERATURE`, `HARNESS_TOP_P`, `HARNESS_SEED`, `HARNESS_ADVISOR_ENABLED` (parsed with the `parse_advisor_toggle` vocabulary only: `on`/`true`/`off`/`false`, case-insensitive; `1`/`yes` are not accepted). The drift test in `settings_schema.blood` requires schema env names and `config_env_overrides()` to stay aligned.

### Secrets and redaction

- Prefer `api_key_file` or `api_key_env`; never put literal keys in profile settings or provider `headers`.
- An `openai_codex` provider's `api_key_file` may be either a plain bearer token or an OAuth credential JSON object (`access`, `refresh`, `expires` in ms, `accountId`, …). Expired access tokens are refreshed against `auth.openai.com/oauth/token` and written back to the same file; keep the file mode `0600`.
- Local providers and loopback `openai_compatible` endpoints are polled automatically against `/v1/models`; configured providers use their `headers` plus resolved bearer credential for discovery too.
- `bloodpi config --provenance` and TUI settings redact sensitive header values (names containing `authorization`/`token`/`secret`/`cookie`/`api-key`/`apikey`, plus standalone `key` or `-key`-suffixed names); key contents are never printed.
- Migration never writes literal OMP keys; `!cat PATH` translates to `api_key_file`, uppercase env name to `api_key_env`, other forms are reported.

See `CONFIGURATION_ARCHITECTURE.md`, `PROFILE_GUIDE.md`, `OMP_MIGRATION_GUIDE.md`, and `CONFIGURATION_PARITY_MATRIX.{md,json}` for full semantics and evidence.
