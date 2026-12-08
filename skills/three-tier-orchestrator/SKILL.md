---
name: three-tier-orchestrator
description: 3-Tier Hybrid AI Agent orchestration ("Code First, Local LLM Second, Cloud Last"). Route bulk work to local code/Ollama ($0), isolate GPU/paid jobs behind checkpoints & USD caps, and cut Cloud token burn.
---

# Three-Tier Orchestrator

**Core Rule:** *Code First, Local LLM Second, Cloud Last.*

## 1. Tier Routing
- **Tier 1 (Cloud Brain):** Architecture, schemas, edits, reviews, root-cause debugging, Approval Gates. Never loop bulk items in Cloud context.
- **Tier 2 (Local `$0`):** Python/SQLite checkpoints (`core/state_db.py`) + local Ollama/OpenAI-compat LLM (`core/llm_router.py`) for bulk extraction, classification, and log compression.
- **Tier 3 (Isolated Muscle):** Child GPU subprocesses (`exclusive_gpu=True`); paid APIs behind `--dry-run`, retry caps, and USD caps.

Load `references/routing-matrix.md` and `references/hardware-profiles.md` only when detailed sizing is needed.

## 2. Hard Guardrails
1. **Zero OS-Mutation:** Never touch OS services, Registry, network stacks, or pagefiles; use app-level `"keep_alive": 0`, subprocess isolation, and VRAM checks.
2. **Clean-Room MIT:** MIT/Apache-2.0/BSD only; never vendor `BUSL-1.1`, `AGPL-3.0`, or `CC-BY-NC`.
3. **Checkpoints & Caps:** SQLite state (`pending|done|failed`), `--dry-run` via `config/pricing.example.json`, `MAX_RETRY_PER_ITEM <= 2`, `MAX_JOB_USD`, `DAILY_USD_CAP`.
4. **Compact Handoffs:** Trim Tier 2/3 output via `core/output_trimmer.py` (`vieforge wrap -- <cmd>`).

## 3. Loop
`vieforge check` → design in Tier 1 → run bulk/paid (`--dry-run` first) in Tier 2/3 → inspect trimmed summaries & resume from SQLite.
