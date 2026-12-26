# Configuration Verification Report — Configuration & Profile Architecture Campaign

Date: 2026-12-26

> Current repository snapshot (2026-12-26): `blood test` **1608/1608 passed**, `cli_acceptance.py` **36/36 passed**, `tui_pty_acceptance.py` **38/38 passed**; see `docs/VERIFICATION.md`.
Reference: `oh-my-pi/packages/coding-agent` (OMP v19.8.12) configuration code and docs
Implementation: `bloodpi/` (`bloodpi`), canonical config `~/.bloodpi/config.json`
Companion docs: `CONFIGURATION_ARCHITECTURE.md`, `CONFIGURATION_REFERENCE.md`, `PROFILE_GUIDE.md`, `OMP_MIGRATION_GUIDE.md`, `CONFIGURATION_PARITY_MATRIX.{md,json}`

## 1. Scope and method

Scope: every OMP configuration capability that a local-first harness user can reach — canonical schema, layered scopes/precedence, profiles and agent profiles, provider/model registries, credentials, prompts/context, tool/skill filters, compaction/advisor/runtime tunables, CLI/TUI inspection and editing, and OMP migration. Out-of-scope OMP surfaces (multi-provider fallback chains, OMP compaction strategy algorithms, OAuth/account pools, OMP UI/theme settings) are recorded as `ExplicitlyOutOfScope` with reasons, not silently dropped.

Method, in waves:

1. **Wave 1 — eight parallel independent audits** against live source and the built binary: `CoreConfigAudit`, `ProfilesAudit`, `RuntimeWiringAudit`, `PersistenceMigrationAudit`, `ConfigTestAudit`, `OmpConfigParityAudit`, `CliTuiDiscoverabilityAudit`, `ConfigPerformanceAudit`. Each audit read the OMP reference config/settings/models docs plus the Bloodpi implementation, ran focused tests and real-binary probes, and filed defects rather than assuming parity.
2. **Wave 2 — remediation**: each confirmed defect was fixed in source with a regression test (list in §4), then the full verification stack was re-run against a freshly rebuilt binary.
3. **Closure**: the 46-row configuration matrix (`CONFIGURATION_PARITY_MATRIX.{md,json}`) was finalized; every row carries verification evidence (test names or live probe results). No row is marked complete merely because a field exists.

## 2. Matrix counts (final)

`CONFIGURATION_PARITY_MATRIX.json` — **46 capability rows**:

| Status | Count | Counted complete? |
|---|---:|---|
| VerifiedCapabilityParity | 40 | yes |
| VerifiedImprovement | 4 | yes |
| ExplicitlyOutOfScope | 2 | no (deliberate boundary) |
| Missing / PartiallyImplemented / DefinedButUnused / AccessibleUnverified | 0 | — |

- **In-scope complete: 44 / 44.**
- VerifiedImprovement rows: `cfg.home-state-layout`, `cfg.project-layer` (central `~/.bloodpi` home state, no working-tree pollution), `cfg.mcp-server-config` (external `.mcp.json` boundary instead of in-config `mcp.*`), `cfg.web-search-config` (keyless SearXNG/Hacker News only).
- ExplicitlyOutOfScope rows: `cfg.provider-fallback-chains` (single provider + bounded retry instead), `cfg.compaction-strategies` (single remote-summary strategy; OMP snapcompact/handoff/smolscan omitted and reported by migration).

## 3. Verification commands and results

All run after the last source edit, against the rebuilt `bloodpi/bloodpi` binary (fresh `blood build`):

```sh
cd bloodpi
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood check     # -> ok: check
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood test      # -> 1608 executed, 1608 passed, failed=0 skipped=0 refused=0
BLOOD_NO_VERDICT_CACHE=1 $HOME/.blood/bin/blood build     # -> ok: built bloodpi.main -> bloodpi

cd repository root
BLOODPI_BIN=$PWD/bloodpi/bloodpi python3 tests/acceptance/cli_acceptance.py   # -> 36/36 passed
BLOODPI_BIN=$PWD/bloodpi/bloodpi python3 tests/acceptance/tui_pty_acceptance.py  # -> 38/38 passed
```

PTY acceptance covers slash-help scrolling to `/tasks`, custom-command help, flow-box edit rendering, plan/resume, settings overlay, provider discover, ask/approval, background task cancel, manual and pre-turn compaction, hooks, and cancel recovery.

Fresh-binary config probes (all exit 0 unless noted):

- `./bloodpi config config-examples/minimal-local.json` and `./bloodpi config config-examples/advanced-local.json` load cleanly.
- `./bloodpi --help` lists `profile`, `agents`, `prompt`, `migrate-omp` and the `~/.bloodpi` discovery text.
- `settings list` with an active profile prints the `(profile)` origin tag.
- A disabled-profile tombstone config loads (own validation skipped); referencing a disabled profile fails closed.
- `advisor` with a missing config file prints `cannot read config file: ...` and exits 1.
- Settings-TUI real-PTY probe: `/`, type `max_turns`, Enter → `Filter: max_turns ...` with status `filtering 0 settings for max_turns` (search modal commits; `max_turns` is hidden under advanced, hence 0 matches; the group button is not activated).

