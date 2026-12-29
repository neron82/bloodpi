# Practical workflow parity

Bloodpi targets reliable long-running coding sessions, not OMP feature coverage. The [reference audit](OMP_PARITY_REVIEW.md) is background, not an acceptance test.

## Daily workflows

| Workflow | Behavior and verification |
|---|---|
| Mid-turn instructions | The TUI distinguishes queued, injected, and processing. The PTY test holds a real Bash call open, verifies the queued state, then checks the next provider request includes the instruction after the settled tool result. |
| Context overflow | The loop compacts older context and retries the rejected provider request once. It preserves the active instruction and settled tool calls/results in order across batches. The acceptance test exercises file writes, shell effects, todo updates, and journal replay. |
| Cancellation and switching | Escape cancels the active turn without cancelling later queued instructions. Session switches are acknowledged before accepting a new submission; rejected switches keep the old session active. PTY tests check process cancellation, lock contention, and collection of a live background subagent after switching away and back. |
| Session deletion | In `/sessions`, select a row, press Delete, then `y`. The active journal, a journal open in another Bloodpi process, and a journal with unsettled background tasks are protected. Confirmation, cancellation, and refusal are exercised in the PTY. |
| Workspace | Launch with `--cwd DIR`. Relative tools, config, and project context use that workspace; `--continue` selects the newest eligible journal in it. Explicitly opening a journal bound to a different workspace is refused. Older journals without reliable workspace metadata remain readable. |
| Historical access | `session history PATH` prints validated raw JSONL, including pre-compaction records. `session export PATH` renders the active conversation as Markdown. Malformed or oversized journals fail closed instead of silently resuming a partial history. |
| LSP and MCP | A trusted LSP config can override commands, file extensions, and server roots without replacing built-in discovery. Tests use actual stdio JSON-RPC for symbols and references. MCP requires explicit configuration opt-in, and supports stdio plus Streamable HTTP with negotiated session headers, paginated discovery, and surfaced tool errors. |
| Prompt and edits | The default prompt follows OMP's engineering, tool-use, verification, and reporting baseline using Bloodpi's actual capabilities. User base/append overrides still apply. The five edit modes (`hashline`, `apply_patch`, `patch`, `replace`, `sloppy`) are selectable and exercised against files. |
| Recovery and cache alignment | Empty transient requests retry within budget; tool recovery is journaled and refuses uncertain side-effect replay. `compaction_kv_aligned` opts into same-model prefix replay with independent-summary fallback. |
| Structured delegation and jobs | `outputSchema` validates a bounded JSON subset for foreground/background tasks; `isolated: true` uses detached Git worktrees with explicit patch preservation. `jobs_enabled` exposes owner-scoped list/collect/cancel operations. |
| Shell completions | `bloodpi completions bash|zsh|fish` generates scripts from the current CLI inventory. |

## Remaining limits

- Verification uses real local tools, processes and a PTY with deterministic provider/LSP/MCP fixtures. No cloud account, arbitrary third-party server, or multi-hour soak was exercised.
- Overflow recovery cannot help when the active instruction/results alone exceed the provider's context window or the summary request cannot fit. It stops rather than replaying tools or silently dropping the active tool results.
- The 16 MiB per-journal limit is explicit. Append-only history and recovery markers are retained, but this pass does not add streaming replay for larger journals or fsync/power-loss durability. Manual deletion removes the journal, not its artifact directory.
- MCP keeps protocol state through each operation, not across unrelated invocations. Servers that require durable state across calls, unsolicited requests, or persistent event streams may need more work.
- The structured-output validator supports a deliberately small JSON Schema subset; unsupported keywords fail closed. Git worktree isolation requires Git and can preserve a worktree/patch when the parent apply conflicts.
- `--cwd` selects one workspace at launch. The TUI does not yet host multiple concurrently active workspaces. LSP navigation starts a server per invocation; server-generated edits remain secondary. Multi-file `apply_patch` validates every section before writing, but cannot roll back files already written if a later filesystem operation fails.

## Intentionally deferred

MCP OAuth/browser authentication, legacy standalone SSE, OMP JSON/RPC interoperability, ACP/IDE integrations, ephemeral sessions, elaborate export and artifact migration, marketplace, voice, cloud collaboration, proprietary integrations, and minor historical aliases.
