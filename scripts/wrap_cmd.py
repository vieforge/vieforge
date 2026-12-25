#!/usr/bin/env python3
"""Transparent CLI Output Compressor Wrapper (`vieforge wrap`).

Runs any developer command (git, docker, npm, cargo, pytest, ruff, mypy, etc.),
preserves the exact exit code, redacts secrets, compresses noisy stdout/stderr by
60-90% before it enters your AI coding agent's context window, and records savings
to `data/step_audit_log.jsonl` (unless `TIERFORGE_DISABLE_LIVE_AUDIT_LOG=1`).

Zero external dependencies; 100% Python stdlib; zero OS mutation.
"""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.output_trimmer import trim_output
from core.paths import default_data_dir

_CMD_MODE_HINTS: dict[str, str] = {
    "git": "git",
    "docker": "docker",
    "docker-compose": "docker",
    "npm": "npm",
    "pnpm": "npm",
    "yarn": "npm",
    "bun": "npm",
    "cargo": "cargo",
    "gradle": "gradle",
    "gradlew": "gradle",
    "mvn": "gradle",
    "mvnw": "gradle",
    "jest": "jest",
    "vitest": "jest",
    "terraform": "terraform",
    "tofu": "terraform",
    "kubectl": "kubectl",
    "pytest": "pytest",
    "ruff": "linter",
    "mypy": "linter",
    "flake8": "linter",
    "tsc": "linter",
    "eslint": "linter",
}


def infer_mode_from_cmd(cmd: list[str]) -> str:
    if not cmd:
        return "auto"
    exe = Path(cmd[0]).name.lower()
    for suffix in (".exe", ".cmd", ".bat", ".sh"):
        if exe.endswith(suffix):
            exe = exe[: -len(suffix)]
    if exe in _CMD_MODE_HINTS:
        return _CMD_MODE_HINTS[exe]
    if len(cmd) >= 3 and cmd[1] == "-m":
        mod = cmd[2].strip().lower()
        if mod in _CMD_MODE_HINTS:
            return _CMD_MODE_HINTS[mod]
    return "auto"


def _print_install_hint() -> None:
    print(
        "# VieForge Wrap — 1-Click Terminal Compression Setup (Zero OS Mutation)\n"
        "# Add any of these optional aliases to your shell profile or project hook:\n\n"
        "# PowerShell ($PROFILE):\n"
        "function vf { vieforge wrap -- @args }\n\n"
        "# Bash / Zsh (~/.bashrc or ~/.zshrc):\n"
        "alias vf='vieforge wrap --'\n\n"
        "# Usage examples (preserves exact exit code & redacts secrets):\n"
        "vieforge wrap -- git status\n"
        "vieforge wrap -- pytest -v\n"
        "vieforge wrap -- docker build .\n"
        "vieforge wrap -- npm test\n"
        "vieforge wrap -- cargo build\n"
    )


def _record_wrap_savings(mode: str, saved_chars: int, raw_chars: int, rc: int) -> None:
    if os.getenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", "").strip() == "1":
        return
    if rc != 0 or saved_chars < 200:
        return
    try:
        data_dir = default_data_dir()
        data_dir.mkdir(parents=True, exist_ok=True)
        entry = {
            "step_name": f"cli_wrap_{mode}",
            "checked_at": datetime.now(timezone.utc).isoformat(),
            "passed": True,
            "local_score": 100.0,
            "raw_chars": raw_chars,
            "saved_chars": saved_chars,
            "saved_tokens_est": max(1, (saved_chars + 3) // 4),
        }
        with (data_dir / "step_audit_log.jsonl").open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge wrap",
        description="Run a shell command and compress noisy output for AI coding agents.",
    )
    parser.add_argument(
        "--mode",
        default="auto",
        choices=[
            "auto",
            "git",
            "docker",
            "npm",
            "cargo",
            "gradle",
            "jest",
            "terraform",
            "kubectl",
            "pytest",
            "linter",
            "js_stack",
            "go_rust",
            "generic",
        ],
        help="Compression profile (default: auto-detect from command and output).",
    )
    parser.add_argument("--max-lines", type=int, default=60, help="Maximum trimmed output lines (default: 60).")
    parser.add_argument("--max-chars", type=int, default=4000, help="Maximum trimmed output chars (default: 4000).")
    parser.add_argument("--timeout", type=float, default=300.0, help="Maximum runtime in seconds (default: 300).")
    parser.add_argument("--quiet-meta", action="store_true", help="Suppress the 1-line savings footer on stderr.")
    parser.add_argument("--install-hint", action="store_true", help="Print copy-paste shell alias snippets and exit.")
    parser.add_argument("cmd", nargs=argparse.REMAINDER, help="Command to execute after `--`.")

    raw_args = list(sys.argv[1:] if argv is None else argv)
    ns = parser.parse_args(raw_args)

    if ns.install_hint:
        _print_install_hint()
        return 0

    cmd = list(ns.cmd)
    if cmd and cmd[0] == "--":
        cmd = cmd[1:]
    if not cmd:
        parser.print_help()
        return 2

    effective_mode = ns.mode if ns.mode != "auto" else infer_mode_from_cmd(cmd)
    try:
        proc = subprocess.run(  # noqa: S603
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            check=False,
            timeout=max(1.0, float(ns.timeout)),
        )
    except subprocess.TimeoutExpired:
        print(f"vieforge wrap: command timed out after {max(1.0, float(ns.timeout)):.1f}s: {cmd[0]}", file=sys.stderr)
        return 124
    except FileNotFoundError:
        print(f"vieforge wrap: command not found: {cmd[0]}", file=sys.stderr)
        return 127
    except OSError as exc:
        print(f"vieforge wrap: failed to launch '{cmd[0]}': {exc}", file=sys.stderr)
        return 126

    out_trim = trim_output(
        proc.stdout or "",
        max_lines=max(4, ns.max_lines),
        max_chars=max(200, ns.max_chars),
        redact_secrets=True,
        mode=effective_mode,
    )
    err_trim = trim_output(
        proc.stderr or "",
        max_lines=max(4, ns.max_lines // 2),
        max_chars=max(200, ns.max_chars // 2),
        redact_secrets=True,
        mode=effective_mode,
    )

    if out_trim.text:
        print(out_trim.text)
    if err_trim.text:
        print(err_trim.text, file=sys.stderr)

    raw_total = out_trim.raw_chars + err_trim.raw_chars
    trimmed_total = out_trim.trimmed_chars + err_trim.trimmed_chars
    saved_chars = max(0, raw_total - trimmed_total)
    saved_pct = round((saved_chars / raw_total) * 100.0, 1) if raw_total > 0 else 0.0
    saved_toks = (saved_chars + 3) // 4

    detected = out_trim.detected_mode if out_trim.raw_chars >= err_trim.raw_chars else err_trim.detected_mode
    _record_wrap_savings(detected, saved_chars, raw_total, proc.returncode)

    if not ns.quiet_meta and saved_pct >= 15.0 and saved_chars >= 120:
        print(
            f"[vieforge wrap | mode={detected} | -{saved_pct:.1f}% (~{saved_toks:,} tok saved)]",
            file=sys.stderr,
        )
    return int(proc.returncode)


if __name__ == "__main__":
    raise SystemExit(main())
