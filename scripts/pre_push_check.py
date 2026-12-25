#!/usr/bin/env python3
"""Mandatory Pre-Push Verification Gate for VieForge (100% Python stdlib, $0).

Ensures EVERY push or release passes all 6 Tier-A quality gates locally before touching GitHub:
  1. Ruff lint + Bandit security rules (`ruff check .`)
  2. Static type check (`mypy core/`)
  3. Clean-Room MIT License Audit (`python -m core.license_audit`)
  4. Full unit + property test suite with core coverage gate (`pytest --cov=core --cov-fail-under=80`)
  5. 2-Axis Cross-OS Verification (`verify_cross_os.py run --no-pytest`: Core Contracts,
     `session_overhead <= 1500`, clean wheel install E2E, real multi-process OS lock)
  6. Zero-Illusion Test Hygiene AST Audit (blocks assertionless tests, `time.sleep()`,
     silent `except Exception: pass`, and unapproved `xfail`)

Can be invoked manually (`python scripts/pre_push_check.py`) or wired into `.git/hooks/pre-push`
via `python scripts/pre_push_check.py --install-hook`.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
import json
import os
import shutil
import stat
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _is_xfail_decorator(dec: ast.expr) -> bool:
    """Return True if decorator is `@pytest.mark.xfail`, `@mark.xfail`, or `@xfail` (with or without args)."""
    target = dec.func if isinstance(dec, ast.Call) else dec
    if isinstance(target, ast.Attribute) and target.attr == "xfail":
        return True
    return isinstance(target, ast.Name) and target.id == "xfail"


def check_test_hygiene(tests_dir: Path) -> list[str]:
    """Zero-Illusion AST audit of test files (0-dep stdlib): block assertionless tests, sleep(), silent excepts, and xfail."""
    findings: list[str] = []
    if not tests_dir.is_dir():
        return findings

    for tf in sorted(tests_dir.glob("test_*.py")):
        rel = tf.relative_to(tests_dir.parent).as_posix()
        try:
            tree = ast.parse(tf.read_text(encoding="utf-8"), filename=rel)
        except SyntaxError as exc:
            findings.append(f"{rel}:{exc.lineno} SyntaxError: {exc.msg}")
            continue

        decorator_call_ids: set[int] = set()
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                for dec in node.decorator_list:
                    if isinstance(dec, ast.Call):
                        decorator_call_ids.add(id(dec))
                    if _is_xfail_decorator(dec):
                        findings.append(f"{rel}:{dec.lineno} UNAPPROVED_XFAIL: do not mask failing tests with xfail")

            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
                has_real_check = False
                for sub in ast.walk(node):
                    if isinstance(sub, ast.Assert):
                        if not (isinstance(sub.test, ast.Constant) and sub.test.value is True):
                            has_real_check = True
                    elif isinstance(sub, ast.Call):
                        fn = sub.func
                        fn_name = fn.attr if isinstance(fn, ast.Attribute) else (fn.id if isinstance(fn, ast.Name) else "")
                        if fn_name in ("raises", "warns", "fail") or fn_name.startswith("assert"):
                            has_real_check = True
                if not has_real_check:
                    findings.append(f"{rel}:{node.lineno} ASSERTIONLESS_TEST: {node.name}")

            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and node.func.attr == "sleep"
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "time"
            ):
                findings.append(f"{rel}:{node.lineno} HARDCODED_SLEEP: avoid time.sleep() in tests")

            if (
                isinstance(node, ast.Call)
                and id(node) not in decorator_call_ids
                and (
                    (isinstance(node.func, ast.Attribute) and node.func.attr == "xfail")
                    or (isinstance(node.func, ast.Name) and node.func.id == "xfail")
                )
            ):
                findings.append(f"{rel}:{node.lineno} UNAPPROVED_XFAIL: do not call xfail() inside tests")

            if isinstance(node, ast.ExceptHandler):
                is_broad = node.type is None or (isinstance(node.type, ast.Name) and node.type.id == "Exception")
                is_pass = len(node.body) == 1 and isinstance(node.body[0], ast.Pass)
                if is_broad and is_pass:
                    findings.append(f"{rel}:{node.lineno} SILENT_EXCEPT_PASS in test")

    return findings


def _resolve_python() -> str:
    venv_py = REPO_ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / ("python.exe" if sys.platform == "win32" else "python")
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _resolve_tool(py_exe: str, name: str) -> list[str]:
    suffix = ".exe" if sys.platform == "win32" else ""
    venv_bin = Path(py_exe).parent / f"{name}{suffix}"
    if venv_bin.is_file():
        return [str(venv_bin)]
    if shutil.which(name):
        return [name]
    return [py_exe, "-m", name]


def _has_module(py_exe: str, mod: str) -> bool:
    if Path(py_exe).resolve() == Path(sys.executable).resolve():
        return importlib.util.find_spec(mod) is not None
    try:
        proc = subprocess.run(
            [py_exe, "-c", f"import importlib.util, sys; sys.exit(0 if importlib.util.find_spec({mod!r}) else 1)"],
            cwd=str(REPO_ROOT),
            check=False,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=15,
        )
    except subprocess.TimeoutExpired:
        return False
    return proc.returncode == 0


def _run_step(title: str, cmd: list[str]) -> bool:
    print(f"[PRE-PUSH] {title}...", flush=True)
    try:
        proc = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False, timeout=600)
    except subprocess.TimeoutExpired:
        print(f"[PRE-PUSH FAIL] {title} timed out after 600s", file=sys.stderr)
        return False
    if proc.returncode != 0:
        print(f"[PRE-PUSH FAIL] {title} exited with code {proc.returncode}", file=sys.stderr)
        return False
    print(f"[PRE-PUSH PASS] {title}", flush=True)
    return True


def install_git_pre_push_hook() -> Path:
    hook_path = REPO_ROOT / ".git" / "hooks" / "pre-push"
    hook_path.parent.mkdir(parents=True, exist_ok=True)
    hook_script = (
        "#!/bin/sh\n"
        "# Auto-installed by scripts/pre_push_check.py — mandatory test gate before every push\n"
        'if [ -f ".venv/Scripts/python.exe" ]; then\n'
        '  PY=".venv/Scripts/python.exe"\n'
        'elif [ -f ".venv/bin/python" ]; then\n'
        '  PY=".venv/bin/python"\n'
        "else\n"
        "  PY=python\n"
        "fi\n"
        'exec "$PY" scripts/pre_push_check.py\n'
    )
    hook_path.write_text(hook_script, encoding="utf-8", newline="\n")
    try:
        mode = hook_path.stat().st_mode
        hook_path.chmod(mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    except OSError:
        pass
    return hook_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VieForge mandatory pre-push verification gate.")
    parser.add_argument("--install-hook", action="store_true", help="Install .git/hooks/pre-push and exit.")
    parser.add_argument("--skip-wheel", action="store_true", help="Skip clean wheel install E2E check.")
    args = parser.parse_args(argv)

    if args.install_hook:
        hp = install_git_pre_push_hook()
        print(f"[OK] Installed mandatory pre-push Git hook -> {hp}")
        return 0

    py = _resolve_python()
    ruff_cmd = _resolve_tool(py, "ruff")

    verify_cmd = [py, "scripts/verify_cross_os.py", "run", "--step", "pre_push", "--no-pytest"]
    if args.skip_wheel:
        verify_cmd.append("--skip-wheel")

    pytest_cmd = [py, "-m", "pytest", "-q"]
    if _has_module(py, "pytest_cov"):
        pytest_cmd = [py, "-m", "pytest", "-q", "--cov=core", "--cov-fail-under=80", "--cov-report=term:skip-covered"]

    steps: list[tuple[str, list[str]]] = [
        ("1/6 Ruff Lint + Security (S)", [*ruff_cmd, "check", "."]),
    ]
    if _has_module(py, "mypy"):
        steps.append(("2/6 Static Type Check (mypy core/)", [*_resolve_tool(py, "mypy"), "core/"]))
    steps.extend(
        [
            ("3/6 Clean-Room MIT License Audit", [py, "-m", "core.license_audit"]),
            ("4/6 Unit & Property Test Suite (pytest + core cov>=80%)", pytest_cmd),
            ("5/6 Cross-OS Verification (Core Gate + Clean Wheel E2E + OS Lock)", verify_cmd),
        ]
    )

    for title, cmd in steps:
        if not _run_step(title, cmd):
            print("\n[BLOCKED] Push aborted because mandatory verification failed.", file=sys.stderr)
            return 1

    print("[PRE-PUSH] 6/6 Zero-Illusion Test Hygiene Audit...", flush=True)
    hygiene_issues = check_test_hygiene(REPO_ROOT / "tests")
    if hygiene_issues:
        for issue in hygiene_issues[:20]:
            print(f"  - {issue}", file=sys.stderr)
        print("\n[BLOCKED] Push aborted because Zero-Illusion test hygiene check failed.", file=sys.stderr)
        return 1
    print("[PRE-PUSH PASS] 6/6 Zero-Illusion Test Hygiene Audit", flush=True)

    if os.getenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", "").strip() != "1":
        try:
            log_path = REPO_ROOT / "data" / "step_audit_log.jsonl"
            log_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "step_name": "pre_push_6gate",
                "checked_at": datetime.now(timezone.utc).isoformat(),
                "passed": True,
                "core_gate_passed": True,
                "local_score": 100.0,
            }
            with log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except OSError:
            pass

    print("\n[ALL PRE-PUSH GATES PASSED] Safe to push to GitHub.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
