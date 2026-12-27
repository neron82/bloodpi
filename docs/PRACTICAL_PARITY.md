# Practical OMP parity checklist

This checklist covers routine workflows, not every OMP alias, renderer, or third-party integration. The [outside audit](OMP_PARITY_REVIEW.md) documents the starting point. A workflow is complete only when it is reachable and exercised, not just present as a schema field.

## Daily tooling

- [x] **LSP navigation:** Definition, type definition, implementation, references, and hover accept `symbol` with an optional `line`. Ambiguity is reported rather than silently selecting a match. Diagnostics and document symbols remain available.
- [x] **MCP tools:** Project `.mcp.json` supports stdio and Streamable HTTP, paginated discovery, negotiated protocol and session headers, and tool errors. `/mcp` shows configured transports; discovery failures are reported in the transcript or stderr.
- [x] **Subagents:** Flat and batch task shapes accept common aliases. Foreground batches honor `workers`, keep report order, and stop starting new work on cancellation. `wait` can collect a background task started earlier in the same model response.
- [x] **Todos:** Multiple calls in one response update the list in order. The TUI shows the closed/total count and the active task, and restores them on reopen.
- [x] **Tool dependencies:** Contiguous workspace readers may run in parallel. Other tools act as ordering barriers, so later calls see earlier writes and state changes.

## Daily interaction and session safety

- [x] **Models and providers:** Known `provider/model` routes select that provider's endpoint and credentials. Exact roster IDs take precedence over thinking/speed suffix parsing; conflicting CLI selections fail before sending a request.
- [x] **Resume:** A failed TUI session switch preserves the active journal and plan mode.
- [x] **Composer and slash commands:** Project and user commands share one catalog for completion, help, and dispatch.
- [x] **Transcript:** Page all retained rows and anchor the viewport across newly appended output.
- [x] **Text attachments:** Bare launches accept bounded UTF-8 `@path` attachments, with `--` to pass literal at-arguments.

## Still open

- **Integrations:** Custom LSP server/workspace configuration and applying server edits; MCP OAuth, legacy standalone SSE, persistent sessions, and a project-config trust prompt.
- **Interaction and launching:** Distinct queued-prompt start indicators, ephemeral sessions, explicit workspace selection, and OMP JSON/RPC/ACP interoperability.
- **Recovery and transfer:** Verify artifact-inclusive transfer, full historical export, and overflow recovery that does not replay tool side effects. Existing session import/export and compaction do not establish this end-to-end guarantee.

Marketplace, voice, cloud collaboration, and proprietary provider features are not required to prove the local coding workflows above.
