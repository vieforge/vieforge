#!/usr/bin/env python3
"""Mandatory Pre-Push Verification Gate for VieForge (100% Python stdlib, $0).

Ensures EVERY push or release passes all quality gates locally before touching GitHub:
  1. Ruff lint (`ruff check .`)
  2. Clean-Room MIT License Audit (`python -m core.license_audit`)
  3. Full unit test suite (`pytest -q`)
  4. 2-Axis Cross-OS Verification (`verify_cross_os.py run --no-pytest`: Core Contracts,
     `session_overhead <= 1500`, clean wheel install E2E, real multi-process OS lock)

Can be invoked manually (`python scripts/pre_push_check.py`) or wired into `.git/hooks/pre-push`
via `python scripts/pre_push_check.py --install-hook`.
"""

from __future__ import annotations

import argparse
import shutil
import stat
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent


def _resolve_python() -> str:
    venv_py = REPO_ROOT / ".venv" / ("Scripts" if sys.platform == "win32" else "bin") / ("python.exe" if sys.platform == "win32" else "python")
    if venv_py.is_file():
        return str(venv_py)
    return sys.executable


def _resolve_ruff(py_exe: str) -> list[str]:
    venv_ruff = Path(py_exe).parent / ("ruff.exe" if sys.platform == "win32" else "ruff")
    if venv_ruff.is_file():
        return [str(venv_ruff)]
    if shutil.which("ruff"):
        return ["ruff"]
    return [py_exe, "-m", "ruff"]


def _run_step(title: str, cmd: list[str]) -> bool:
    print(f"[PRE-PUSH] {title}...", flush=True)
    proc = subprocess.run(cmd, cwd=str(REPO_ROOT), check=False)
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
    ruff_cmd = _resolve_ruff(py)

    verify_cmd = [py, "scripts/verify_cross_os.py", "run", "--step", "pre_push", "--no-pytest"]
    if args.skip_wheel:
        verify_cmd.append("--skip-wheel")

    steps: list[tuple[str, list[str]]] = [
        ("1/4 Ruff Lint", [*ruff_cmd, "check", "."]),
        ("2/4 Clean-Room MIT License Audit", [py, "-m", "core.license_audit"]),
        ("3/4 Unit Test Suite (pytest)", [py, "-m", "pytest", "-q"]),
        ("4/4 Cross-OS Verification (Core Gate + Clean Wheel E2E + OS Lock)", verify_cmd),
    ]

    for title, cmd in steps:
        if not _run_step(title, cmd):
            print("\n[BLOCKED] Push aborted because mandatory verification failed.", file=sys.stderr)
            return 1

    print("\n[ALL PRE-PUSH GATES PASSED] Safe to push to GitHub.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
