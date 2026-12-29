pass — VieForge v0.9.7 verified (6/6 pre_push_check, 100/100 audit_step, 235/235 tests, 88.02% core cov, clean sdist 0.9.7 + clean wheel 0.9.7 + isolated python -I -S rm-guard parity + Windows SQLite handle/actual_cost_usd/dedup + IDE-scoped --project + zero internal IDs, 100% Python stdlib MIT)

# Verification Checklist (Clean-Room MIT)
- [x] `AGENTS.md` <= 60 lines (`15` lines) and `session_overhead_tokens <= 1,500` (`1,039` tokens)
- [x] `core/` 100% Python stdlib (`dependencies = []`) and Clean-Room MIT License Audit (`0` violations)
- [x] `ruff check .` (`0` errors), `mypy core/` + `mypy scripts/` (`0` errors)
- [x] Full `pytest` suite passes 100% with `core/` coverage `>= 80%` and Zero-Illusion AST hygiene (0 `assert True`, 0 `time.sleep()`, 0 silent `except Exception: pass`, 0 `xfail`)
- [x] `python scripts/pre_push_check.py` (6/6 gates PASS) and `python scripts/audit_step.py --step auto_qa_gate` (`100.0/100` PASS in `< 20s`)
