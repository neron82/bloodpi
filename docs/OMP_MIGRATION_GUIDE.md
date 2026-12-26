# Migrating from OMP to Bloodpi

Bloodpi does not copy OMP's directory tree or overwrite OMP files. Migration is a read-only scan by default and writes only the selected Bloodpi target when `--apply` is passed.

## Command

```sh
# Dry run (default): inspect translation and omissions; writes nothing
bloodpi migrate-omp

# Explicit source/target, still dry run
bloodpi migrate-omp --from ~/.omp --to ~/.bloodpi/config.json

# Apply to a new target (default ~/.bloodpi/config.json)
bloodpi migrate-omp --to ~/.bloodpi/config.json --apply

# Overwrite an existing target only when explicitly forced
bloodpi migrate-omp --to ~/.bloodpi/config.json --apply --force
```

`--from` accepts either `~/.omp` or `~/.omp/agent`, and an explicit `--from` must name an existing directory: a missing path or a file fails immediately with a usage error (exit code 2) rather than producing a silently empty plan. The source is never modified. If the target already exists and `--apply` is given without `--force`, Bloodpi refuses rather than destroying existing configuration.

## Mapping

| OMP source | Bloodpi result |
|---|---|
| `modelRoles.<role>` | `task_profiles` entry per role (`model` mapped selector; provider prefix stripped when it names a migrated provider); `default` becomes `default_profile` and also populates the top-level `config.model`; `advisor` becomes `advisor_model` |
| `advisor.enabled` | `advisor_enabled` |
| `compaction.thresholdPercent`, `enabled`, `model` | `compaction_threshold_percent`, `compaction_enabled`, `compaction_model` (OMP registers no compaction model setting; the raw key is mapped when present — `compaction_model` is a Bloodpi addition) |
| `web_search.enabled`, `searxng.endpoint` | `web_search_enabled`, `web_search_searxng_url` |
| `astGrep.enabled` | `ast_grep_enabled` |
| `memory.backend` (`off`/`none` vs other) | `memory_enabled` (`false`/`true`) |
| `task.maxConcurrency` | `workers` |
| `task.agentModelOverrides.<agent>` | `agents[]` profile with `model`, or merges into an agent definition |
| `retry.maxRetries`, `retry.maxDelayMs` | `retry_attempts`, `retry_max_delay_ms` |
| `defaultThinkingLevel` (non-auto) | `reasoning_effort` |
| `models.yml` providers | `providers[]` with id, base URL, `api_key_env` or `api_key_file`; `http://` endpoints enable `allow_http`/`allow_private_ips` |
| `models.yml` provider/modelOverrides | `models[]` with context/output budgets, vision capability metadata, provider binding |
| `~/.omp/agent/SYSTEM.md` | copied to `<target-dir>/prompts/SYSTEM.md`; `system_prompt_file` set relative to target |
| `~/.omp/agent/APPEND_SYSTEM.md` | copied to `<target-dir>/prompts/APPEND_SYSTEM.md`; `system_prompt_append_file` set |
| `~/.omp/agent/skills/` | referenced read-only in `skills_dirs` (not bulk copied) |
| `~/.omp/agent/agents/*.md` | parsed frontmatter/body into `agents[]` profiles (`model`, `tools_enabled`, `system_prompt_override`) |
| `~/.omp/profiles/<name>/agent/config.yml` | translated into user `profiles[]` via a validated Config diff that excludes the `providers`/`models` arrays (those stay global); select with `active_profile`/`--profile` |

### Credential handling

- `apiKey: "!cat /path/to/key"` becomes provider `api_key_file: "/path/to/key"`.
- `apiKey: "ENV_VAR_NAME"` becomes provider `api_key_env: "ENV_VAR_NAME"`. Env names are validated with the same `is_valid_env_name` rules as Bloodpi config (letters, digits and underscore; must not start with a digit).
- Migrated providers keep Bloodpi's bearer policy: a cloud provider carrying `api_key_env`/`api_key_file` over a plain-HTTP non-loopback endpoint is refused (`InsecureBearer`) unless HTTP is explicitly allowed; local providers must be loopback.
- Literal key values are **never written** to the Bloodpi config or printed; they are reported as an omission requiring `api_key_file`/`api_key_env`.
- Other `apiKey: "!command"` forms are reported unsupported rather than executed.
- OMP SQLite/OAuth/account pools are not copied; credential references are preserved where they are file/env based.

### Reported omissions and ambiguities

The dry-run prints separate `Migrated`, `Translated`, `Omitted`, `Unsupported`, `Needs decision`, and prompt-copy lists. Examples reported explicitly:

- OMP compaction strategy lists (`methodOrder`: snapcompact/handoff/smolscan/...) are omitted; Bloodpi remote summary compaction remains.
- `retry.fallbackChains` and fallback policies are unsupported; retry limits/delays are mapped.
- OMP UI-only sections (`display`, `tui`, `composer`, `statusLine`, `codexResets`, `claudeResets`, `theme`, etc.) are omitted.
- Unknown keys/sections are never silently dropped without a report.
- YAML list sections (e.g. `disabledProviders`, `disabledExtensions`) are reported as unsupported; their items are never misparsed as `key:value` settings.
- Generated config is validated before `--apply`; if it fails validation the migration exits non-zero and writes nothing.
- Profile settings are validated on load; if an OMP profile contains unsupported values they appear in the dry-run report.

## Example: your local OMP configuration

```sh
# 1. Preview
cd ~/projects/harness-ultimate/bloodpi
./bloodpi migrate-omp --from ~/.omp/agent --to /tmp/bloodpi-migrated.json

# 2. Inspect translated providers/models/model roles and any omissions
jq '.providers,.models,.task_profiles,.agents' /tmp/bloodpi-migrated.json

# 3. Apply to a new target (or --force over an existing target)
./bloodpi migrate-omp --from ~/.omp/agent --to ~/.bloodpi/config.json --apply
```

After migration, use `bloodpi profile list/use`, `bloodpi agents list`, `/profiles`, `/model`, `/provider`, and `bloodpi prompt --sections` to verify the result. OMP files under `~/.omp` remain untouched.

Reference examples ship under `bloodpi/config-examples/`: `minimal-local.json`, `advanced-local.json`, plus `prompts/` and `instructions/` subdirectories. Their relative `system_prompt_file`/`context_files` paths resolve against the directory of the config file, so copy the examples (with their `prompts/` and `instructions/` folders) beside the config they belong to.
