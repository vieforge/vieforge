# Open-Core Boundary & Clean-Room Commercial Cockpit Contract

This document defines the strict boundary between the **free MIT core** in this repository and the **optional paid VieForge Operating Kit** (distributed separately in a private commercial repository).

> **Zero Mixing Policy:** No closed-source commercial implementation code, customer assets, or private operational configs are included in this `PUBLIC_MIT` repository. Only open MIT interface specifications and sanitized example schemas live here.

---

## 1. Boundary Matrix: MIT Core vs VieForge Operating Kit

| Component | **MIT Core (Free Forever — This Repo)** | **VieForge Operating Kit (`$49` Founding / `$79` Solo / `$199` Team)** |
| :--- | :--- | :--- |
| **License & Delivery** | 100% pure OSI MIT (vs. `BUSL-1.1` / `SUL`), SLSA-signed PyPI & GitHub | One-time perpetual license + **12 months updates** (private repo, **0% token markup / BYOK**) |
| **3-Tier Harness (`core/`)** | Included (100% Python `stdlib`, `dependencies = []`) | Builds read-only on top of unmodified MIT Core |
| **SQLite WAL Checkpoints, Cost Guard & OS Locks** | Included (shared-GPU VRAM lease + multi-project locks) | Unified multi-project fleet view across Claude Code / Cursor / Codex / Ollama |
| **Output Trimmer + Secret Redaction + Benchmarks** | Included (`benchmarks/run_benchmarks.py`, 15 secret families) | Included via MIT Core |
| **MCP Server + Multi-IDE AAIF Skill Installer** | Included (`mcp 1.x` & `2.x`, `AGENTS.md` / `SKILL.md`) | Included via MIT Core |
| **VieQA (Shift-Left QA Watchdog Pack)** | Basic AST hygiene & `pre_push_check.py` | Full independent shift-left QA & release gate cutting human review fatigue |
| **Digital Andon Cord (`One-Way Door Brake`)** | Documented principle ([FIVE_PRINCIPLES.md](FIVE_PRINCIPLES.md)) | Enforced approval gate pausing irreversible write actions (`push`, `publish`, `delete`, billing) |
| **Dark Cockpit (Clean-Room Commercial UI)** | **Contract & example schema only** (this file + `config/cockpit.config.example.json`) | Standalone local **Dark Cockpit** (`Management by Exception`: quiet normally, alerts only on pain/approvals) |

*Teams/Agencies wanting direct guardrail rollout can also book a **Done-With-You Pilot Audit (`$299`)** via [vieforge.dev/#open-core](https://vieforge.dev/#open-core). Enterprise custom deployments (air-gapped SAML/OIDC SSO, OPA policy packs, SLA) are tracked separately in [ENTERPRISE_ARCHITECTURE.md](ENTERPRISE_ARCHITECTURE.md).*

---

## 2. Clean-Room Commercial Cockpit Interface Contract

Any compliant Cockpit implementation (commercial or community clean-room build) reading from MIT Core outputs MUST satisfy these 4 architectural invariants:

### A. 4 "One-Thing-at-a-Time" UX Pillars
1. **Single Active Focus:** Each view surfaces **one** primary next action (`focus_card`) rather than overwhelming dashboards of competing toggles.
2. **Calm Progress Visibility:** Long-running batch jobs display concise checkpoint counters (`done / total`, USD spend vs cap, last error code) sourced read-only from `StateDB` and `CostTracker`.
3. **Explicit Blocker Escalation:** Silent routine events stay tucked away; only actionable blockers (hard failures, budget cap hits, credential/auth pauses, or One-Way Door approvals) surface immediately.
4. **Zero Alert Spam:** Informational updates never trigger blocking popups; operators pull details on demand.

### B. Decoupled External Configuration (`cockpit.config.json`)
- All workspace paths, feature flags, language defaults, refresh intervals, and approval rules live exclusively in an external `cockpit.config.json` (template: [`config/cockpit.config.example.json`](../config/cockpit.config.example.json)).
- Zero hardcoded personal paths, emails, tokens, or client names in source code.

### C. Bilingual UI Parity (English & Vietnamese)
- Every visible label, status badge, blocker message, and action button resolves from an external `en` / `vi` localization map (`default_locale`: `"en"`, `supported_locales`: `["en", "vi"]`).
- Adding a new view requires matching keys in both locales.

### D. Strict Modularity Cap (`< 500` Lines per Source File)
- Every source file in the Cockpit package stays strictly **under 500 lines**, separating:
  - Read-only state adapters (`StateDB`, `CostTracker`, benchmark JSON reports),
  - One-Way Door policy evaluator,
  - Localization catalog (`en` / `vi`),
  - UI presentation components.

---

## 3. Clean Data Hand-Off (Read-Only From MIT Core)

The MIT Core exposes stable, local JSON surfaces that external Operating Kit tools consume **without importing private internals**:

- `python benchmarks/run_benchmarks.py --json` — reproducible timing, redaction, and token math report
- `vieforge savings --json` — local project savings & usage tier telemetry
- `vieforge sbom` — CycloneDX 1.6 JSON SBOM & clean-room license attestation
- `core/qa_logger.py` — OpenTelemetry `gen_ai.*` JSONL spans
- `core/state_db.py` — read-only WAL checkpoint progress summary

---

*See also:* [docs/FIVE_PRINCIPLES.md](FIVE_PRINCIPLES.md) | [docs/ENTERPRISE_ARCHITECTURE.md](ENTERPRISE_ARCHITECTURE.md) | [config/cockpit.config.example.json](../config/cockpit.config.example.json)
