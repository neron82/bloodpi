# Bloodpi code audit — read-only findings

Scope: the Bloodpi rewrite of OMP (`~/projects/harness-ultimate/bloodpi`), reviewed against the Blood language skill (`~/projects/blood/skills/blood/SKILL.md`) and its traps reference. Read-only: no repo files were modified during the audit; repros were run under `/tmp/bloodprobe`. Baseline `blood check` passed on the tree as reviewed (14 files had uncommitted changes at audit time).

Findings are ordered by severity. Each entry states the file:line, the mechanism, evidence (reproduced vs. traced), and a suggested fix.

---

## Confirmed bugs

### 1. Path traversal in `session unpack` — writes outside `dest_dir` (high)

`session_ops.blood:544` builds the landing filename from the **untrusted bundle's** embedded journal header timestamp:

```blood
let stamp: str = std.text.replace(header.timestamp, ":", "-")
let stem: str = "${stamp}-${header.id}"
```

`session_ops_name_part_ok` is validated on `header.id` (`session_ops.blood:537`) but **never on `header.timestamp`**. `std.path.join(dest_dir, "${stem}.jsonl")` then yields e.g. `dest_dir/../../../evil-s1.jsonl` for a bundle whose journal header has `"timestamp":"../../../evil"`. `write_atomic` writes a sibling temp + rename, so any path whose parent directory exists is created/overwritten.

**Evidence (reproduced with the real binary):** crafted bundle `b2.json` with journal header `{"type":"session",…,"timestamp":"../../../evil",…}` →
`bloodpi session unpack b2.json dest` returned `rc=0` and wrote `/tmp/evil-s1.jsonl` outside `dest/`.

**Reachability:** `bloodpi session unpack BUNDLE [DIR]` (`main.blood:2148` → `unpack_session_bundle`). The `Forked` branch is safe (`fork_id` is built from the validated `header.id`), but the `canonical`/`Replaced`/`Created` path uses `stamp`.

**Same shape elsewhere:** `import_claude_session` (`session_ops.blood:946`) does `let stamp = replace(timestamp, ":", "-")` on a caller-supplied `timestamp` and joins without `session_ops_name_part_ok`; `create_session`/`new_session_path` (`:161-162`) *do* validate `timestamp`, so the omission on unpack is an inconsistency, not a design choice.

**Fix:** validate `session_ops_name_part_ok(header.timestamp)` (or the produced `stamp`) before the join; for `import_claude_session`, validate `timestamp` the same way.

---

### 2. `utf8_boundary` traps in the TUI and edit tool on non-ASCII input (medium — crash)

Blood string slices trap when a byte index splits a UTF-8 scalar (`references/traps.md:69`). Three sites slice at a fixed byte offset without `floor_char_boundary`:

| Site | Expression | Reachability |
|---|---|---|
| `custom_commands.blood:200` | `line[0..60u64]` in `template_description` | TUI startup: `discover_composer_commands()` (`tui.blood:818`) → `command_from_file` → `template_description`. Any project `.omp/commands/*.md` (or `.blood/commands/*.md`, or user `~/.bloodpi/commands`) whose first non-blank body line is >60 bytes and non-ASCII. |
| `tui_text.blood:953` | `prefix[0u64..j].clone()` in `path_common_prefix` | Tab path completion (`tui.blood:4798` → `composer_complete_path`): `j` is the byte index where two candidate names first differ; two siblings like `é.ts` / `ê.ts` split the scalar. |
| `edit_patch.blood:364` | `s[0..word.len()]` in `ep_keyword` | Model-supplied hunk header via `ep_parse_line_hint` / `ep_top_hint_word` (`edit_patch.blood:862,868`): e.g. `@@ €€` or `@@ line €…`. |

**Evidence (reproduced):** minimal Blood test files under `/tmp/bloodprobe` with copies of the three functions trapped `blood trap: utf8_boundary`:
- `template_description("", "a€€…")` → trap
- `path_common_prefix("", ["é.ts","ê.ts"])` → trap
- `ep_parse_line_hint("€€")` → trap

**Fix:** use `std.text.floor_char_boundary` before slicing (e.g. `let cut = std.text.floor_char_boundary(line, 60u64)`), and for `path_common_prefix` compare/truncate on character boundaries (or iterate `.chars()`/`char_indices()`).

---

### 3. `decode_session_prefix` fallback is dead code (medium)

`session_listing.blood:234-252`: the docstring promises "retries on the complete lines only (cutting at the last newline)" when the 64 KiB listing window cuts a multi-byte sequence. But `cut` is initialized to `n` (`:238`) and **never reassigned** in the loop:

```blood
let n: u64 = view.len()
let cut: u64 = n
let i: u64 = n
while i > 0 {
    i = i - 1
    if view[i] == 10u8 {
        return try { .Some(std.text.from_utf8_slice(view[0..cut])?) } …  // cut == n always
    }
}
```

So the fallback re-decodes the same truncated bytes and always fails (`.None`), and a session journal whose `SESSION_LISTING_HEADER_WINDOW_BYTES` window ends mid-scalar is silently skipped from `list_sessions` (and thus `/sessions`, `session list`, `resolve_session`).

**Evidence (reproduced):** `decode_session_prefix([97,98,99,10,226])` returns `.None` instead of the complete lines.

**Fix:** set `cut = i` (the newline index) inside the loop before returning, i.e. slice `view[0..i]`.

---

### 4. Discovery sends bearer tokens to cleartext non-loopback hosts (medium — security)

