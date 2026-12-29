# Bloodpi Configuration Architecture

## Goals

Bloodpi keeps OMP's practical configuration flexibility without reproducing OMP's fragmentation:

- **One canonical configuration source:** `~/.bloodpi/config.json` (JSON, versioned, validated, human-readable).
- **One state root:** `~/.bloodpi/` is analogous to `~/.omp/`, but config, profiles, sessions, prompts and artifacts are not spread across many per-feature files.
- **First-class profiles:** user workflows and heterogeneous agent roles are named, inheritable configuration overlays validated against the same schema.
- **Local-first defaults:** local/custom endpoints, keys from files/env, explicit reasoning/sampling controls and bounded timeouts.
- **Predictable precedence and provenance:** effective values and their origin are inspectable; sensitive header values are redacted.
- **Fail closed:** unknown keys, invalid values, broken inheritance, missing prompt files, and malformed layers are never silently ignored or overwritten.
- **Runtime truth:** a setting is complete only when changing it reaches behavior (wire request, tool registry, prompt assembly, compaction, subagent child config, etc.).

## Canonical layout

```text
~/.bloodpi/
├── config.json                         # primary configuration + profiles/agents/providers/models
├── history.jsonl                       # global composer prompt history (newest entries appended)
├── prompts/                            # referenced system prompt files (SYSTEM.md, APPEND_SYSTEM.md, ...)
├── projects/<cwd-slug>/config.json     # optional central project override layer
└── sessions/<ISO-timestamp>/
    ├── session.jsonl                   # append-only conversation journal
    └── session.jsonl.artifacts/        # spill, interactive, job and isolation artifacts
```

Recovery markers live inside `session.jsonl` as custom entries. The shared job registry is stored as `jobs.json` in the session artifact directory for agents and in the project service root for services. Git worktrees and their patches live below the session artifact directory; they are preserved on failure for recovery.

The TUI composer cycles global prompt history with Up/Down on an empty/single-line draft and Ctrl+R search; older per-session `history.jsonl` files are read as a one-time seed into `~/.bloodpi/history.jsonl`.

Explicit `--config PATH` / `HARNESS_CONFIG_PATH` targets remain supported for automation. Project overrides are stored centrally under the home state root; Bloodpi writes nothing into the project directory by default. `.mcp.json`, hook definitions, skill directories and long prompt files remain separate resources where independent management is useful.

## Schema overview

`Config` is the single typed schema. `@std.Json(deny_unknown_fields: true)` rejects typos and unsupported keys. The major sections are flat JSON keys for compatibility and strict validation:

| Area | Keys |
|---|---|
| Version and routing | `config_version` (1), `provider`, `provider_url`, `model`, `active_provider`, `active_profile`, `default_profile`, `default_agent`, `task_profiles`, `profiles`, `agents` |
| Providers | `providers[]` (`id`, `kind`, `base_url`, `display_name`, `api_key_env`, `api_key_file`, `headers[]`, `request_params`, `timeout_ms`, `retry_attempts`, `disabled`); kinds include local engines, `openai_compatible`, `openai`, `openrouter`, and `openai_codex` |
| Models | `models[]` (`id`, `display_name`, `aliases[]`, `provider`, `context_window`, `max_output_tokens`, `local`, `temperature`, `top_p`, `seed`, `reasoning_effort`, `supports_tools`, `supports_vision`, `vision_model`, `request_params`, `disabled`) |
| Generation | `temperature`, `top_p`, `seed`, `stop[]`, `reasoning_effort`, `request_params` |
| Prompts/context | `system_prompt_override`, `system_prompt_file`, `system_prompt_append`, `system_prompt_append_file`, `prompt_context_enabled`, `context_files[]`, `context_disabled[]` |
| Tools/skills | `tools_enabled[]`, `tools_disabled[]`, `skills_dirs[]`, `skills_enabled[]`, `skills_disabled[]`, individual tool gates (`ask_enabled`, `web_search_enabled`, `github_enabled`, `ast_grep_enabled`, `lsp_enabled`, `debug_enabled`, `jobs_enabled`, `memory_enabled`), `custom_tools[]` |
| Runtime | `max_turns` (0 = unlimited, default), `max_output_bytes`, `workers`, staged timeouts (`timeout_ms`, `timeout_connect_ms`, `timeout_headers_ms`, `timeout_first_event_ms`, `timeout_idle_ms`, `timeout_stream_total_ms`, `timeout_tool_ms`), `retry_attempts`, `retry_max_delay_ms`, `edit_mode`, `thinking_display`, `read_*`, `grep_*` |
| Compaction | `compaction_enabled`, `compaction_threshold_percent`, `compaction_reserve_tokens`, `compaction_output_reserve_tokens`, `compaction_template_overhead_tokens`, `compaction_model`, `compaction_kv_aligned` |
| Advisor | `advisor_enabled` (default **false**), `advisor_model` |
| Security/auth | `api_key_env`, `api_key_file`, `allow_http`, `allow_private_ips`, `tool_approval` |

