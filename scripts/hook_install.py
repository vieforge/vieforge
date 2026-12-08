#!/usr/bin/env python3
"""1-Click Project-Scoped Hook Installer for Claude Code & Cursor (`vieforge hook-install`).

Installs deterministic PreToolUse / beforeShellExecution guardrails strictly inside the
target project directory (zero OS mutation; never touches system files or user profiles):
  - Claude Code (`.claude/settings.json`): rewrites noisy shell commands (`git`, `pytest`,
    `docker`, `npm`, `cargo`, `gradle`, `jest`, `vitest`, `terraform`, `kubectl`) through
    `vieforge wrap --` using strict `hookSpecificOutput.updatedInput` JSON, and hard-blocks
    (`exit 2` + stderr) destructive commands or `git commit --no-verify`.
  - Cursor (`.cursor/hooks.json`): installs `beforeShellExecution` guardrail returning
    `{"permission": "allow" | "deny", ...}` to block `git commit --no-verify` and unsafe ops.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

HOOK_SCRIPT_BODY = r'''#!/usr/bin/env python3
"""VieForge PreToolUse / beforeShellExecution hook (100% Python stdlib, <40ms).

Follows Claude Code strict JSON schema (`hookSpecificOutput.updatedInput`) and Cursor
`beforeShellExecution` (`permission`: allow/deny). Hard-blocks destructive commands and
`git commit --no-verify` via exit code 2 (fail-closed) without polluting stdout.
"""

from __future__ import annotations

import json
import re
import sys

_WRAP_PREFIXES = (
    "git ",
    "pytest",
    "python -m pytest",
    "docker ",
    "npm ",
    "pnpm ",
    "yarn ",
    "cargo ",
    "gradle ",
    "./gradlew ",
    "mvn ",
    "jest ",
    "vitest ",
    "terraform ",
    "kubectl ",
)

_BLOCK_PATTERNS = (
    re.compile(r"(?i)\bgit\s+commit\b[^\n]*--no-verify\b"),
    re.compile(r"(?i)\brm\s+-(?:[a-z]*r[a-z]*f|[a-z]*f[a-z]*r)\s+/(?:\s|$)"),
    re.compile(r"(?i)\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:ba)?sh\b"),
)


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0
    if not isinstance(payload, dict):
        return 0

    mode = "cursor" if "command" in payload and "tool_name" not in payload else "claude"
    if mode == "cursor":
        cmd = str(payload.get("command") or "").strip()
    else:
        if payload.get("tool_name") != "Bash":
            return 0
        tool_input = payload.get("tool_input") if isinstance(payload.get("tool_input"), dict) else {}
        cmd = str(tool_input.get("command") or "").strip()

    if not cmd:
        return 0

    for pat in _BLOCK_PATTERNS:
        if pat.search(cmd):
            msg = "Blocked by VieForge guardrail: destructive shell pattern or `git commit --no-verify` is forbidden."
            if mode == "cursor":
                print(json.dumps({"permission": "deny", "userMessage": msg, "agentMessage": msg}))
                return 0
            print(msg, file=sys.stderr)
            return 2

    if mode == "cursor":
        print(json.dumps({"permission": "allow"}))
        return 0

    # Skip commands already wrapped, compound chains, or heredocs to avoid shell escaping bugs
    if (
        cmd.startswith("vieforge ")
        or any(op in cmd for op in ("&&", "||", "|", ";", "<<", "\n", "`", "$("))
    ):
        return 0

    if any(cmd.startswith(prefix) for prefix in _WRAP_PREFIXES):
        response = {
            "hookSpecificOutput": {
                "hookEventName": "PreToolUse",
                "permissionDecision": "allow",
                "permissionDecisionReason": "Auto-compressed via vieforge wrap",
                "updatedInput": {"command": f"vieforge wrap -- {cmd}"},
            }
        }
        print(json.dumps(response))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
'''


def _merge_claude_settings(settings_path: Path, hook_cmd: str) -> dict[str, Any]:
    data: dict[str, Any] = {}
    if settings_path.is_file():
        try:
            loaded = json.loads(settings_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            pass
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    pre_list = hooks.setdefault("PreToolUse", [])
    if not isinstance(pre_list, list):
        pre_list = []
        hooks["PreToolUse"] = pre_list

    entry = {
        "matcher": "Bash",
        "hooks": [{"type": "command", "command": hook_cmd}],
    }
    already = any(
        isinstance(it, dict)
        and it.get("matcher") == "Bash"
        and any(isinstance(h, dict) and "pre_tool_use_wrap.py" in str(h.get("command", "")) for h in (it.get("hooks") or []))
        for it in pre_list
    )
    if not already:
        pre_list.append(entry)
    return data


def _merge_cursor_hooks(hooks_path: Path, hook_cmd: str) -> dict[str, Any]:
    data: dict[str, Any] = {"version": 1, "hooks": {}}
    if hooks_path.is_file():
        try:
            loaded = json.loads(hooks_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                data = loaded
        except (OSError, json.JSONDecodeError):
            pass
    hooks = data.setdefault("hooks", {})
    if not isinstance(hooks, dict):
        hooks = {}
        data["hooks"] = hooks
    shell_list = hooks.setdefault("beforeShellExecution", [])
    if not isinstance(shell_list, list):
        shell_list = []
        hooks["beforeShellExecution"] = shell_list

    already = any(
        isinstance(it, dict) and "pre_tool_use_wrap.py" in str(it.get("command", ""))
        for it in shell_list
    )
    if not already:
        shell_list.append({"command": hook_cmd})
    return data


def install_project_hooks(
    project_root: Path,
    *,
    target: str = "all",
    dry_run: bool = False,
) -> dict[str, Any]:
    """Install Claude Code and/or Cursor wrap+guardrail hooks inside `project_root`."""
    root = project_root.expanduser().resolve()
    hook_script = root / ".vieforge" / "hooks" / "pre_tool_use_wrap.py"
    py_exe = "python" if sys.platform == "win32" else "python3"
    claude_cmd = f'{py_exe} "$CLAUDE_PROJECT_DIR/.vieforge/hooks/pre_tool_use_wrap.py"'
    cursor_cmd = f"{py_exe} .vieforge/hooks/pre_tool_use_wrap.py"

    planned_files: list[str] = [str(hook_script)]
    claude_cfg_path = root / ".claude" / "settings.json"
    cursor_cfg_path = root / ".cursor" / "hooks.json"

    claude_cfg = _merge_claude_settings(claude_cfg_path, claude_cmd) if target in ("claude", "all") else None
    cursor_cfg = _merge_cursor_hooks(cursor_cfg_path, cursor_cmd) if target in ("cursor", "all") else None

    if claude_cfg is not None:
        planned_files.append(str(claude_cfg_path))
    if cursor_cfg is not None:
        planned_files.append(str(cursor_cfg_path))

    if not dry_run:
        hook_script.parent.mkdir(parents=True, exist_ok=True)
        hook_script.write_text(HOOK_SCRIPT_BODY, encoding="utf-8")
        if claude_cfg is not None:
            claude_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            claude_cfg_path.write_text(json.dumps(claude_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        if cursor_cfg is not None:
            cursor_cfg_path.parent.mkdir(parents=True, exist_ok=True)
            cursor_cfg_path.write_text(json.dumps(cursor_cfg, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

    return {
        "ok": True,
        "dry_run": dry_run,
        "target": target,
        "project_root": str(root),
        "files": planned_files,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge hook-install",
        description="Install project-scoped PreToolUse (Claude Code) & beforeShellExecution (Cursor) hooks.",
    )
    parser.add_argument("--target", choices=["claude", "cursor", "all"], default="all")
    parser.add_argument("--project", default=".", help="Target repository directory (default: current directory).")
    parser.add_argument("--dry-run", action="store_true", help="Preview files without writing to disk.")
    ns = parser.parse_args(argv)

    res = install_project_hooks(Path(ns.project), target=ns.target, dry_run=ns.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
