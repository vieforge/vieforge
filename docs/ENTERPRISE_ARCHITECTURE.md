# VieForge Enterprise & Commercialization Architecture

VieForge follows a clean, transparent **Open-Core** model designed for individual developers, scaling engineering teams, and regulated enterprises.

## 1. Open-Core Packaging Tiers

> **Clean Boundary:** Paid closed-source modules are distributed separately outside this `PUBLIC_MIT` repository. Only clean MIT interface specifications and example schemas live here (see [OPEN_CORE_COCKPIT_CONTRACT.md](OPEN_CORE_COCKPIT_CONTRACT.md)).

| Capability | **MIT Core (Free Forever)** | **VieForge Operating Kit (`$79` Solo / `$199` Team)** | **Enterprise (Self-Hosted / Air-Gapped)** |
| :--- | :---: | :---: | :---: |
| Billing Model | Free & Open Source (MIT) | **One-time purchase + 12 months updates** | Annual Custom License |
| 3-Tier Orchestration (`core/` 100% Python stdlib) | Included | Included (via MIT Core) | Included (via MIT Core) |
| SQLite WAL Checkpoints, SHA-256 Dedup & `$0` Resume | Included | Included (via MIT Core) | Included (via MIT Core) |
| Local LLM Router (Ollama + OpenAI-compat + SQLite Cache) | Included | Included (via MIT Core) | Included (via MIT Core) |
| Output Trimmer + Secret Redaction + `benchmarks/` | Included | Included (via MIT Core) | Included (via MIT Core) |
| MCP Worker Server (`mcp 2.x` & `1.x`) + Multi-IDE Installer | Included | Included (via MIT Core) | Included (via MIT Core) |
| Non-Root Docker Container (`Dockerfile`, `compose.yml`) | Included | Included | Included |
| **VieQA** (Extended Regression & Release Watchdog Pack) | Basic AST hygiene & `pre_push_check.py` | **Included** | Included |
| **One-Way Door Brake** (Policy-Enforced Approval Gates) | Documented principle ([FIVE_PRINCIPLES.md](FIVE_PRINCIPLES.md)) | **Included** | Included + SAML/OIDC SSO & OPA |
| **Clean-Room Commercial Cockpit** (`cockpit.config.json`, EN/VI, `<500L`/file) | Contract & example schema only | **Included** | Included + Multi-Node LAN/GPU Pool |
| OpenTelemetry `gen_ai.*` JSONL Tracing (`emit_genai_span`) | Included | Export presets | Dedicated SIEM / SOC Sink |
| Commercial SLA, Compliance Packs & Priority Support | Community | Email Support (12 mo updates) | Dedicated SLA (`hello@vieforge.dev`) |

## 2. Security & Compliance Posture

- **Zero OS-Mutation Guarantee:** Never modifies Windows Registry, system services, network stacks, or pagefiles.
- **Supply-Chain Provenance:** Published to PyPI via **OIDC Trusted Publishing** with **PEP 740 / SLSA Build Provenance Attestations** and automated Clean-Room License Auditing (`python -m core.license_audit`, blocking `AGPL-3.0`, `BUSL-1.1`, `CC-BY-NC`).
- **Data Residency & Air-Gapped Operation:** Runs 100% locally with Ollama, LM Studio, llama.cpp, or vLLM; secret redaction (`sk-`, `ghp_`, `AIza`, `AKIA`, `Bearer`, env secrets) strips credentials before any summary reaches Tier 1 Cloud Agents.
- **Non-Root Containerization:** Ships with a read-only-compatible, unprivileged `Dockerfile` and `compose.yml` (`vieforge` system user + built-in `vieforge doctor --json` healthcheck).

## 3. Commercial & Enterprise Inquiries

- **General & Licensing:** `hello@vieforge.dev`
- **Security Advisories:** `security@vieforge.dev` (or GitHub Private Security Advisories)
- **Website:** https://vieforge.dev