`ProviderProfile` and `ModelProfile` entries are strict objects (`deny_unknown_fields`): partial provider/model entries in higher layers may override selected fields or set `disabled: true`, but active entries must validate (URL scheme/loopback/bearer policy, positive context/output budgets, unique ids/aliases).

## Scopes and precedence

Lowest to highest:

1. **Built-in defaults** — `Config.default()`.
2. **Global file** — `$HOME/.bloodpi/config.json`.
3. **Project file** — `$HOME/.bloodpi/projects/<cwd-slug>/config.json` (`PWD`-derived slug; no working-tree config).
4. **Explicit target file** — `--config PATH`, `HARNESS_CONFIG_PATH`, or a command's `CONFIG_PATH` argument; when omitted, the global path is the target (a missing default global file is inert).
5. **Active user profile chain** — `active_profile` (or `HARNESS_PROFILE` selection), applied base → child through `extends`.
6. **Default agent profile chain** — `default_agent` (or a task profile's `agent` in subagent children), applied over the profile-resolved config through agent `extends`.
7. **Environment overlay** — `HARNESS_*` variables (`HARNESS_PROFILE` selects the profile before resolution; remaining env keys overlay after profile resolution).
8. **Launch/session/CLI overrides** — `--model`, `--provider`, `--max-turns`, `--system-prompt`, `--append-system-prompt`, `--profile`, `--yolo`; in-memory only unless a TUI/settings command persists a file.

### Merge rules

- **Scalars** replace the lower value.
- **Turn cap:** `max_turns` defaults to `0` (unlimited). A positive value caps loop turns per submitted prompt; task-profile `max_turns` overrides still apply when positive.
- **Nested JSON objects** deep-merge; higher keys win.
- **Named collections** merge by identity: `providers`/`models` by `id`, `profiles`/`agents`/`task_profiles` by `name`, `model_prices` by `model`. Matching entries deep-merge (higher fields override, lower fields preserved), new entries append, and `disabled: true` explicitly disables an inherited entry. Disabled entries are tombstones: resolution and validation skip them, but referencing a disabled `active_profile`, `default_agent`, or `extends` target still fails closed. Baseline order is preserved.
- **Unnamed arrays** (`stop`, `tools_disabled`, `context_files`, `headers`, etc.) replace wholesale at a higher scope.
- **Profile/agent settings** are a Config-shaped JSON object (`settings: { ... }`) validated by deep-merging the chain over the base Config and strictly decoding/validating the result. `profiles`, `agents`, `active_profile`, and `config_version` are forbidden inside profile settings. Cycles, missing/disabled parents, unknown keys, wrong types, and invalid semantic values fail closed.
- **Explicit clearing** uses empty strings/arrays or `false`/`0` where the setting defines that meaning; disabling named records uses `disabled: true`.
- **Relative paths**: prompt files (`system_prompt_file`, `system_prompt_append_file`) and `context_files` resolve relative to the directory of the config file being loaded; `skills_dirs` paths are used as written (relative paths resolve against process cwd, absolute paths recommended).

## Profiles and agent profiles

A **user profile** is a reusable configuration overlay for a workflow:

```json
{
  "profiles": [
    {
      "name": "local-fast",
      "description": "Local coding with low reasoning latency",
      "extends": "local-base",
      "settings": {
        "provider": "local",
        "model": "local-model:low",
        "temperature": 0.2,
        "tools_disabled": ["github"],
        "compaction_threshold_percent": 75
      }
    }
  ],
  "active_profile": "local-fast"
}
```

An **agent profile** uses the same schema plus `extends` across agent profiles. It can set model/provider, prompt overrides, tools/skills allowlists, reasoning, compaction, limits and any other Config key:

```json
{
  "agents": [
    {
      "name": "scout",
      "description": "Read-only repository explorer",
      "settings": {
        "model": "local-model:low",
        "tools_enabled": ["read", "glob", "grep"],
        "prompt_context_enabled": true
      }
    }
  ],
  "default_agent": "scout"
}
```

Agent profiles are usable as the primary agent via `default_agent` and as subagent roles. A task profile's `agent` now selects a real agent profile; a task profile's `max_turns` and `workers` are applied to the isolated child config. The child receives the resolved profile+agent configuration. This provides the configuration substrate for future multi-agent workflows; it does not claim a fully autonomous multi-agent runtime beyond the existing task tools.

### Profile switching semantics

- Switching `active_profile` from CLI/TUI persists the selection in the target config and takes effect on the **next prompt** (or next headless run). It never rewrites historical session messages.
- The TUI keeps the current conversation/session path and prefix-guard monitor; model/provider changes re-anchor the prefix guard for the next request. System-prompt changes take effect for the next request. `/status` and the header show the active profile.
- Partial/unsafe profile changes are rejected before saving; inherited values can be overridden by the child profile, and named entries can be disabled with `disabled: true`.
- Profiles that rely on unsupported features are still just settings; unsupported wire protocols remain explicitly refused at the provider boundary rather than approximated.

## Model and provider runtime

- Provider resolution: explicit `active_provider`, else the active model's `provider`, else global `provider_url`/`provider`. Disabled providers are skipped.
- API key resolution: provider profile `api_key_file` → global `api_key_file` → provider profile `api_key_env` → global `api_key_env` (source reported as `key_file` / `env` / `missing`). Literal credentials are not stored by migration.
- Provider `headers[]` are attached to outbound HTTP requests; sensitive header values (names containing `authorization`/`token`/`secret`/`cookie`/`api-key`/`apikey`, plus standalone `key` or `-key`-suffixed names) are redacted in display output.
- `temperature`/`top_p`/`seed` resolve as **ModelProfile → Config defaults → absent**; `stop` resolves from **Config only** (`ModelProfile` has no `stop` field); reasoning effort is **model-name `:level` qualifier → ModelProfile → Config `reasoning_effort` → absent**, with `off` normalized to the wire value `none`. The TUI `/effort` switch writes the config default and clears a model-profile value that would otherwise mask the choice.
- `request_params` JSON object merges **Config → provider profile → model profile** into the outbound chat-completions body; protocol keys already present on the base request (`model`, `messages`, `tools`, `stream`, `max_tokens`, sampling fields) win and cannot be overwritten.
- Model aliases resolve to the canonical model id before wire requests and role/profile lookup. `provider-qualified` references are supported as before.
- Provider `timeout_ms` acts as the per-request ceiling override: for buffered requests it replaces the total budget, and for streaming requests it applies to the total phase only when `timeout_stream_total_ms` is unset (otherwise the staged stream-total policy wins); connect/headers/first-event/idle stages always come from config. Provider `retry_attempts` is wired through config resolution (`resolved_retry_attempts`: provider profile override else global) and bounds transport retries. Unsupported wire protocols (Anthropic/Gemini) remain refused before requests (intentional scope boundary).

## Prompt and context assembly

Order of the final system prompt:

1. **Base**: `system_prompt_override` (inline) > `system_prompt_file` (relative to config dir) > built-in prompt.
2. **Append**: inline `system_prompt_append` followed by `system_prompt_append_file` when configured.
3. **Context block** (if `prompt_context_enabled`): discovered `AGENTS.md`/`CLAUDE.md`/`RULES.md` files walking upward from `HARNESS_CONTEXT_DIR` or the config directory, filtered by `context_disabled` (name or path), plus explicit `context_files` (read bounded UTF-8).
4. **Skills catalog**: default skills root (env `HARNESS_SKILLS_DIR` or `skills`) plus `skills_dirs`, filtered by `skills_enabled`/`skills_disabled`.
5. **Memory recall block** when `memory_enabled`.

A complete replacement (`system_prompt_override`/file) replaces the built-in prompt only; set `prompt_context_enabled: false` for strict replacement with no context/skills/memory. Prompt/append/context files are validated at config load and fail closed when missing/unreadable/oversized (>256 KiB for prompt files).

`agent_system_prompt` is the runtime assembly path; `bloodpi prompt [CONFIG_PATH] [--sections|--json]` and TUI `/prompt [full]` display section byte sizes from the same assembler. Context files, skill catalog and memory are injected without mutating stored history, preserving KV-prefix stability for unchanged inputs.

## Tools, skills, compaction, advisor

- `tools_disabled` removes specs and refuses dispatch with an explicit configuration error; `tools_enabled` (when nonempty) is an allowlist. Canonical aliases (`search`→`grep`, `TodoWrite`→`todo`, etc.) are normalized; disabled wins. Individual feature gates (`web_search_enabled`, etc.) and cap/approval logic still apply.
- `skills_dirs`/`skills_enabled`/`skills_disabled` filter both the prompt catalog and `skill://` readback and TUI `/skills`. No disabled skill is advertised or readable.
- Compaction uses the actual translated request against the compaction model's effective context window with output reserve/template overhead (never max-context double counting). `compaction_model` is resolved separately from the main model; it is a Bloodpi addition (OMP registers no compaction model setting). OMP's multi-algorithm strategy list (`snapcompact`/`handoff`/`smolscan`) is intentionally out of scope and reported by migration.
- Advisor remains globally **disabled by default**; `advisor_enabled` explicit true or `HARNESS_ADVISOR_ENABLED` can enable it. `HARNESS_ADVISOR_ENABLED` is parsed with the `parse_advisor_toggle` vocabulary only (`on`/`true`/`off`/`false`, case-insensitive; `1`/`yes` are not accepted). Profile/model assignment alone never enables Advisor.

## Persistence and error handling

- `save_config` ensures the parent directory and uses atomic replacement (`write_atomic`) of the JSON target only. It never writes env/profile-resolved values back into lower layers; settings/TUI edits seed from the raw target file.
- Unknown keys fail JSON decode; semantic validation rejects invalid env names, config version, provider/model URL/policy errors, duplicate scoped model identities or aliases, invalid sampling ranges, malformed raw JSON objects, invalid tools/skills fields, broken profiles and missing prompt files. Duplicate model `id`s are allowed only across distinct providers.
- A malformed or unreadable layer fails closed with a `ConfigLayerError` naming the path; no defaults are silently substituted for a broken file. A missing default global file is inert.
- Launch overrides are in-memory only and re-applied after every TUI reload. `/provider discover` and `/provider refresh` merge discovered models into the raw target config instead of baking env values. Automatic local-provider polling keeps models ephemeral in the picker until selected; model rows and config layers are keyed by `(provider, id)` so duplicate wire ids across providers stay distinct.
- Credentials: key files/env references are preferred; display/provenance redacts sensitive header values and never prints secret contents. Encrypted SQLite/account-pool stores are intentionally not recreated; OpenAI Codex OAuth JSON credentials in a key file are supported and refreshed in place.

## Migration from OMP

`bloodpi migrate-omp [--from DIR] [--to CONFIG_PATH] [--apply] [--force]` performs a read-only scan and dry-run by default. It translates `config.yml`/`models.yml` practical fields, named OMP profiles into user profiles, agent markdown/frontmatter and `task.agentModelOverrides` into agent profiles, and copies `SYSTEM.md`/`APPEND_SYSTEM.md` into `prompts/` on apply. An explicit `--from` must name an existing directory (a missing path or a file fails with a usage error). OMP `modelRoles.default` populates the top-level `config.model` (and the `default_profile` task profile); profile settings diffs exclude the `providers`/`models` arrays (those stay global). Unsupported/ambiguous items are listed; YAML list sections are reported as unsupported rather than misparsed; literal API keys are never copied (env names and `!cat PATH` key-file references are preserved/translated, validated with the same `is_valid_env_name` rules). OMP source files are never modified. Reference examples ship under `bloodpi/config-examples/` (`minimal-local.json`, `advanced-local.json`, plus `prompts/` and `instructions/` subdirectories; their relative `system_prompt_file`/`context_files` paths resolve against the directory of the config file they are copied beside). See `OMP_MIGRATION_GUIDE.md`.

## Intentional deviations and scope limits

- Single JSON file instead of YAML files per feature; no YAML parser requirement for normal use.
- Project overrides stored centrally in home, not in a working-tree `.omp/`.
- OMP's per-subsystem UI/telemetry/keybinding/autolearn/marketplace settings are not reproduced; Bloodpi focuses on harness runtime and local provider configuration.
- Multi-provider fallback chains, OAuth/account pools, OMP compaction strategy algorithms and image/vision sidecar routing are out of scope and explicitly reported rather than approximated. `supports_tools`/`supports_vision` metadata and `vision_model` are accepted for future adapters.
- `.mcp.json`/hooks/skills directories remain independent project/directory resources rather than being inlined into the canonical config.
