# Bloodpi Feature Parity — Bloodline

Reference: Oh My Pi (OMP) v19.8.12. Bloodpi is an independent rewrite in Blood, preserving OMP's practical user-facing workflows while keeping a local-first posture and a much smaller codebase.

This page summarizes the two historical parity inventories shipped in `docs/`. They describe the OMP v19.8.12 comparison, not the complete feature set of the current checkout. Current reliability, goal-mode, and delegation additions are documented in [RELIABILITY.md](RELIABILITY.md).

- `docs/BEHAVIORAL_PARITY_MATRIX.md` / `.json` — 198 independently observable user-facing capabilities across CLI, TUI, slash commands, sessions, models/providers, configuration, agent runtime, tools, subagents, extensibility, and operational quality-of-life.
- `docs/CONFIGURATION_PARITY_MATRIX.md` / `.json` — 46 independently configurable capabilities across schema, scopes/precedence, profiles, providers/models, prompts/context, tools/skills, runtime, persistence, validation, CLI/TUI inspection, and OMP migration.

Only `VerifiedBehavioralParity`, `VerifiedIntentionalDeviation`, `VerifiedCapabilityParity`, and `VerifiedImprovement` count as completed in-scope capabilities.

## Behavioral parity summary

| Status | Count | Counted complete? |
|---|---:|---|
| VerifiedBehavioralParity | 138 | yes |
| VerifiedIntentionalDeviation | 45 | yes |
| ExplicitlyOutOfScope | 15 | no (documented boundary) |
| Missing / InternalOnly / PartiallyImplemented / ImplementedNotIntegrated / IntegratedNotDiscoverable / AccessibleBehaviorMismatch / AccessibleUnverified | 0 | — |

**In-scope complete: 183 / 183.** 15 rows are explicitly out of scope with documented reasons (image pipeline, RPC/ACP server modes, Anthropic/Gemini wire refusal, model-driven `find`, Claude command compatibility, marketplace/collab, parallel/speculative subagent batch orchestration — the historical matrix’s sequential batch shape is in scope; the current checkout also supports parallel foreground batches — vim mode, themes/keybinding customization, and a few QoL polish items).

### Domain coverage (behavioral matrix)

| Domain | Rows | Domain | Rows |
|---|---:|---|---:|
| A. CLI & entry points | 13 | G. Agent runtime | 14 |
| B. Interactive TUI | 37 | H. Tool ecosystem | 31 |
| C. Slash commands | 24 | I. Subagents & orchestration | 12 |
| D. Session management | 15 | J. Extensibility & integrations | 12 |
| E. Models & providers | 16 | K. Operational QoL | 9 |
| F. Configuration & settings | 15 | | |

## Configuration parity summary

| Status | Count | Counted complete? |
|---|---:|---|
| VerifiedCapabilityParity | 40 | yes |
| VerifiedImprovement | 4 | yes |
| ExplicitlyOutOfScope | 2 | no (deliberate boundary) |
| Missing / DefinedButUnused / PartiallyImplemented / RuntimeIntegrated / AccessibleUnverified | 0 | — |

**In-scope complete: 44 / 44.** Verified improvements: central `~/.bloodpi` home state, central project layer, external `.mcp.json` server boundary, keyless SearXNG/Hacker News web search. Explicitly out of scope: OMP provider fallback chains and alternative compaction strategies (reported by migration).

## Intentional deviations preserved

- **Local-first, OpenAI-compatible first-class**: local/custom providers are regular configuration targets; OpenAI Codex subscription requests use the Responses API with OAuth credential-file refresh; Anthropic and Google wire protocols are explicitly refused rather than faked; no image pipeline, encrypted OAuth account store, or cloud-grounded web search.
- **Advisor off by default**: a global persistent switch; explicit re-enable required.
- **No YAML proliferation**: one canonical JSON config (`~/.bloodpi/config.json`) plus profiles/agent profiles and separate prompt/context files; OMP migration is dry-run-first and read-only on OMP files.
- **Compaction safety**: validates the concrete compaction request against effective context limits; same local model works when budget allows.
- **Bounded, responsive runtime**: 16 MiB bounded session journals, 4-bytes/token token estimate, staged timeout policy, one advisor review per run, local project services and DAP broker.
- **Single-binary / zero-extra-parameters launch**: `./bloodpi` opens the TUI by default; no mandatory env vars or config files.
- **No model-driven `find`**: `find` is not faked with a static search; OMP's model-driven `find` remains out of scope.
- **MCP**: local stdio one-shot sessions only; HTTP/SSE/OAuth transports and persistent sessions are intentional omissions.
- **Subagent orchestration (current checkout)**: task profiles, agent roles, model routing, parallel foreground batches, background tracking/cancel, structured `outputSchema`, and opt-in Git worktree isolation are implemented. OMP's speculative/steps/IRC batch modes remain out of scope. The historical matrix’s sequential-batch note is retained only as comparison context.
- **External-CLI tool adapters**: `github`/`gitlab`/`ast_grep`/`ast_edit` require `gh`/`glab`/`ast-grep` on PATH and fail honestly when the binary is missing; `gitlab` defers checkout/push ops behind an explicit unsupported error; `grep` resolves `ripgrep` via PATH lookup with the same honest error.

## Evidence and verification

- `docs/VERIFICATION.md` — current repository verification commands and results.
- `docs/RELIABILITY.md` — current reliability and delegation contracts.
- `docs/PARITY_VERIFICATION_REPORT.md` — Wave 11 parity campaign closure (historical snapshot).
- [Outside parity review](OMP_PARITY_REVIEW.md) — source comparison beyond the counted scope and recommended next work.
- `docs/CONFIGURATION_VERIFICATION_REPORT.md` — configuration/profile campaign verification report.
- `docs/OMP_REFERENCE_INVENTORY.md` — exhaustive OMP reference inventory used to derive the matrices.
- `tests/acceptance/` — CLI and real-PTY acceptance harnesses plus the parity-integrity checker.
- `benchmarks/results.json` — reproducible performance measurements; see `docs/PERFORMANCE.md`.