Synthetic OMP migration probe: dry-run exits 0 and reports `disabledProviders` as unsupported without writing files; `--apply` writes a config with `model=local-model:high`, `default_profile=default`, compaction threshold 70, and migrated provider/model/task entries; the fresh binary loads the result. An insecure fixture (plain-HTTP non-loopback endpoint + `api_key_file`) is rejected at validation (exit 1, no partial write).

Benchmarks (fresh binary):

```sh
./bloodpi/bloodpi bench --samples 100
# sse-parser 2811.5 ns/op, transcript-window 2789.7 ns/op, prefix-guard 2383.6 ns/op
```

Startup `--version` ≈ 1.98 ms/run; advanced example config load ≈ 4.91 ms/run; `settings list` ≈ 3.46 ms/run (consistent with the earlier ~2.0 ms perf-audit measurement). See `PERFORMANCE_REGRESSION_REPORT.md` for the full picture and remaining opportunities.

## 4. Defects found by audit and fixed (with regression tests)

Config core / merge:

- `model_prices` merged by list index (id→duplicate/first-wins); now merges by `model` identity.
- Settings CLI mislabeled a profile-origin value as `env`; origin now reflects the profile layer.
- Disabled profile/agent tombstones bricked config loading; a disabled entry now skips its own validation, but referencing a disabled `active_profile`/`default_agent`/`extends` target still fails closed.
- Header redaction missed standalone `X-Key`-style names; redaction vocabulary extended (also `key`/`*-key`).
- Provider `retry_attempts` was dead config; now resolved through the provider-profile override (`resolved_retry_attempts`) and bounds transport retries, tested end-to-end.
- Compaction model alias was not alias-aware for context/max-token lookups; aliases now resolve.
- `HARNESS_ADVISOR_ENABLED` parsing was inconsistent across call sites; now one shared `parse_advisor_toggle` vocabulary (`true/false/on/off`, case-insensitive; `1`/`yes` not accepted).
- `--profile NAME` could hijack the default task profile; it now applies the matching user profile chain, with the legacy task-profile fallback only when no user profile matches.
- Task-profile child injection now uses exact profile resolution (consistent with `resolve_subagent_model`); tests added.

Migration:

- `modelRoles.default` no longer left `config.model` empty; it populates the top-level model (and `default_profile`).
- YAML list sections were silently dropped or misparsed as `key: value`; now reported unsupported (`- item` never misparsed).
- `migrate_env_name` now uses `is_valid_env_name`.
- Profile settings no longer duplicate global `providers`/`models` arrays (diff excludes them).
- Provider `api_key_env` validation added; insecure plain-HTTP non-loopback + `api_key_file` fixtures rejected at config validation.
- `--from` explicit path validated (missing path/file → usage error); preflights all prompt reads and rolls back newly created prompts if the config save fails.
- Examples restructured into `config-examples/prompts/` + `instructions/` and load correctly.

CLI/TUI discoverability:

- Help/config discovery text corrected to `~/.bloodpi` and now lists `profile`/`agents`/`prompt`/`migrate-omp`/`--force`.
- `settings set active_profile` missing-value case now surfaces the validation message.
- Advisor CLI errors are printed (not swallowed); empty profile list has an explicit message.
- TUI `/model` warns when the active profile masks a file-level model pick.
- Settings-TUI search/edit modal hides buttons so Enter commits the filter instead of activating a group button.
- PTY harness scrolls the help overlay and honors `BLOODPI_BIN`.
- `replace-model` validates the proposed config before the atomic write.

Coverage: tests added for defaults snapshot, missing env knobs, sampling-range fallback, replace-model candidate validation, and disabled-server MCP filtering.

## 5. Verified end-to-end workflows

Each workflow below was exercised through real binary/PTY runs or focused integration tests during the campaign:

