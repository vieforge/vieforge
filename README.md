<p align="right">
  <strong>English</strong> | <a href="README.vi.md">Tiếng Việt</a> | <a href="README.ja.md">日本語</a>
</p>

# VieForge

**Code First, Local LLM Second, Cloud Last.**

[![VieForge CI](https://github.com/vieforge/vieforge/actions/workflows/ci.yml/badge.svg)](https://github.com/vieforge/vieforge/actions/workflows/ci.yml)
[![PyPI version](https://img.shields.io/pypi/v/vieforge.svg)](https://pypi.org/project/vieforge/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Python 3.10+](https://img.shields.io/badge/Python-3.10%2B-blue.svg)](pyproject.toml)
[![Core: 100% Stdlib](https://img.shields.io/badge/Core-100%25%20Python%20Stdlib-brightgreen.svg)](LEGAL_AND_COMPLIANCE.md)
[![OS: Windows | macOS | Linux](https://img.shields.io/badge/OS-Windows%20%7C%20macOS%20%7C%20Linux-lightgrey.svg)](skills/three-tier-orchestrator/references/hardware-profiles.md)
[![Crafted in Vietnam](https://img.shields.io/badge/Crafted%20in-Vietnam%20%F0%9F%87%BB%F0%9F%87%B3-da251d.svg)](README.vi.md)
[![Website: vieforge.dev](https://img.shields.io/badge/Website-vieforge.dev-2563eb.svg)](https://vieforge.dev)
[![Glama MCP Server](https://glama.ai/mcp/servers/vieforge/vieforge/badges/score.svg)](https://glama.ai/mcp/servers/vieforge/vieforge)
[![Indexed on TensorBlock MCP Index](https://mcp-index.tensorblock.co/v1/servers/github-vieforge-vieforge-77475acb/badge.svg)](https://www.tensorblock.co/mcp/servers/github-vieforge-vieforge-77475acb)


<p align="center">
  <a href="https://vieforge.dev">
    <img src="website/assets/og-card.png" alt="VieForge — 3-Tier Hybrid AI Agent Harness" width="760" />
  </a>
</p>

<p align="center">
  <img src="website/assets/vieforge-demo.gif" alt="VieForge Live Demo — 0.3s Benchmark, Browser Bridge Offload & VieForge Lens" width="760" />
</p>

Turn any consumer workstation into a **checkpointed, budget-guarded, multi-project AI execution harness**. VieForge cuts **91% of noisy CI/test logs** in pure Python (`8.3 ms`), resumes interrupted batch jobs via SQLite WAL without repaying Cloud APIs, guards 8 GB GPUs against OOM, and offloads short `<4K`-context extraction/classification batches to local 7B–8B LLMs (**97.4% fewer Cloud tokens** on live verified 30-doc batches; **30%–65% typical waste reduction** on interactive coding sessions — while keeping frontier Cloud models in charge of complex coding and architecture). Built on open **MCP (Model Context Protocol)** + **Agent Skill (`SKILL.md` / `AGENTS.md`)** standards for **Antigravity, Claude Code, Cursor, Codeium/Windsurf, Cline, VS Code Copilot, and Codex CLI**.

---

## Zero-Knowledge Setup (Just Ask Your AI Agent)

New to Git, Python, or MCP? You do not need to touch a terminal manually. Open **Antigravity, Claude Code, Cursor, Windsurf, or Codex CLI** and paste this single message:

> *"Clone `https://github.com/vieforge/vieforge`, read `AGENT_INSTALL.md`, run `python scripts/quick_setup.py`, and show me the Savings Receipt in plain language."*

Your AI agent will automatically detect your hardware, install the VieForge skill for your IDE, generate exact absolute-path MCP configs, and run a `$0` live demo.

---

## 3-Tier Hybrid Architecture

```mermaid
flowchart LR
    U["User / Multi-Project Workspaces"] --> T1["Tier 1: Cloud Brain\n(Antigravity / Claude / Cursor / Codex)\nArchitecture, Reviews, Gates"]
    T1 -- "Compact JSON / MCP Calls" --> T2["Tier 2: Local Backbone ($0)\nPython + SQLite WAL Checkpoints\nOllama Local LLM (Lease-Managed)"]
    T2 -- "Trimmed Summaries (-85% to -95%)" --> T1
    T2 -- "Stage-by-Stage Handoff" --> T3["Tier 3: Isolated Muscle\nChild GPU Subprocess (Exclusive Lock)\nor Capped Paid APIs (--dry-run + Caps)"]
    T3 -- "Cost Ledger & Status" --> T2
```

| Tier | Executor | Responsibilities | Target Cost |
| :--- | :--- | :--- | :---: |
| **Tier 1 (Brain)** | Cloud Agent (Antigravity / Claude / Cursor / Windsurf / Codex) | Architecture, schema design, code review, Approval Gates, root-cause debugging | Cloud Quota |
| **Tier 2 (Backbone)** | Python Stdlib + SQLite WAL + Local LLM (Ollama / OpenAI-compat) | Per-item checkpoints, SHA-256 deduplication, bulk extraction/JSON formatting, log trimming | **`$0.00`** |
| **Tier 3 (Muscle)** | OS-Isolated Local GPU Subprocess / Capped External APIs | Heavy local inference, media/data batching, paid APIs under `--dry-run`, `MAX_RETRY <= 2`, `MAX_JOB_USD`, `DAILY_USD_CAP` | **`$0` or Capped** |

---

## 5-Minute Quickstart (`$0`, Zero Dependencies)

```bash
# Option 0: 10-Second Zero-Install Try (via uvx / pipx — no global Python mutation)
uvx vieforge bench                             # Run $0 reproducible token-savings benchmark
uvx vieforge mcp-pin scan                      # Scan MCP tool schemas for poisoning / hidden Unicode

# Option A: Install globally on PATH (recommended so Claude Code / Cursor hooks work in any repo)
uv tool install vieforge                       # or: pipx install vieforge (with MCP: uv tool install "vieforge[mcp]")
# (Or inside your project virtualenv: pip install -U vieforge)
vieforge setup

# 1-Click Terminal Compression (cuts 60-95% of noisy git/docker/npm/cargo/gradle/jest/terraform/kubectl/pytest output)
vieforge wrap -- git status
vieforge wrap -- pytest -v
vieforge hook-install --target all --dry-run   # Claude Code: auto-wrap + safety guard | Cursor: shell safety guard

# Security & Enterprise Compliance (0 external dependencies, MIT clean-room)
vieforge mcp-pin scan                          # Scan MCP tools for Tool Poisoning / hidden Unicode
vieforge sbom --out sbom.cdx.json              # Export CycloneDX 1.6 SBOM + MIT license attestation

# Option B: Clone the repository
git clone https://github.com/vieforge/vieforge.git
cd vieforge
python scripts/quick_setup.py

# Or run the offline demos directly (works even without Ollama via --mock-llm):
python examples/01_batch_doc_processor/run_demo.py --dry-run
python examples/01_batch_doc_processor/run_demo.py --reset --mock-llm --simulate-interrupt-after 2
python examples/01_batch_doc_processor/run_demo.py --mock-llm
python examples/03_ci_log_triage/run_ci_triage.py --mock-llm --reset
```

Example **Savings Receipt** printed at the end of the resumed run:

```text
=== TierForge Savings Receipt (demo_01_batch) ===
Items processed : 5
Actual cost     : $0.0000 USD
Cloud baseline  : $0.0405 USD (external/text-frontier)
Estimated saved : $0.0405 USD (100.0%)
Context trimmed : 2169 -> 108 chars (-95.0%)
```

---

## Honest Benchmarks: Live Unmocked GPU vs Offline Harness Simulation

We separate **unmocked hardware measurements** from **offline deterministic simulations** so you know exactly what local 7B–8B models can and cannot do:

### 1. Live Unmocked Hardware Verification (`RTX 3060 Ti 8 GB` + `Ollama 0.40.19`)

Run this unmocked benchmark on your own machine:

```bash
python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30
```

| Live Workload (Zero Mocking) | Executor | Real Wall Time & Speed | Real Accuracy | Cloud Token Impact |
| :--- | :--- | :---: | :---: | :---: |
| **389-Line CI/Pytest Log Compression** | Pure Python (`output_trimmer.py`, 0 AI) | **`8.3 ms`** | Exact `FAILED`/`ERROR` preserved | `11,150 -> 998` (**`-91.0%`**, `11.2x`) |
| **30-Doc Structured JSON Batch** (`4K ctx`) | Live `qwen3:8b` (`think=false`) | **`19.9 s`** (`0.65 s/doc`, **`69.3 tok/s`**) | **`30/30` (100%)** valid JSON & exact match | `8,794 -> 227` (**`-97.4%`**, `38.7x`) |
| **Reality Check — Single-File CLI Coding** | Live `qwen3:8b` (`think=false`, `4K ctx`) | `4.3 s` (`69.3 tok/s`) | **`3/4` tests** *(misses edge case)* | **Do NOT replace Cloud for coding** |
| **Reality Check — Heavy Agentic Context** | Live `qwen3:8b` (`18K ctx`, `8% CPU` spill) | `>5 min` (**drops to `19–20 tok/s`**) | Frequent logic/test failures | **Keep `>8K` coding tasks on Cloud** |

### 2. 30-Second Self-Verification Benchmark (`$0`, Zero GPU Needed)

Run the standalone stdlib benchmark suite from the repository root with one command (real 10,000-line log trim latency, real 1,000-item SQLite WAL crash/resume, real synthetic secret redaction, plus transparent mocked-LLM batch math using `ceil(chars / 4)`):

```bash
python benchmarks/run_benchmarks.py
```

Or invoke the legacy simulation runner directly:

```bash
python scripts/benchmark_token_savings.py
```

*Demo & architecture notes:* [45-second faceless terminal demo script](docs/DEMO_SCRIPT_45S.md) | [5 Battle-Tested Principles](docs/FIVE_PRINCIPLES.md) | [benchmarks/README.md](benchmarks/README.md).

| Harness Workload | Mode | Cloud-Only Tokens | VieForge Cloud Tokens | Factor | Saved |
| :--- | :--- | ---: | ---: | ---: | ---: |
| One-time Session Overhead (`SKILL.md` 412 + `AGENTS.md` 307 + MCP 320) | Measured | 0 | 1,039 | — | Paid once |
| 100-Document Batch Classification & JSON Extraction | Real `StateDB` + mock LLM | 23,662 | 200 | **118.3x** | **-99.2%** *(batch offload)* |
| Noisy CI / Pytest Log + Traceback Compression (389 lines) | **100% Real** `output_trimmer` | 11,150 | 998 | **11.2x** | **-91.0%** |
| 50-Item Job Crashed at 30/50 + SQLite Checkpoint Resume | Real SQLite WAL + offload *(Cloud-only resume saves `37.5%`)* | 17,920 | 457 | **39.2x** | **-97.4%** |
| **COMBINED NET (incl. 1,039-token session overhead)** | Mixed batch + CI simulation | **52,732** | **2,694** | **19.6x** | **-94.9%** |

> **Break-even transparency:** VieForge pays off its 1,039-token one-time session overhead after just **1 noisy CI log** or **3–5 batch items**.
>
> **Measurement Scope & Anti-Illusion Guard (`core/telemetry.py`):** VieForge telemetry measures *only* workloads routed through VieForge tools/bridges. Proprietary host IDE multi-turn replay, direct tool calls outside VieForge, and server-side hidden reasoning/thinking tokens (High mode) cannot be read by any local harness and are explicitly flagged by `verify_telemetry_integrity()` to prevent misleading "low-token" illusions. For quick 1-turn Q&A or single-file edits, you do not need to invoke VieForge. Run **`vieforge savings`** (or `vieforge savings --html savings.html`) to measure your real local token & USD savings and see your Usage Tier (`L0`–`L3`).

### 4 Usage Tiers (`L0`–`L3`) — Honest Expectations
*Full live hardware report & limitations: [docs/REAL_WORLD_SAVINGS_BENCHMARK.md](docs/REAL_WORLD_SAVINGS_BENCHMARK.md).*

| Usage Tier | Target User Segment | Typical Volume | Realistic Net Reduction | Recommended Setup |
| :--- | :--- | :---: | :---: | :--- |
| **L0 — Casual** | Quick Q&A, single-file edits | `< 5` items/session | **`0%`** *(below break-even)* | Call Cloud Agent directly |
| **L1 — Solo Dev / Interactive Coding** | Daily debugging, CI logs, small scripts | `5–50` items/day | **`30%–65%`** coding · **`80%–91%`** CI logs | `pip install vieforge && vieforge setup` |
| **L2 — Power Dev / Batch Pipelines** | Multi-project devs, `<4K` extraction batches | `51–500` items/day | **`70%–92%`** offloaded loops (`30%–65%` coding) | `batch_session()` + SQLite Cache + `exclusive_gpu` |
| **L3 — High-Volume Batch / CI Workers** | Schema-locked extraction, multi-repo CI | `500+` items/day | **`85%–97%`** on batch & log triage | Non-root `compose.yml` + `PolicyGuard` + OTel `gen_ai.*` |

---

## Multi-Agent Ecosystem Support

Run `vieforge install-skill --target all` (or target a specific IDE such as `--target codeium`, `--target claudecode`, `--target cline`) to install the `three-tier-orchestrator` skill and generate absolute-path MCP configs (preserving `.venv` symlinks on macOS/Linux):

| AI Agent / IDE | Skill Path / Target Flag | MCP Config Format | Repo Instructions |
| :--- | :--- | :--- | :---: |
| **Antigravity** | `~/.gemini/config/skills/three-tier-orchestrator` (`--target antigravity`) | JSON (`mcpServers`) | `AGENTS.md` + `SKILL.md` |
| **Claude Code** | `~/.claude/skills/three-tier-orchestrator` (`--target claude` / `claudecode`) | JSON + 1-line `claude mcp add` (with UTF-8/state `-e` env flags) | `CLAUDE.md` + `AGENTS.md` + `SKILL.md` |
| **Codeium / Windsurf** | `~/.codeium/windsurf/skills/three-tier-orchestrator` (`--target codeium` / `windsurf`) | JSON (`~/.codeium/windsurf/mcp_config.json`) | `AGENTS.md` + `SKILL.md` |
| **Cursor** | `~/.cursor/skills/three-tier-orchestrator` (`--target cursor`) | JSON (`~/.cursor/mcp.json`) | `AGENTS.md` + `SKILL.md` |
| **Cline / Roo Code** | `~/.cline/skills/three-tier-orchestrator` (`--target cline` / `roo`) | JSON (`mcpServers`) | `AGENTS.md` + `SKILL.md` |
| **VS Code / GitHub Copilot** | `~/.copilot/skills/three-tier-orchestrator` (`--target vscode` / `copilot`) | JSON (`.vscode/mcp.json` `servers` schema) | `AGENTS.md` + `SKILL.md` |
| **Codex CLI** | `~/.agents/skills/three-tier-orchestrator` (`--target codex`) | TOML (`~/.codex/config.toml`) | `AGENTS.md` |

To start the MCP server (compatible with both **`mcp 2.x` `MCPServer`** and **`mcp 1.x` `FastMCP`**), install the `[mcp]` extra in the **same environment** you installed VieForge into — `uv tool install --force "vieforge[mcp]"` (for `uv tool`), `pipx inject vieforge mcp` (for `pipx`), or `pip install -U "vieforge[mcp]"` (inside a project virtualenv) — then run `vieforge doctor` to verify your setup.

---

## Multi-Project Concurrency Safety

Running 3+ projects simultaneously in Antigravity or Claude Code on one workstation? `core/concurrency.py` prevents cross-workspace race conditions using 100% stdlib OS advisory locks (`msvcrt` on Windows, `fcntl` on macOS/Linux):

- **Ref-Counted Ollama VRAM Lease (`OllamaLeaseManager`):** `LLMRouter.batch_session()` keeps your local model warm during a batch (avoiding 5–10x cold-start reloads) and only triggers `keep_alive=0` unload when the **last** active project releases its lease. Dead PIDs are pruned automatically.
- **Exclusive Tier 3 GPU Queue (`exclusive_gpu_lock`):** Heavy GPU subprocesses serialize cleanly across workspaces instead of colliding on an 8 GB VRAM card.
- **Atomic Daily Spend Ledger:** `CostTracker` wraps `daily_spend.json` in a cross-process lock + atomic `os.replace`, preventing lost spend records across parallel runs.
- **Project-Scoped Checkpoints:** `scoped_job_id(project_id, job_id)` + SQLite WAL (`busy_timeout=15000ms`) isolates job state when multiple workspaces share a database.

---

## Hardware Profiles & Zero OS-Mutation Policy

VieForge **never** modifies OS services, Windows Registry, network/IPv6 stacks, or system pagefiles. All memory hygiene runs strictly in application space.

| Profile | Recommended Local Model | Batch / VRAM Strategy | Min Free VRAM Guard |
| :--- | :--- | :--- | :---: |
| **CPU-Only (16–32 GB RAM)** | `qwen2.5:3b` / `llama3.2:3b` | `batch_session()` + JSON auto-retry (<= 2) | CPU fallback |
| **8 GB VRAM (RTX 3060 Ti / 4060)** | `qwen2.5:7b` (Q4_K_M) | Stage-by-stage isolation; unload Ollama before Tier 3 GPU | `4096 MB` |
| **12–16 GB VRAM (RTX 4070)** | `qwen2.5:7b` / `14b` | Subprocess isolation per stage | `6144 MB` |
| **24 GB+ VRAM (RTX 3090 / 4090)** | `qwen2.5:14b` / `32b` | High-throughput batching + `exclusive_gpu=True` | `10240 MB` |
| **Apple Silicon (16–64+ GB)** | `7b` (16 GB) / `14b–32b` (32 GB+) | Unified memory subprocess isolation | Leave >= 4 GB headroom |

---

## Clean-Room Comparison & Companion Synergy

VieForge's core is **100% MIT-licensed Python stdlib** with an automated clean-room auditor (`python -m core.license_audit`) that blocks `BUSL-1.1`, `AGPL-3.0`, and `CC-BY-NC` dependencies.

| Capability | VieForge Harness (`MIT`) | `rtk-oss` (`Apache-2.0`) | `ppgranger/token-saver` (`Apache-2.0`) |
| :--- | :---: | :---: | :---: |
| SQLite per-item checkpoint & `$0` resume | **Built-in** | No | No |
| Budget caps (`--dry-run`, job/daily USD) | **Built-in** | No | No |
| Multi-project GPU VRAM lease & subprocess isolation | **Built-in** | No | No |
| Worker stdout/traceback compression | **Built-in (`output_trimmer.py`)** | Companion CLI (shell proxy) | Companion CLI (context saver) |
| Commercial-safe clean-room license | **MIT (100% stdlib)** | Apache-2.0 *(avoid BUSL-1.1 std `rtk`)* | Apache-2.0 |

> **Companion Setup:** `scripts/preflight_check.py` detects optional `rtk-oss` (Apache-2.0) and `token-saver` (Apache-2.0) side-by-side without vendoring their source code.

---

## Zero-Cost Architect Handoff & Optional BYOA Companion

- **Pattern A — Zero-Dependency Prompt Handoff (100% Enterprise-Safe):** Export a compact spec/audit prompt (e.g., via `scripts/audit_step.py`), paste it into any Web AI to draft a Blueprint, and hand the Blueprint back to VieForge for local execution.
- **Pattern B — Optional Personal BYOA Browser Bridge (v2 — Opt-in Experimental):** For supervised, single-shot personal productivity on your own machine, `extensions/tierforge-bridge/` provides an auditable, localhost-only (`127.0.0.1:19876`, RFC 6455 WebSocket + Direct CDP fallback via `vieforge browser login` / `vieforge bridge path`) Manifest V3 bridge. Note: Chrome 136+ blocks `--remote-debugging-port` on default profiles (requiring an isolated `--user-data-dir` or Chrome 144+ `chrome://inspect/#remote-debugging`), and the MV3 extension is loaded unpacked until published on the Chrome Web Store. See [extensions/tierforge-bridge/SECURITY.md](extensions/tierforge-bridge/SECURITY.md) and [LEGAL_AND_COMPLIANCE.md](LEGAL_AND_COMPLIANCE.md).
  > **SSO Account Safety & ToS Warning:** The safe default workflow for 90% of users is **Tier 0 Local Python + Tier 0.5 Ollama/LM Studio + Tier 1 Official APIs** (with Prompt Caching & USD caps). If you opt into Browser Bridge, always run inside an **isolated profile (`--user-data-dir`) signed into a dedicated working account** — never run unattended high-frequency scraping on your primary personal Google/banking SSO profile.

---

## Verification & Cross-OS Quality Gate

VieForge is continuously verified across **Ubuntu Linux, macOS, and Windows** (Python 3.10 & 3.12) via a [2-Axis Cross-OS Quality Gate](docs/CROSS_OS_QUALITY_GATE.md) that tests clean wheel installation outside the repo, real multi-process OS locks (`fcntl` / `msvcrt`), and 100% token benchmark parity:

```bash
# Run full unit test suite (pytest)
uv run --extra dev pytest -v

# Run 2-Axis quality audit (5 Core Contracts + Performance/DX score + portability scan)
uv run python scripts/audit_step.py --step verify

# Run full clean-wheel E2E + multi-process OS lock check locally
uv run python scripts/verify_cross_os.py run --step local_check --out data/os_report_local.json
```

> **Local LLM Backends:** `LLMRouter` works natively with **Ollama** (`http://127.0.0.1:11434`, with `keep_alive=0` VRAM lease hygiene) and auto-detects **OpenAI-compatible** local servers (**LM Studio** `:1234/v1`, **llama.cpp** `:8080/v1`, **vLLM** `:8000/v1`) via `TIERFORGE_LLM_BASE_URL` / `TIERFORGE_LLM_API_STYLE=auto`.

### Open-Core Boundary & Roadmap
- **MIT Core (Always Free & Open Source — This Repository):** 3-Tier orchestration engine (`core/`, **100% OSI MIT**, `0` runtime dependencies, PEP 740 **SLSA build provenance**, `1,039`-token overhead vs. `150k+` MCP bloat — commercial-safe alternative to `BUSL-1.1` / `SUL` wrappers). Includes SQLite WAL checkpointing & response cache (`TIERFORGE_LLM_CACHE_DB`), Ollama/OpenAI-compat VRAM lease manager, output trimmer with **15-family secret redaction**, standalone [`benchmarks/`](benchmarks/README.md) suite, OpenTelemetry `gen_ai.*` JSONL tracing, pluggable `PolicyGuard`, non-root container (`Dockerfile` + `compose.yml`), Linux Foundation AAIF (`MCP` + `AGENTS.md` + `SKILL.md`) installer, and [5 Battle-Tested Principles](docs/FIVE_PRINCIPLES.md).
- **VieForge Operating Kit (`$49` Founding Lock-in / `$79` Launch · `$199` Team — One-Time Purchase + 12 Months Updates, Closed-Source Add-On Outside `PUBLIC_MIT`, 0% Token Markup / BYOK):** Adds **Dark Cockpit** (quiet multi-project fleet control across Claude Code, Cursor, Codex & Ollama), **Digital Andon Cord (`One-Way Door Brake`)** pausing irreversible write actions for human sign-off, and **VieQA** shift-left release gates cutting human review fatigue. **No closed-source commercial code is mixed into this MIT repository** — only clean interface contracts & example schemas live here ([docs/OPEN_CORE_COCKPIT_CONTRACT.md](docs/OPEN_CORE_COCKPIT_CONTRACT.md), [config/cockpit.config.example.json](config/cockpit.config.example.json)). [Reserve Founding Early Access →](https://vieforge.dev/#open-core)
- **Done-With-You Agency Setup (`$299` Pilot Audit) & Enterprise (Self-Hosted / Air-Gapped):** Direct guardrail rollout for small teams/agencies ([vieforge.dev/#open-core](https://vieforge.dev/#open-core)), plus multi-node LAN/GPU worker pool, SAML/OIDC SSO, OPA policy packs, and dedicated SLA ([docs/ENTERPRISE_ARCHITECTURE.md](docs/ENTERPRISE_ARCHITECTURE.md)).

See [LICENSE](LICENSE) and [LEGAL_AND_COMPLIANCE.md](LEGAL_AND_COMPLIANCE.md) for full licensing and compliance terms.
- **Website:** [https://vieforge.dev](https://vieforge.dev)
- **Contact:** `hello@vieforge.dev` | **Security:** `security@vieforge.dev`

---

### Support the Project
VieForge is **100% MIT-licensed and free forever**. If it saves you Cloud API budget, you can [buy the maintainer a coffee on Ko-fi](https://ko-fi.com/aivieforge) to help cover local test hardware and maintenance costs.

### Trademark Notice
The source code in this repository is licensed under the **MIT License**. The **VieForge** name, logo, and associated brand marks are not licensed under MIT and remain the property of **VieForge Contributors**. Forks and derivative works must use a distinct name and may not imply official endorsement.

<!-- mcp-name: io.github.vieforge/vieforge -->
