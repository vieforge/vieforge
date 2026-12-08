# AGENTS.md — TierForge / VieForge Harness

**Rule:** *Code First, Local LLM Second, Cloud Last* (70–90% lower Cloud token burn).

1. **3-Tier Delegation:**
   - **Tier 1 (Cloud Brain):** Architecture, code edits, reviews, root-cause debugging, Approval Gates.
   - **Tier 2 (Local `$0`):** Deterministic Python + SQLite checkpoints (`core/state_db.py`) + Ollama (`core/llm_router.py`).
   - **Tier 3 (Isolated Muscle):** Child GPU subprocesses (`core/subprocess_runner.py`, `exclusive_gpu=True`) and paid APIs behind `--dry-run`, `MAX_RETRY_PER_ITEM <= 2`, `MAX_JOB_USD`, `DAILY_USD_CAP` (`core/cost_tracker.py`).
2. **Concurrency:** Pass `project_id` to `scoped_job_id()`, use `LLMRouter.batch_session()`, and `exclusive_gpu=True` for heavy GPU runs.
3. **Hard Guardrails:**
   - **Zero OS-Mutation:** Never edit OS services, Registry, network stacks, or pagefiles.
   - **Clean-Room MIT:** `core/` stays 100% Python stdlib; never embed `BUSL-1.1`, `AGPL-3.0`, or `CC-BY-NC`.
   - **Strict Repo Scope:** Stay inside this repo; never touch sibling repos.
   - **Verify Before Push:** Run `python scripts/pre_push_check.py`.
4. **Beginner Setup:** Follow [AGENT_INSTALL.md](AGENT_INSTALL.md) (`python scripts/quick_setup.py`).