- **Fresh defaults**: zero-argument launch resolves `~/.bloodpi/config.json`; missing default file is inert; malformed layer fails closed with its path.
- **Scopes/precedence**: defaults < global < project (`~/.bloodpi/projects/<cwd-slug>/config.json`) < explicit target < active profile chain < default agent chain < `HARNESS_*` env < launch overrides; `config --provenance` reports layers and per-key origins; named collections (`providers`/`models` by id, `profiles`/`agents`/`task_profiles` by name, `model_prices` by model) merge by identity while unnamed arrays replace.
- **Profiles**: create/extends chain with cycle detection, `use` persists `active_profile` and applies on the next prompt, prefix guard re-anchors on model/provider change, `/profiles` picker, `--profile NAME` launch override, disabled tombstones.
- **Agent profiles**: `agents[]` with `extends`, `default_agent`, task-profile `agent` routing into isolated child config; subagent child receives the resolved profile+agent chain.
- **Provider requests**: provider registry (id/kind/base_url/headers/timeout/retry/disabled), key cascade (provider file → global file → provider env → global env), redacted display, `request_params` merge with protocol-key protection, sampling/reasoning qualifiers reaching the wire.
- **Prompts/context**: base override/file/built-in, appends, ancestor `AGENTS.md`/`CLAUDE.md`/`RULES.md` discovery with caps, `prompt --sections`/`--json` diagnostics, `/prompt` in TUI.
- **Tools/skills**: `tools_enabled`/`tools_disabled` canonicalized against aliases, dispatch refuses disabled tools; `skills_dirs`/enabled/disabled filter catalog and `skill://` readback.
- **Compaction**: threshold/reserve/template-overhead validation against the actual request budget, alias-aware compaction model, manual `/compact` and live pre-turn compaction PTY-verified.
- **Advisor**: default-off master switch, `parse_advisor_toggle` env vocabulary, precedence (switch/env/profile/session), one bounded review per run.
- **CLI overrides**: `--model`/`--provider` (headless), `--max-turns`, `--system-prompt`, `--append-system-prompt`, `--yolo`, `--profile` — in-memory, re-applied after TUI reload, never persisted.
- **TUI**: `/settings` grouped overlay with search commit/cancel, `/model`/`/provider` pickers + local presets + discover, `/profiles`, `/agents`, `/roles`, `/prompt`, active-profile display in header/`/status`, profile-masking warning.
- **Migration**: dry-run/apply/force semantics, credential translation (`!cat`→`api_key_file`, env names validated), prompt copying, omission reporting, validation-before-write.
- **Examples**: `config-examples/minimal-local.json` and `advanced-local.json` (plus `prompts/`, `instructions/`) load with `bloodpi config <path>`.

## 6. Remaining limitations / boundaries

Deliberate local-first boundaries (recorded in matrix rows, not defects):

- **Single-provider routing**: no multi-provider fallback chain engine; bounded retry with provider-level overrides instead (`cfg.provider-fallback-chains`, ExplicitlyOutOfScope).
- **Single compaction strategy**: remote transcript summary only; OMP `snapcompact`/`handoff`/`smolscan` omitted and reported by migration (`cfg.compaction-strategies`, ExplicitlyOutOfScope).
- **Approval policy subset**: OMP `approvalKeys`/`restrictedFolders`/bash-pattern rules/interceptors not ported; core approval modes and per-tool policy are wired (`cfg.tool-approval-policy`).
- **MCP config boundary**: project `.mcp.json` external resource (stdio one-shot; no HTTP/SSE/OAuth, no in-config `mcp.*` tuning) (`cfg.mcp-server-config`, VerifiedImprovement).
- **Web search**: keyless SearXNG + Hacker News only; no exa/credentials/tuning settings (`cfg.web-search-config`, VerifiedImprovement).
- **No OAuth/account pools**, no encrypted credential store; file/env key references only.
- **Vision**: `supports_vision`/`vision_model` metadata accepted for future adapters; no image pipeline.
- **OMP UI/theme/keybinding settings** not reproduced.

Performance-audit findings that remain **future work** (measured as non-regressions; not implemented):

- Redundant layered config loads per launch/TUI prompt (2–4 passes over the same layers).
- Per-prompt enabled-MCP-server spawns when `.mcp.json` exists.
- `validate_profiles` is O(profiles × chain × config size); `config_field_text` lookup overhead.
- No cross-process config write lock; atomic-write/fsync tradeoff unexamined.

Measured startup and config-load times remain fast (§3); none of the above is a regression.

## 7. Transition guidance

- Coming from OMP: run `bloodpi migrate-omp --from ~/.omp [--to PATH]` (dry-run first), review the Migrated/Translated/Omitted/Unsupported/Needs-decision lists, then `--apply` (add `--force` to overwrite an existing target). OMP files are never modified. See `OMP_MIGRATION_GUIDE.md`.
- User workflows → `profiles[]` with `extends`; agent roles → `agents[]` + `default_agent`/task-profile `agent`. See `PROFILE_GUIDE.md`.
- Day-to-day inspection: `bloodpi config [PATH] [--provenance]`, `bloodpi settings list`, `/settings`, `/roles`, `/prompt`. Full key list and env overrides: `CONFIGURATION_REFERENCE.md`.
- Semantics and precedence details: `CONFIGURATION_ARCHITECTURE.md`. Per-capability evidence: `CONFIGURATION_PARITY_MATRIX.md`.
- Do not add in-scope `Missing`/`PartiallyImplemented` rows without audit evidence; the matrix closure above is the honest baseline.