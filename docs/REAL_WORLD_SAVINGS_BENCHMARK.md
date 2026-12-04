# Real-World Benchmark & Local AI Reality Report

*Hardware verified on consumer workstation (`Windows 11 / Python 3.13 / NVIDIA GeForce RTX 3060 Ti 8 GB VRAM / Ollama 0.40.19`). Pricing baseline: `external/text-frontier` (`$3/1M` input, `$15/1M` output); token estimator: `ceil(chars / 4)`.*

> **Anti-Hype Principle:** VieForge never counts pure-Python unit tests as "Cloud tokens saved" and never claims an 8B local model replaces frontier Cloud models for complex multi-file engineering. Every number below is separated into **Live Unmocked Hardware Measurements** vs **Offline Harness Simulation (`--mock-llm`)**.

---

## 1. Live Unmocked Hardware Measurements (`RTX 3060 Ti 8 GB`, Zero Mocking)

Reproduce the live local batch test directly on your own GPU:

```bash
python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30
```

| Live Workload (Real Execution) | Hardware / Mode | Wall Time & Speed | Real Accuracy | Cloud Token Impact | Verdict |
| :--- | :--- | :---: | :---: | :---: | :--- |
| **Tier 0 — 389-Line CI/Pytest Log Trim** (`output_trimmer.py`) | Pure Python stdlib (0 AI, 0 GPU) | **`8.3 ms`** | Preserves exact `FAILED`/`ERROR` lines | `11,150 -> 998` (**`-91.0%`**, `11.2x`) | **100% deterministic — works on every dev machine** |
| **Tier 2 — 30-Doc Structured JSON Batch** (`qwen3:8b`, `think=false`, `4K ctx`) | Live Ollama on RTX 3060 Ti 8 GB | **`19.9 s`** (`0.65 s/doc`, **`69.3 tok/s`**) | **`30/30` (100%)** valid JSON & exact fields | `8,794 -> 227` (**`-97.4%`**, `38.7x`) | **Sweet spot for local 7B–8B** (short, schema-locked `<4K ctx` loops; ~65s est. for 100 docs) |
| **Tier 2 Reality Check — Single-File CLI Coding** (`qwen3:8b`, `think=false`, `4K ctx`) | Live Ollama on RTX 3060 Ti 8 GB | `4.3 s` (`69.3 tok/s`) | **`3/4` functional tests** (1 edge-case bug) | — | **Keep Cloud for coding** — 8B still misses edge cases even on a 30-line CLI |
| **Tier 2 Reality Check — Same CLI with Thinking** (`qwen3:8b`, `think=true`, `4K ctx`) | Live Ollama on RTX 3060 Ti 8 GB | `25.8 s` (`66.8 tok/s`, 6,713 thinking chars) | **`0/4`** (exhausted 1,600-token cap mid-thought) | — | **Thinking mode on 8B is slow & risky** for small budgets |
| **Multi-Agent Heavy Context Stress** (`>10.5K` system prompt, `18K ctx` on 8 GB VRAM) | Live Ollama (`8% CPU / 92% GPU` spillover) | `>5 min` (**drops to `~19–20 tok/s`**) | Frequent logic & test errors | — | **Hard VRAM boundary:** Never stuff 10K+ agentic coding contexts into an 8 GB local model |

### What This Proves About VieForge's Real Value
1. **Pure Python (Tier 0) does the heavy lifting:** Log trimming (`-91.0%` in `8.3 ms`), SQLite WAL crash/resume (`37.5%` fewer Cloud calls even on Cloud-only 30/50 crashes), SHA-256 deduplication, hard USD budget caps, and 8 GB VRAM lease management deliver immediate, reliable value with **zero quality loss**.
2. **Local 7B–8B LLMs (Tier 2) are specialists, not Cloud replacements:** Under clean `<4K` context with `think=false`, `qwen3:8b` processes short extraction/classification loops at `69.3 tok/s` with `30/30` accuracy — cutting `95%–97%+` of Cloud tokens **specifically on those batch workloads**.
3. **Frontier Cloud (Tier 1) stays in charge of architecture, multi-file coding, and hard debugging:** For daily interactive coding sessions (where Cloud still writes the code), real net savings come from cutting wasted log/retry/boilerplate tokens — typically **30%–65%**, NOT 99%.

---

## 2. Offline Harness Simulation (`vieforge bench`, 0.3s, Zero GPU Needed)

Run `python scripts/benchmark_token_savings.py` on any machine (including CPU-only CI runners) to verify deterministic token accounting, session overhead, `output_trimmer.py`, and SQLite WAL checkpoint resume:

| Harness Workload | Execution Mode | Cloud-Only Tokens | VieForge Cloud Tokens | Factor | Saved |
| :--- | :--- | ---: | ---: | ---: | ---: |
| **Session Overhead (Fixed One-Time)** | Measured (`SKILL.md` + `AGENTS.md` + MCP) | 0 | 1,488 | — | Paid once |
| **100-Doc Classification & JSON Batch** | Real `StateDB` + mocked local LLM | 23,662 | 200 | **118.3x** | **-99.2%** *(batch offload)* |
| **389-Line Pytest/CI Log Compression** | **100% Real** `output_trimmer.py` | 11,150 | 998 | **11.2x** | **-91.0%** |
| **50-Item Job Crash at 30/50 + Resume** | Real SQLite WAL + local offload *(Cloud-only resume saves `37.5%`)* | 17,920 | 457 | **39.2x** | **-97.4%** |
| **COMBINED NET (incl. 1,488 overhead)** | Mixed batch + CI + resume simulation | **52,732** | **3,143** | **16.8x** | **-94.0%** |

---

## 3. Honest Classification by Usage Tier (`config/savings_tiers.json`)

| Usage Tier | Target User Segment | Typical Volume | Realistic Net Reduction | Recommended Setup |
| :--- | :--- | :---: | :---: | :--- |
| **L0 — Casual** | Quick Q&A, single-file edits | `< 5` items/session | **`0%`** *(below 1,488-token break-even)* | Call Cloud Agent directly; no harness needed |
| **L1 — Solo Dev / Interactive Coding** | Daily debugging, CI logs, small scripts | `5–50` items/day | **`30%–65%`** on coding sessions · **`80%–91%`** on CI logs | `pip install vieforge && vieforge setup` |
| **L2 — Power Dev / Batch Pipelines** | Multi-project devs, short `<4K` doc/data batches | `51–500` items/day | **`70%–92%`** on offloaded loops (`30%–65%` on coding) | `batch_session()` + SQLite WAL Cache + `exclusive_gpu` |
| **L3 — High-Volume Batch / CI Workers** | Automated doc extraction, multi-repo CI triage | `500+` items/day | **`85%–97%`** on schema-locked batch & log triage | Non-root `compose.yml` + `PolicyGuard` + OTel `gen_ai.*` |

---

## 4. Measure Your Own Real Savings Locally

```bash
# Offline deterministic harness check (0.3s, works without GPU)
vieforge bench

# Live unmocked GPU/CPU throughput + JSON accuracy check on your Ollama server
python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30

# Measure your own local project telemetry
vieforge savings --html data/savings_dashboard.html
```
