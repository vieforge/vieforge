# 5 Battle-Tested Principles for Multi-Project AI Orchestration

*Distilled from operating parallel coding, batch extraction, and local-GPU agent workflows on consumer hardware. Every principle maps directly to executable guardrails inside this repository.*

---

## 1. Deterministic Code First, Local LLM Second, Cloud Last

Frontier Cloud models are expensive specialists, not log parsers or JSON formatters. Route every step to the cheapest layer that preserves exact correctness:

- **Tier 0 (Pure Python, `$0`):** Hashing, deduplication, regex/ANSI log trimming (`core/output_trimmer.py`), schema validation, secret redaction, and test execution. Trimming a 10,000-line CI log takes milliseconds with zero quality loss.
- **Tier 2 (Local 7B–8B LLM, `$0`):** Short (`<4K` context), schema-locked extraction and classification loops (`core/llm_router.py`). Do **not** ask an 8B local model to replace frontier models on multi-file engineering or long agentic contexts.
- **Tier 1 (Frontier Cloud):** Architecture, non-trivial debugging, code review, and final acceptance gates.

**Rule of thumb:** Always measure break-even honestly. Skip orchestration for 1-turn Q&A below the session overhead threshold (`1,039` tokens).

---

## 2. Per-Item Checkpoints Over Fragile Monolithic Runs

Network hiccups, context limits, and GPU OOM crashes are routine in long agent loops. Stateless retries re-process completed work and quietly multiply API bills.

- Register every unit of work under a project-isolated ID (`scoped_job_id(project_id, job_id)`) plus its input SHA-256 hash in SQLite WAL (`core/state_db.py`).
- Persist completion **per item**, not at the end of the job.
- On restart, skip every completed item with identical input hash and resume at item `N + 1` at `$0` extra spend.

**Proof in code:** Run `python benchmarks/run_benchmarks.py` to verify 1,000-item crash/resume at 600/1,000 with zero duplicate executions.

---

## 3. Hard Budget Ceilings and One-Way Door Brakes

Prompt instructions alone do not prevent runaway retry loops or accidental irreversible actions. Enforce mechanical stops outside the model:

- Default external or paid steps to `--dry-run`, cap retries at `<= 2` per item, and enforce atomic job + daily USD ceilings (`core/cost_tracker.py`).
- Separate **reversible internal actions** (local edits, unit tests, drafting) from **one-way doors** (public `git push`, package publication, payment/billing calls, credential rotation, destructive deletes).
- One-way doors require an explicit human approval gate — never silent autonomous execution.

**Rule of thumb:** If an error can cost money, leak credentials, or modify public state, guard it in Python rather than in a system prompt.

---

## 4. Design for Shared-Hardware Contention From Day One

On a developer workstation running 3+ agent workspaces simultaneously, uncoordinated access to one GPU or one spend ledger causes silent corruption and OOM crashes.

- Use OS advisory file locks (`fcntl` on POSIX, `msvcrt` on Windows) for cross-process safety with zero external services (`core/concurrency.py`).
- Coordinate local LLM residency with a **ref-counted VRAM lease** that unloads (`keep_alive=0`) only when the last active workspace finishes.
- Isolate heavy GPU workloads in child subprocesses behind an exclusive lock (`core/subprocess_runner.py`), and keep a **Zero OS-Mutation** boundary (never touch OS services, Registry, or network stacks).

---

## 5. Anti-Illusion Verification and Lean Context Discipline

An agent harness that reports fake savings or relies on theater tests is worse than no harness at all.

- Keep bootstrap instructions tiny (`AGENTS.md <= 60` lines, total overhead `<= 1,500` tokens) so every session starts lean.
- Split quality checks into **Core Contracts (must-pass binary gates)** and **Experience Scores** (`core/step_auditor.py`).
- Block test theater automatically via AST hygiene checks (`scripts/pre_push_check.py`): zero assertionless `assert True` tests, zero `time.sleep()`, zero silent `except Exception: pass`, and zero unapproved `xfail`.
- Flag measurement blind spots explicitly (`core/telemetry.py`): local telemetry only sees traffic routed through the harness, never hidden server-side reasoning tokens or host-IDE prompt replay.

---

*Related docs:* [benchmarks/README.md](../benchmarks/README.md) | [docs/REAL_WORLD_SAVINGS_BENCHMARK.md](REAL_WORLD_SAVINGS_BENCHMARK.md) | [docs/CROSS_OS_QUALITY_GATE.md](CROSS_OS_QUALITY_GATE.md) | [docs/OPEN_CORE_COCKPIT_CONTRACT.md](OPEN_CORE_COCKPIT_CONTRACT.md)
