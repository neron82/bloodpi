# Outside parity review: Bloodpi vs. Oh My Pi 19.8.12

> **Historical review:** this document records the state of an earlier comparison. For the current checkout’s recovery, cache-alignment, structured-subagent, job-registry, isolation, and completion contracts, see [RELIABILITY.md](RELIABILITY.md). Several findings below have since been implemented or superseded; do not use this file alone as a current todo list.

The existing [behavioral](BEHAVIORAL_PARITY_MATRIX.md) and [configuration](CONFIGURATION_PARITY_MATRIX.md) matrices measure a selected inventory. Their completion counts do not imply that an OMP script, extension, config, or interactive workflow can move to Bloodpi unchanged. The source comparison covered 12 areas in the local OMP fork. OMP source paths below are relative to `packages/coding-agent/src/` unless noted. Findings describe observable contracts rather than matching filenames or counting switches.

## Fixes in this review

- **CLI:** Long value flags take `--flag=value`; `--session` aliases `--resume`; subsequent words such as `settings` remain prompt text. A bare headless launch combines piped context and its positional prompt, rejects empty input before a request, and keeps fork notices off structured stdout. Network policy and dispatch use the same parsed config selection.
- **UX and config:** Plain Up no longer replaces an in-progress draft. Ctrl+K at a multiline line end kills the newline and Ctrl+Y restores it. `/help <command>` shows targeted usage and commands without arguments reject stray text. Project settings now take precedence over the default global file.
- **Sessions and tasks:** `/clear` records the reset before changing live state, uses new message IDs, and leaves earlier records on disk. A journal append after a torn or unterminated record starts on its own line. Completed Bloodpi background agents record their exit status and `wait` delivers their result once; an unrecorded exit is not assumed to be success.
- **Tools and runtime:** `grep` rejects invalid and non-file line selectors instead of silently widening scope. Truncated replies do not execute tool calls, repeated truncation stops, and truncated compaction does not replace live context. A manual-only skill stays available to explicit reads but is omitted from the system prompt.

## Remaining parity gaps

| Area | Remaining gap in Bloodpi | Reference behavior in OMP |
|---|---|---|
| Launch and scripting | `--output json` is a final Bloodpi result and `ndjson` is its own event stream. Neither implements OMP's `--mode json` event contract. Launch also lacks text `@file` context, `--no-session`, and `--session-dir`. | `cli/args.ts`, `cli/flag-tables.ts`, `cli/initial-message.ts`, `modes/print-mode.ts` |
| Composer | Plain-arrow recall still does not share the editor's visual wrapping geometry. Per-command argument completion, structured mentions, and per-session draft recovery are absent. | `ui/composer/composer.tsx`, `ui/composer/autocomplete.ts`, `session/session-manager.ts` |
| Transcript and lifecycle | Paging starts from a fixed tail sample, so Ctrl+Home cannot reach all retained rows. Busy state is tied to enqueue/completion rather than producer start. Queued work lacks a distinct editable display, and tool cards do not expand to full output. | `packages/tui/src/term/backend.ts`, `modes/controllers/event-controller.ts`, `ui/dock/queue.tsx`, `ui/transcript/tool-block.tsx` |
| Slash commands | Custom Markdown commands dispatch when typed but are absent from completion. Built-in aliases can shadow a custom command that still appears in Help. Popup selection and Enter can disagree. | `modes/interactive-mode.ts`, `autocomplete/autocomplete.ts`, `slash-commands/available-commands.ts` |
| Session lifecycle | Explicit resume can change the selected session before the replacement is opened; fork/pack omit spilled output artifacts; Markdown export shows the replayed context rather than all historical messages. | `session/agent-session.ts`, `session/session-manager.ts`, `session/session-transfer.ts`, `export/html/index.ts` |
| Model/provider selection | Qualified models and provider selection can be resolved separately, allowing metadata from one provider to be sent to another provider's endpoint. Exact IDs ending in `:max` or `:fast` can still affect request parameters. | `config/model-resolver.ts`, `sdk.ts`; OMP tests in `packages/coding-agent/test/model-resolver.test.ts` |
| Configuration and migration | Settings reset writes a schema default instead of removing the layer's override. Launch profile switches can retain fields from the former active overlay. OMP's profile directories and import semantics differ from Bloodpi's inherited JSON profiles. | `cli/config-cli.ts`, `config/settings.ts`, `packages/utils/src/dirs.ts` |
| Turn lifecycle | Provider-context-overflow recovery does not yet compact and resume the same prompt. OMP also uses richer evidence when deciding whether a turn with possible tool side effects is safe to replay. | `session/session-maintenance.ts`, `session/turn-recovery.ts`, `packages/agent/src/agent-loop.ts` |
| File tools | `read` lacks delimited multi-target and archive reads, and rejects even a narrow window of an oversized file. Hashline `write` does not produce a fresh header ready for `edit`. | `tools/read.ts`, `tools/write.ts`, `tools/hashline-header-path.ts` |
| Shell and jobs | There is no unified job owner/registry for Bash, services, and agents. Same-batch dependent calls (such as `write` followed by `read`) can race. | `tools/earlier-calls.ts`, `tools/wait.ts`, `exec/bash-executor.ts`, `async/job-control.ts` |
| Delegation | Batch calls still run foreground tasks serially. There is no bounded parallel scheduler, structured result protocol, or worktree isolation. Task routing still needs to consume the same effective config seen by the parent. | `task/index.ts`, `task/structured-subagent.ts`, `task/worktree.ts` |
| Extensibility | MCP is local stdio only; discovery warnings are not reliably surfaced in the TUI. OMP's persistent/remote transports and executable extensions imply separate trust and lifecycle decisions, not additional discovery roots alone. | `mcp/manager.ts`, `mcp/config.ts`, `extensibility/hooks/loader.ts`, `discovery/builtin.ts` |

## Recommended next work

1. **Fix provider identity and session selection before feature breadth.** Resolve one provider/model pair before choosing credentials, endpoint and request shape; test with identical model IDs served by separate endpoints. Open and validate a resumed journal before changing the active path. Follow with artifact-safe session transfer.
2. **Make the interactive surface consistent.** Use one catalog for slash Help, suggestions and dispatch; anchor transcript navigation to retained content; make the producer announce actual turn starts and ends.
3. **Unify job ownership before parallel fan-out.** Define which tool calls must wait on earlier calls, and define ownership, output and cancellation semantics before reusing them for parallel delegation and shell jobs.
4. **Treat protocols and extensions as separate compatibility targets.** Use event-level fixtures for OMP JSON/RPC/ACP and test explicit trust boundaries for MCP and extensions. Do not claim compatibility by aliasing existing Bloodpi formats or enabling more executable project discovery by default.

## Verification

- `blood check` and `blood build` passed; `blood test` passed **1,761/1,761**.
- `tests/acceptance/cli_acceptance.py` passed **51/51** against the new binary and a local SSE fixture.
- Focused real-PTY checks passed: durable clear and restart, empty `--print` on a terminal, targeted Help, live-draft history and kill/yank keys, and background cancellation.
- `tests/acceptance/check_parity_integrity.py` passed for all **198** existing inventory rows. The inventory scope was not expanded or marked complete for the gaps above.
- `blood lint` exited nonzero with lint diagnostics; this review does not include a repository-wide lint cleanup.
