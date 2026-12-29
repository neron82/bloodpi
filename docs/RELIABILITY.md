# Bloodpi reliability and delegation — current state

This document describes the features added after the OMP v19.8.12 parity inventory. The matrices in this directory are historical comparison artifacts; they are not a checklist of missing functionality in the current checkout.

## Prompt prefix and compaction

- `prompt_head.blood` keeps the stable instruction head and appends changed project context as notices.
- `prefix_runtime.blood` reports drift plus `stable_prefix_bytes`, `total_bytes`, `first_divergence`, and `cause`. Canonical system/tool/message sections are used for reuse estimates; raw serialized length is reported separately.
- `compaction_kv_aligned` (or `HARNESS_COMPACTION_KV_ALIGNED=1`) opts into same-model, same-provider compaction that replays the live system prompt, tool definitions, and verbatim summarized messages, followed by the boundary instruction. Tool definitions are replayed without permitting summarization-time tool execution.
- A different compaction model, an unsafe alignment, or a caller without the aligned request callback uses the existing independent summarizer. The aligned request carries its actual `ToolSpec` roster so the callback can send exactly what was validated.

## Durable stream recovery

`recovery.blood` adds custom journal records for pending recovery, per-call start markers, and completion markers. The agent loop uses them as follows:

- Empty-output transient request failures retry only within `retry_attempts`.
- Tool replay requires complete, known, valid calls that are absent from settled history. Visible partial output and control tools are not auto-replayed.
- A start marker is written before a recovered tool runs. A restart with a start marker but no complete result set stops for inspection instead of repeating a possible write or shell command.
- Results are persisted before the completion marker. A restart with a complete result set finishes recovery without executing the calls again.
- malformed recovery records fail closed.

The journal remains bounded append-only JSONL. These records improve process-restart recovery; they do not claim fsync/power-loss durability or automatic recovery from every filesystem failure.

## Structured subagent results

`outputSchema` is accepted as a JSON string on single and batch task items. The child is instructed to return only JSON. Foreground results carry the parsed value in `ToolResult.details`; background `wait` validates collected output and counts schema failures as failed deliveries.

The validator intentionally supports a small fail-closed subset: object/array/scalar types, `required`, `properties`, `additionalProperties`, `items`, `enum`, and `const`, plus schema annotations. Unsupported keywords are errors rather than silently ignored constraints. Invalid JSON and invalid schemas are reported honestly. There is no automatic retry of a child that may already have performed side effects.

## Git worktree isolation

`isolated: true` opts into a detached Git worktree. The implementation:

1. creates the worktree below the session artifact directory;
2. runs the child with that worktree as its working directory;
3. captures tracked and untracked changes with intent-to-add and `git diff --binary HEAD`;
4. applies the patch to the parent only when the child succeeded (and, for background tasks, only after the tracker update succeeds);
5. preserves the worktree and patch on failure or conflict for manual recovery.

Cleanup uses `git worktree remove --force` only for the worktree created by Bloodpi after its patch has been applied. Git must be available. This is not an overlayfs/backend implementation and does not automatically resolve parent-repository conflicts.

## Owner-scoped background jobs

`jobs_enabled` (or `HARNESS_JOBS_ENABLED=1`) advertises and enables the `jobs` tool. The default tool roster is unchanged when it is disabled.

The shared `job_registry.blood` API provides owner-scoped lookup, status refresh, cancellation, and exactly-once result collection. Agent records use the session artifact directory; service records use the project service root. Owner identity comes from `HARNESS_SESSION_PATH`, then `HARNESS_SESSION_ID`, then `PWD`, with legacy parent-session fallback.

```sh
bloodpi tool jobs '{"action":"list"}'
bloodpi tool jobs '{"action":"collect"}'
bloodpi tool jobs '{"action":"cancel","id":"job-id"}'
```

`collect` marks a result delivered only after the registry update succeeds. Service cancellation deliberately remains with `o2ctl services stop`, which owns process-tree cleanup. Existing subagent cancellation paths also update the shared registry.

## Goal mode

`/goal` is the interactive counterpart of OMP's persistent goal mode. It supports:

- `/goal <objective>` and `/goal set <objective>` to create or replace a goal and start its first turn.
- `/goal show`, `pause`, `resume`, `drop`, and `budget <N|off>` for lifecycle and budget management.
- A hidden `goal` tool with `create`, `get`, `complete`, `pause`, `resume`, and `drop` operations. `get` is read-tier; mutations are write-tier.
- Journal-backed `session-goal` records, restored on session resume. Goal context is transient provider-request metadata, not persisted conversation text.
- Automatic continuation while a goal is active, with cancellation, pending-user-input, completion, budget-exhaustion, and no-progress guards. Token accounting uses prompt plus completion tokens and excludes cache-read tokens.
- `goal_enabled` (default `true`) and `HARNESS_GOAL_ENABLED` control the command and tool.

The port covers the interactive core. OMP's guided-goal interview, RPC-specific controller, `--goal` launch flag, and separate goal renderer/status-line presentation are not part of this port.

## Shell completions

```sh
bloodpi completions bash
bloodpi completions zsh
bloodpi completions fish
```

Scripts are generated from the current command and launch-flag inventories. Unsupported shells produce a usage error.

## Verification snapshot

The current checkout passes:

- `blood check` (full package)
- `blood test`: **1886/1886**
- `python3 tests/acceptance/cli_acceptance.py`: **68/68**
- Real Git worktree integration test in `subagent_isolation.blood`

`python3 tests/acceptance/tui_pty_acceptance.py` reports **63/64**, including the goal-mode PTY check. The remaining `flow-box-edit` assertion also fails against an unmodified `HEAD` build in a separate temporary checkout, so it is a pre-existing UI issue rather than a regression from these changes. It is documented here rather than hidden or “fixed” as part of this work.