`transport.blood`'s `http_request` gates the bearer with `provider_url_safe_for_bearer` (`config_security.blood:160`, refusing `http://` non-loopback hosts). `provider_discovery.blood` never calls it: `probe_provider_models_openai` (`:264`) / `probe_provider_models_codex` (`:271`) resolve `provider_profile_api_key` and pass it to `discovery_get_bytes_with_auth` (`:117`), which attaches `with_bearer(bearer)` unconditionally.

**Reachability:** `bloodpi providers refresh` (`main.blood:963` → `probe_all_provider_models` → `probe_configured_provider_models(config, false)`) and TUI `/provider refresh` (`tui.blood:6403` → `discover_all_provider_models`). For a configured provider with `api_key_file`/`api_key_env` and an `http://` non-loopback `base_url`, the token is sent over cleartext.

**Fix:** apply `provider_url_safe_for_bearer(url, !bearer.is_empty())` in `discovery_get_bytes_with_auth` (or before attaching the bearer), matching the transport policy.

---

### 5. GitHub adapter has no host-trust guard (medium — security)

`gitlab_tool.blood` refuses to send `GITLAB_TOKEN*` to an untrusted host (`gitlab_assert_host_trusted`, `:768`). The GitHub adapter has no equivalent: `github_repo_host(repo)` / `github_parse_repo_ref` take the host from a **model-supplied** `repo` (`host/owner/repo`), and `github_file_read_argv` / `github_search_argv` / `github_run_*` pass `--hostname <host>` (or set `GH_HOST` at `:2914`) while `github_child_env` (`:1020`) preserves `GH_TOKEN`/`GITHUB_TOKEN` (`:31`, `:1018`).

**Evidence:** the installed `gh` honors `GH_TOKEN` for an arbitrary `--hostname` (`GH_TOKEN=fixture-token gh api --hostname evil.example.com …` attempted to connect to `evil.example.com`).

**Fix:** add a `github_assert_host_trusted` mirroring GitLab's (trust `github.com` + configured `GH_HOST`, refuse otherwise when token env is set).

---

### 6. `github_pr_update_argv` positional `pr` is not dash-guarded (low)

`github_tool.blood:694` builds `["pr","edit", pr, …]` with a model-supplied `pr` string. `gh pr edit -x` treats a leading-dash token as a flag (`unknown shorthand flag: 'x'`). `gitlab_tool.blood:1077` explicitly guards `path.starts_with("-")`, but GitHub's `pr`/`repo` positionals do not (`github_repo_view_argv`'s positional `repo` at `:776` likewise).

**Fix:** reject or `--`-separate leading-dash identifiers.

---

### 7. `ast_grep`/`ast_edit` positional `target.base` is not dash-guarded (low)

`ast_grep_build_argv` (`ast_grep_tool.blood:290`) and `ast_edit_build_apply_argv` (`ast_edit_tool.blood:307`) append the model-supplied path as a bare positional to `ast-grep run`. A path starting with `-` is parsed as a flag.

**Fix:** reject leading-dash paths or insert a `--` separator before the positional.

---

### 8. `/provider default` leaves stale endpoint fields (low)

`apply_provider_picker_choice(config, "")` (`tui_pickers.blood:375-378`) clears `active_provider` but leaves `provider_url`/`provider`/`api_key_env` from the previously-selected profile, so "default endpoint" resolves to the old profile's URL rather than the config's `provider_url`.

**Fix:** reset those fields to the config defaults when clearing `active_provider`.

---

### 9. `HARNESS_SESSION_ID` duplicate-env inconsistency (low)

The TUI's `task_patch` sets `HARNESS_SESSION_ID` unconditionally (`tui.blood:5972`) even when `config.session_id` is `""`; `task_exec` (`subagent_tools.blood:1025`) then appends a second `HARNESS_SESSION_ID=<id>` when the inherited value is empty. `Command.env` passes duplicates verbatim (last-wins in the child's `getenv`), while `EnvMap.from`/`get` is first-wins.

**Evidence:** `env -i DUP=first DUP=second` → child sees `second`; `EnvMap.from([("DUP","first"),("DUP","second")]).get("DUP")` → `first`. So the child's own `with_env` (`config.blood:800`) and any `EnvMap` lookup can disagree with `getenv`.

**Fix:** make the env-patch push consistent with `trimmed_env_value` (don't set an empty value), or dedupe before passing to the child.

---

## Additional observations (traced, no repro)

- `session_headers` (`transport.blood:60`) sends a new `x-session-id` header to **every** OpenAI-shaped host (including remote https), not just local ones — a session-identity leak to arbitrary configured providers.
- `provider_request_body` adds `prompt_cache_key` only for `OpenAi`/`OpenRouter`, not `OpenAiCompatible` (the default kind) — local OpenAI-compatible providers don't get cache affinity, unlike the Codex path.
- `.blood/hooks.json` is auto-loaded from the project with no opt-in (unlike MCP's explicit `HARNESS_MCP_CONFIG_PATH` gate), and runs `sh -c <command>` with the filtered env. Project-controlled, so a hostile repo can execute hooks on session start / tool calls.
- `reconcile_active_provider` (`config.blood:515`) sets `active_provider` to a **disabled** route's id when `--model` is a qualified `provider/model` route; `resolved_provider_profile` then skips it and falls through, so the intent is not honored.

---

## Checks run

- `blood check` → `ok` (read-only, current tree).
- Repro tests written under `/tmp/bloodprobe` only (not the repo): `utf8_boundary` traps confirmed for `template_description`, `path_common_prefix`, `ep_keyword`; `session unpack` traversal confirmed by running the real `bloodpi` binary; `decode_session_prefix` dead-fallback confirmed; duplicate-env first/last-wins mismatch confirmed with a built probe binary.

No files in the repo were modified.
