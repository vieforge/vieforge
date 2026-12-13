# SPEC_1_PAGE — VieForge (`vieforge`, MIT Open-Source Harness)

## 1. Mission & Product Scope
VieForge is a lightweight, 100% Python-stdlib (`dependencies = []`) 3-tier AI agent harness built on the principle: **Code First, Local LLM Second, Cloud Last**. It reduces cloud token spend by 70–95% through deterministic preprocessing, SQLite WAL crash-resumable checkpoints, hard USD budget ceilings, cross-OS advisory locking, MCP tool schema pinning, and a pure-stdlib local Browser Bridge v2 (RFC 6455 WebSocket + Direct CDP).

## 2. Hard Invariants (Zero-Compromise Contracts)
1. **Clean-Room MIT & Zero Runtime Dependencies:** `core/` MUST remain 100% Python standard library (`pyproject.toml` `dependencies = []`), MIT-licensed, with zero embedded `AGPL`, `GPL`, `BUSL-1.1`, or `CC-BY-NC` code.
2. **Zero OS-Mutation:** Never modify OS services, Windows Registry, network stacks, DNS/proxy settings, or pagefiles.
3. **Slim Context Overhead:** Combined session bootstrap (`AGENTS.md <= 60` lines + `SKILL.md` + MCP schema) MUST stay `<= 1,500` tokens (baseline: `1,039` tokens).
4. **Durability & Cost Safety:** Every batch job uses `scoped_job_id(project_id, job_name)` in SQLite WAL (`core/state_db.py`), hard `MAX_JOB_USD` / `DAILY_USD_CAP` caps (`core/cost_tracker.py`), and `exclusive_gpu=True` subprocess isolation (`core/subprocess_runner.py`).
5. **Cross-OS Parity:** All checks pass identically across Linux, macOS, and Windows (Python 3.10–3.13) with explicit UTF-8 text I/O and guarded OS-specific imports.

## 3. Measurable Quality Gates (Every Release)
- `python scripts/pre_push_check.py`: **6/6 gates PASS** (Ruff + Bandit security, `mypy core/`, Clean-Room MIT license audit, full `pytest` with `core/` coverage `>= 80%`, Cross-OS clean wheel E2E + session overhead `<= 1,500`, Zero-Illusion AST test hygiene blocking assertionless tests, `time.sleep()`, silent `except Exception: pass`, and unapproved `xfail`).
- `mypy scripts/`: **0 errors**.
- `python scripts/audit_step.py --step auto_qa_gate`: **`100.0/100` PASS** in `< 20s` wall time (parallel stdlib test sharding, zero skipped tests).
- GitHub Actions CI: **7/7 matrix jobs GREEN** (Ubuntu/macOS/Windows × Python 3.10/3.12 + Cross-OS Parity Gate).

## 4. Top 5 Pre-Mortem Failure Modes & Code Mitigations
| Failure Mode | Built-in Code Guard |
|---|---|
| Silent test theater (`assert True`, `xfail`, `time.sleep`) | AST scanner in `scripts/pre_push_check.py::check_test_hygiene` blocks commit/push. |
| Dependency or copyleft license creep in `core/` | `core/license_audit.py` + `core/step_auditor.py::_check_stdlib_purity` fail build automatically. |
| Localhost WebSocket / CDP hijacking or tab leak | Origin allowlist + loopback binding + `clearTimeout` cleanup in `core/ws_local.py`, `core/extension_bridge.py`, `extensions/tierforge-bridge/background.js`. |
| MCP tool rug-pull / schema drift | SHA-256 manifest pinning & `DRIFT_QUARANTINE` in `scripts/mcp_pin.py`. |
| Unbounded cloud token or USD spend on retry loops | `CostTracker` (`BudgetExceededError`), `MAX_RETRY_PER_ITEM <= 2`, and `output_trimmer` compression. |

## 5. One-Way Door Boundaries (Require Explicit Maintainer Approval)
- Public `git push` to `github.com/vieforge/vieforge`, publishing tags/wheels to PyPI, or publishing marketplace extensions.
- Breaking changes to public CLI subcommands (`vieforge`, `vieforge-mcp`, `vieforge-bench`) or `core/` public APIs.
- Adding any new optional dependency or changing license terms.
