# VieForge Benchmarks (1-Command, 100% Python Stdlib)

Verify VieForge's real runtime speed, secret redaction, SQLite WAL crash/resume accounting, and Cloud token savings math in **under 30 seconds** with zero third-party packages:

```bash
python benchmarks/run_benchmarks.py
```

Or run as a module / emit JSON:

```bash
python -m benchmarks
python benchmarks/run_benchmarks.py --json
python benchmarks/run_benchmarks.py --out data/benchmark_report.json
```

## Optional: Unmocked Live Local LLM Run

On a workstation running Ollama locally, verify real throughput (`tok/s`), wall-clock time, JSON validity, and exact accuracy without mocking:

```bash
python benchmarks/run_benchmarks.py --live-ollama --model qwen3:8b --items 30
```

## Honest Measurement Policy

| Section | Execution Mode | What It Proves |
| :--- | :--- | :--- |
| **10,000-line CI Log Trim** | **100% Real** (`core/output_trimmer.py`) | Compression ratio, latency in ms, failure tail preserved |
| **1,000-item SQLite WAL Resume** | **100% Real** (`core/state_db.py`) | Zero duplicate runs after crash at 600/1,000, real latency |
| **Secret Redaction Guard** | **100% Real** (synthetic tokens) | API keys/tokens scrubbed before reaching Cloud Agents |
| **100-doc / 50-doc Offload Math** | Real `StateDB` + **mocked local LLM** | Offline repeatable token math (`ceil(chars / 4)`) |
| **Optional `--live-ollama`** | **100% Real** unmocked GPU/CPU | Real local throughput, accuracy, and net fallback cost |

See [docs/REAL_WORLD_SAVINGS_BENCHMARK.md](../docs/REAL_WORLD_SAVINGS_BENCHMARK.md) for measured hardware boundaries and [docs/FIVE_PRINCIPLES.md](../docs/FIVE_PRINCIPLES.md) for the engineering principles behind these numbers.
