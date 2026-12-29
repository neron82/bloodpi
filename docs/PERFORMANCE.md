# Bloodpi Performance Report — Blood Work

Reference: Oh My Pi (OMP) `omp/19.8.12`, Linux x64.
Implementation: Bloodpi `bloodpi 0.1.0`, built from this repository (`blood build`).
Measured: 2026-12-26, clean environment, warm page cache, deterministic local OpenAI-compatible SSE stub server (no network, no model inference).

All timings are wall-clock milliseconds unless noted; **median** is reported for comparison, with raw samples retained in `benchmarks/results.json`. Lower is better.

## 1. Headline measurements

| Benchmark | OMP median | Bloodpi median | Bloodpi advantage |
|---|---:|---:|---:|
| Process startup (`--version`) | 21.04 ms | 2.56 ms | **8.2× faster** |
| TUI launch → composer ready (PTY) | 1132.75 ms | 5.36 ms | **211× faster** |
| Direct `read` tool call (2000-line file) | 213.67 ms | 4.90 ms | **43.6× faster** |
| Headless agent: one text turn | 431.16 ms | 7.36 ms | **58.6× faster** |
| Headless agent: text + tool-call round trip | 491.65 ms | 51.76 ms | **9.5× faster** |
| Peak RSS: direct `read` tool | 191,536 KiB | 21,864 KiB | **8.8× lower** |
| Peak RSS: headless agent (text / tool) | 278,120 / 282,962 KiB | 21,864 KiB | **12.7× / 12.9× lower** |
| Peak RSS: TUI | 313,864 KiB | 9,100 KiB | **34.5× lower** |
| Built binary size | 403,503,632 B (403.5 MB) | 7,850,328 B (7.85 MB) | **51.4× smaller** |
| Source lines (OMP packages + crates) | 2,336,885 | 108,232 | **21.6× fewer** |
| Source files | 6,154 | 136 | **45.2× fewer** |

## 2. Detailed timing statistics

| Benchmark | n | OMP median / mean / p95 / min / max (ms) | Bloodpi median / mean / p95 / min / max (ms) |
|---|---:|---|---|
| `startup_version_ms` | 20 | 21.04 / 20.98 / 23.33 / 18.89 / 23.41 | 2.56 / 2.68 / 2.97 / 2.45 / 4.73 |
| `tui_composer_ms` | 5 | 1132.75 / 1133.70 / 1138.55 / 1128.87 / 1138.60 | 5.36 / 5.20 / 5.86 / 4.14 / 5.99 |
| `read_tool_ms` | 15 | 213.67 / 214.14 / 221.25 / 203.70 / 222.05 | 4.90 / 4.76 / 5.03 / 2.82 / 5.04 |
| `agent_text_turn_ms` | 10 | 431.16 / 432.53 / 457.60 / 409.44 / 469.12 | 7.36 / 7.74 / 9.16 / 6.70 / 9.26 |
| `agent_tool_turn_ms` | 10 | 491.65 / 500.29 / 531.62 / 484.88 / 538.35 | 51.76 / 51.62 / 53.32 / 49.33 / 53.77 |

### Memory (median peak RSS, KiB)

| Scenario | OMP | Bloodpi | Ratio |
|---|---:|---:|---:|
| Direct `read` tool | 191,536 | 21,864 | 8.76× |
| Agent text turn | 278,120 | 21,864 | 12.72× |
| Agent text + tool turn | 282,962 | 21,864 | 12.94× |
| TUI launch | 313,864 | 9,100 | 34.49× |

### Codebase size

| Measure | OMP | Bloodpi | Ratio |
|---|---:|---:|---:|
| Source lines | 2,336,885 (`packages/` 1,345,989 + `crates/` 990,896) | 108,232 (106,630 `.blood` + 1,602 `debug_broker.py`) | 21.59× fewer |
| Source files | 6,154 | 136 | 45.25× fewer |
| Binary bytes | 403,503,632 | 7,850,328 | 51.40× smaller |

