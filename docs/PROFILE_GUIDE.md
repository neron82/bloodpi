# Bloodpi Profile Guide

Profiles are named, inheritable overlays of the single canonical Config schema. They let you keep distinct workflows (local fast, local deep, review, cloud fallback experiments) without copying the whole configuration or creating separate directories.

## User profiles

### CLI

```sh
bloodpi profile list
bloodpi profile create local-base --settings '{"provider":"local","model":"local-model:low","workers":8}'
bloodpi profile create local-fast --extends local-base --settings '{"temperature":0.2,"tools_disabled":["github"]}'
bloodpi profile show local-fast       # prints resolved effective Config JSON
bloodpi profile use local-fast        # persist active_profile; takes effect next prompt
bloodpi profile set local-fast temperature 0.3
bloodpi profile duplicate local-fast local-fast-copy
bloodpi profile validate
bloodpi profile delete local-fast-copy
```

`profile [CONFIG_PATH] <command>` accepts an optional config path; without one it targets `~/.bloodpi/config.json`. Settings keys are the canonical Setting IDs (same names as `bloodpi settings`), e.g. `model`, `provider`, `temperature`, `top_p`, `system_prompt_override`, `system_prompt_file`, `compaction_threshold`, `advisor_enabled`, `tools_disabled`, `skills_dirs`, `providers`, `models`, `task_profiles`.

### TUI

- `/profiles` or `/profiles list` opens the picker; Enter switches the active profile (persisted).
- `/profiles show NAME` prints the inheritance chain.
- `/profiles use NAME` switches directly.
- `/profiles new NAME [EXTENDS]` creates a profile with empty settings.
- `/profiles delete NAME` removes it (clears `active_profile` if it was active).
- The header and `/status` show the active profile. Switching preserves the current conversation and session, applies on the next prompt, and lets prefix monitoring re-anchor if model/provider changed.
- If the active profile overrides the model, `/model` warns that the file-level pick is masked by the profile (it reports the effective profile-resolved model).
- In `/settings` search, `/` begins filtering; Enter commits the filter, Esc cancels it, and Backspace clears an active filter.

### Inheritance and precedence

- `extends` names one parent profile. Chain resolution is base → child; cycles and missing parents fail closed. A disabled profile is a tombstone: its own `settings` are skipped (not validated, not applied), but referencing a disabled profile or agent — via `extends`, `active_profile`, `default_agent`, or `--profile` — still fails closed.
- A profile's `settings` is deep-merged over the base Config for every listed key; named collections (`providers`, `models`, `task_profiles`, etc.) merge by id/name (`model_prices` by `model`), and `disabled: true` explicitly disables an inherited entry.
- `settings` cannot contain `profiles`, `agents`, `active_profile` or `config_version`.
- For full-file precedence, see `CONFIGURATION_ARCHITECTURE.md`: defaults < global < project < target < active profile < default agent < env < launch overrides.
- `--profile NAME` applies the chain of the matching user profile and sets `active_profile` for the launch; it does not hijack the default task profile. The legacy task-profile default override applies only when no user profile named `NAME` exists.

## Agent profiles

Agent profiles configure heterogeneous roles with the same schema: model/provider, reasoning effort, system prompt override/file, tools/skills allowlists, compaction, limits and permissions (via `tool_approval`). They work as the main agent (`default_agent`) and as subagent roles.

```sh
bloodpi agents list
bloodpi agents create scout --settings '{"model":"local-model:low","tools_enabled":["read","glob","grep"]}'
bloodpi agents create reviewer --extends scout --settings '{"system_prompt_file":"prompts/reviewer.md","tools_enabled":["read","glob","grep","bash"]}'
bloodpi agents set reviewer temperature 0.1
bloodpi agents validate
```

`task_profiles` route a subagent request to a named task profile; its `model`, `agent`, `max_turns` and `workers` fields are applied:

```json
{
  "task_profiles": [
    {
      "name": "scout",
      "model": "local-model:low",
      "agent": "scout",
      "max_turns": 16,
      "workers": 4
    }
  ],
  "agents": [
    {
      "name": "scout",
      "settings": { "tools_enabled": ["read", "glob", "grep"], "reasoning_effort": "low" }
    }
  ]
}
```

When the `task` tool launches a subagent, Bloodpi resolves the task profile, selects its `agent` (otherwise `default_agent`), resolves the profile+agent chain for model routing, and writes a child config with the resolved defaults plus `default_agent` set. The child runs under the agent profile without inheriting the parent session path.

## Prompt override example

```json
{
  "profiles": [
    {
      "name": "research",
      "settings": {
        "system_prompt_file": "prompts/research.md",
        "system_prompt_append": "Cite source files for every claim.",
        "prompt_context_enabled": true,
        "context_disabled": ["CLAUDE.md"]
      }
    }
  ]
}
```

Save `prompts/research.md` beside the config (for `~/.bloodpi/config.json`, that is `~/.bloodpi/prompts/research.md`). Prompt files are bounded at 256 KiB and validated at load.

## Safety notes

- Profile creation/edit validates the merged result before atomically saving the target config.
- Invalid names, cycles, unknown settings, invalid values and missing prompt files fail closed.
- Profile settings never contain secret literals; use `api_key_file`/`api_key_env` and provider headers (redacted in display).
- The active profile is persisted; session/journals are never rewritten by switching profiles.