OMP codebase methodology: `.ts/.tsx/.js/.mjs/.cjs/.kdl/.rs/.c/.cc/.cpp/.h/.hpp` under `packages/` and `crates/`, excluding `node_modules`, `target`, `dist`, `build`, `vendor`, `tests`, and `fixtures`. Bloodpi methodology: `.blood` sources plus the Python DAP broker (`debug_broker.py`), excluding `benchmarks/`, `docs/`, `.blood/` cache, and `__pycache__`.

## 3. Benchmark methodology

- **Environment isolation**: both harnesses run with a temporary `HOME` and clean `OMP_*` / `PI_*` / `HARNESS_*` environment variables; no user configuration or credentials are read.
- **Deterministic provider**: an in-process local HTTP OpenAI-compatible stub serves SSE responses. Text mode returns a fixed completion; tool mode returns a `write` tool call, then a completion after the tool result. No real model inference or external network is involved.
- **Warm-up**: each harness is warmed before samples; page cache is warm. Startup includes process spawn overhead for both implementations.
- **TUI measurement**: a real pseudo-terminal (PTY) with `TIOCSWINSZ`, reading raw output until the composer ready marker appears. OMP's default launch includes its splash animation; Bloodpi renders the composer immediately.
- **Agent measurements**: headless `--print` runs with the same local stub; the tool round trip includes executing the `write` tool and sending the second provider request.
- **Codebase/binary**: binary sizes measured on disk after a fresh build; source counts are deterministic file/line counts.

## 4. Reproduce

From the repository root (requires OMP installed separately for comparison):

```sh
python3 benchmarks/benchmark.py \
  --omp-bin "$(command -v omp)" \
  --omp-src /path/to/oh-my-pi \
  --startup-samples 20 --tool-samples 15 --agent-samples 10 --tui-samples 5 \
  --write-json benchmarks/results.json
```

Run `python3 benchmarks/benchmark.py --help` for sample-count and timeout options. Omit `--omp-src` to measure Bloodpi alone; omit `--omp-bin` to skip OMP comparisons. The script exits non-zero if either binary fails a smoke check.

## 5. Caveats

- These are **process-level** measurements, not token-generation throughput benchmarks. The local stub isolates harness overhead; model inference latency is identical for both.
- Bloodpi's tool round trip is ~51 ms largely because the `write` tool performs an atomic filesystem write; OMP's round trip is ~492 ms. The text-only turn is ~7 ms for Bloodpi.
- OMP's TUI composer number is dominated by its startup splash animation (~1.1 s); interactive responsiveness after launch is not separately measured here.
- RSS is Linux `ru_maxrss` for CLI runs and `/proc/<pid>/status` `VmHWM` for PTY TUI runs.
- Numbers are machine- and cache-dependent; the reproducible harness and raw `benchmarks/results.json` are included so readers can rerun on their own hardware.

## 6. Incremental journal persistence

Run `blood build --release && ./bloodpi bench --journal` to compare the original full writer with the retained-cursor path. The benchmark creates synthetic files in a temporary directory, warms the cursor once, then times 64 appends (a user message, assistant reply, and counter update each). It asserts that the two writers produce identical bytes. Median of three runs of the per-append means:

| Initial history | Full writer | Warm cursor | One-time cursor seed |
|---|---:|---:|---:|
| 20 messages (~22 KB) | 214 µs | 26 µs | 138 µs |
| 12,000 messages (~13.4 MB) | 39.3 ms | 78 µs | 28.8 ms |

These are persistence timings, not end-to-end turn timings. The warm writer no longer reads or encodes historical messages. A file change (including compaction or clear) requires revalidation, and unsupported layouts use the full writer. Optional checkpoint and context-note reads are separate paths. Provider usage and cache behavior are unchanged by this optimization.
