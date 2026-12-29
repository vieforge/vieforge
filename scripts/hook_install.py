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
import posixpath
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

_DANGEROUS_COMMAND_TOKENS = (
    "format c:",
    "reg delete",
    "netsh ",
    "sc config",
    "mkfs.",
    "dd if=",
)

_PIPE_EXEC_INTERPRETERS = frozenset(
    {
        "sh",
        "bash",
        "zsh",
        "dash",
        "ksh",
        "ash",
        "fish",
        "cmd",
        "powershell",
        "pwsh",
        "python",
        "perl",
        "ruby",
        "node",
        "nodejs",
        "cscript",
        "wscript",
        "mshta",
    }
)
_PYTHON_BIN_RE = re.compile(r"^python\d+(?:\.\d+)?$", re.IGNORECASE)
_SUDO_VALUE_FLAGS = frozenset(
    {
        "-u",
        "-g",
        "-c",
        "-p",
        "-h",
        "-r",
        "-t",
        "-U",
        "--user",
        "--group",
        "--login-class",
        "--prompt",
        "--host",
        "--role",
        "--type",
        "--other-user",
        "--chroot",
        "--chdir",
    }
)
_XARGS_VALUE_FLAGS = frozenset(
    {
        "-n",
        "-l",
        "-L",
        "-P",
        "-s",
        "-I",
        "-d",
        "-E",
        "-e",
        "-a",
        "--max-args",
        "--max-lines",
        "--max-procs",
        "--max-chars",
        "--replace",
        "--delimiter",
        "--eof",
        "--arg-file",
    }
)
_ENV_VALUE_FLAGS = frozenset({"-u", "-C", "--chdir"})
_CMD_CHAIN_SPLIT_RE = re.compile(r"(?:;|&&|\|\||\n)")
_SINGLE_PIPE_SPLIT_RE = re.compile(r"(?<!\|)\|(?!\|)")

_RM_PROTECTED_TREES = frozenset(
    {"/etc", "/usr", "/bin", "/sbin", "/boot", "/lib", "/lib64", "/sys", "/proc", "/dev", "/root"}
)
_RM_PROTECTED_EXACT = frozenset({"/", "/home", "/var", "/opt", "/__vf_home__"})
_RM_CMD_WRAPPERS = frozenset({"sudo", "env", "command", "busybox", "xargs", "nohup", "nice", "time"})
_RM_SHELL_EVAL_CMDS = frozenset({"sh", "bash", "zsh", "dash", "ksh", "ash"})
_RM_SEGMENT_SPLIT_RE = re.compile(r"(?:&&|\|\||[;\n|`]|\$\(|[()])")
_RM_HOME_PREFIX_RE = re.compile(r"^(?:\$\{home\}|\$home|~[a-z0-9_.-]*)(?=/|$)", re.IGNORECASE)
_RM_DRIVE_ROOT_RE = re.compile(r"^[a-z]:/?$", re.IGNORECASE)
_RM_MULTI_SLASH_RE = re.compile(r"/+")

_BLOCK_PATTERNS = (
    re.compile(r"\bgit\s+commit\b[^\n]*--no-verify\b", re.IGNORECASE),
    re.compile(
        r"\b(?:curl|wget)\b[^\n;]*\|\s*(?:[^\n;|]*\|\s*)*(?:(?:/[^\s|]+/)?(?:sudo|env)\s+(?:-[a-z0-9]+\s+(?:[^\s|]+\s+)?)*)?['\"]?(?:[a-z]:[/\\][^\s'\"]*|/[^\s|'\"]+/)?(?:sh|bash|zsh|dash|ksh|cmd|pwsh|powershell|python(?:\d+(?:\.\d+)?)?|perl|ruby|node)(?:\.exe)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:powershell|pwsh)(?:\.exe)?\b[^\n]*(?:(?:^|\s)[-/](?:e|ec|en|enc|encodedcommand)\b|invoke-expression|\biex\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:sh|bash|zsh|dash|ksh|source|python(?:\d+(?:\.\d+)?)?|perl|ruby|node)\b[^\n]*<\(\s*(?:curl|wget)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"(?:^|\s)\.\s+<\(\s*(?:curl|wget)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:sh|bash|zsh|dash|ksh|powershell|pwsh|cmd)(?:\.exe)?\b[^\n]*(?:(?:-c|/c|-command)\s*)['\"]?(?:\$\(|`)\s*(?:curl|wget)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:curl|wget)\b[^\n]*\|\s*tee\b[^\n]*(?:;|&&|\|\|)\s*(?:(?:sudo|env|command|busybox|xargs)(?:\s+-[a-z0-9-]{1,16}(?:\s+[^\s;&|]{1,32})?){0,3}\s+){0,3}['\"]?(?:[a-z]:[/\\][^\s'\"]*|/[^\s|'\"]+/)?(?:sh|bash|zsh|dash|ksh|ash|source|\.)(?:\.exe)?\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\beval\s+['\"]?(?:\$\(|`)\s*(?:curl|wget)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:rd|rmdir)\b[^\n]*(?:/s\b[^\n]*/q\b|/q\b[^\n]*/s\b)[^\n]*(?:['\"]?[a-z]:[/\\]+(?:['\"]|\s|$|\*)|\\(?:\s|$))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:remove-item|ri|del|erase)\b(?=[^\n]*-(?:recurse|r)\b)(?=[^\n]*-(?:force|fo)\b)[^\n]*\s+['\"]?(?:[a-z]:[/\\]+|/+)(?:['\"]|\s|$|\*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bshutil\.rmtree\s*\(\s*['\"](?:/+(?:(?:etc|usr|bin|sbin|boot|lib|lib64|sys|proc|dev|root)(?:/[^'\"]*)?|(?:home|var|opt)/?)?|[a-z]:[/\\]+)['\"]",
        re.IGNORECASE,
    ),
)


def _exe_basename(raw_tok: str) -> str:
    cleaned = raw_tok.strip().strip('"').strip("'")
    if not cleaned:
        return ""
    base = cleaned.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if base.endswith(".exe"):
        base = base[:-4]
    return base


def _is_piped_remote_exec(command: str) -> bool:
    for stmt in _CMD_CHAIN_SPLIT_RE.split(command):
        stages = _SINGLE_PIPE_SPLIT_RE.split(stmt)
        if len(stages) < 2:
            continue
        seen_fetcher = False
        for stage in stages:
            if not seen_fetcher:
                if re.search(r"\b(?:curl|wget)\b", stage, re.IGNORECASE):
                    seen_fetcher = True
                continue
            tokens = stage.strip().split()
            idx = 0
            while idx < len(tokens):
                tok = tokens[idx]
                base = _exe_basename(tok)
                if base == "sudo":
                    idx += 1
                    while idx < len(tokens) and tokens[idx].startswith("-"):
                        flag = tokens[idx]
                        idx += 1
                        if flag in _SUDO_VALUE_FLAGS and idx < len(tokens):
                            idx += 1
                    continue
                if base == "xargs":
                    idx += 1
                    while idx < len(tokens) and tokens[idx].startswith("-"):
                        flag = tokens[idx]
                        idx += 1
                        if flag == "--":
                            break
                        if flag in _XARGS_VALUE_FLAGS and idx < len(tokens):
                            idx += 1
                    continue
                if base == "command":
                    idx += 1
                    while idx < len(tokens) and tokens[idx] in ("-p", "--"):
                        flag = tokens[idx]
                        idx += 1
                        if flag == "--":
                            break
                    continue
                if base == "busybox":
                    idx += 1
                    continue
                if base == "env":
                    idx += 1
                    while idx < len(tokens):
                        etok = tokens[idx]
                        if etok in ("-s", "-S", "--split-string"):
                            idx += 1
                            break
                        if etok in _ENV_VALUE_FLAGS:
                            idx += 2
                            continue
                        if etok.startswith("-") or ("=" in etok and not etok.startswith(("/", "\\"))):
                            idx += 1
                            continue
                        break
                    continue
                break
            if idx >= len(tokens):
                continue
            exec_name = _exe_basename(tokens[idx])
            if exec_name in _PIPE_EXEC_INTERPRETERS or _PYTHON_BIN_RE.match(exec_name):
                return True
    return False


def _shell_tokens_linear(segment: str) -> list[str]:
    tokens: list[str] = []
    buf: list[str] = []
    in_quote: str | None = None
    i = 0
    n = len(segment)
    while i < n:
        ch = segment[i]
        if ch == "\\" and in_quote != "'" and i + 1 < n:
            nxt = segment[i + 1]
            if nxt in (" ", "\t", "/", "\\", '"', "'"):
                buf.append(nxt)
                i += 2
                continue
        if in_quote is not None:
            if ch == in_quote:
                in_quote = None
            else:
                buf.append(ch)
            i += 1
            continue
        if ch in ('"', "'"):
            in_quote = ch
            i += 1
            continue
        if ch.isspace():
            if buf:
                tokens.append("".join(buf))
                buf.clear()
            i += 1
            continue
        buf.append(ch)
        i += 1
    if buf:
        tokens.append("".join(buf))
    return tokens


def _is_dangerous_rm_target(raw_target: str) -> bool:
    t = raw_target.strip().replace("\\", "/")
    if not t:
        return False
    t = _RM_HOME_PREFIX_RE.sub("/__vf_home__", t)
    t_low = _RM_MULTI_SLASH_RE.sub("/", t.lower())
    raw_parts = [p for p in t_low.split("/") if p]
    if ".." in raw_parts:
        return True
    trimmed_parts = list(raw_parts)
    while trimmed_parts and trimmed_parts[-1] in (".", "*", "**", ".*"):
        trimmed_parts.pop()
    if _RM_DRIVE_ROOT_RE.match("/".join(trimmed_parts)):
        return True
    if not t_low.startswith("/"):
        return False
    norm_parts = [p for p in posixpath.normpath("/" + "/".join(trimmed_parts)).split("/") if p]
    while norm_parts and norm_parts[-1] in (".", "*", "**", ".*"):
        norm_parts.pop()
    norm = "/" + "/".join(norm_parts)
    if norm in _RM_PROTECTED_EXACT:
        return True
    return any(norm == p or norm.startswith(p + "/") for p in _RM_PROTECTED_TREES)


def _is_destructive_rm(command: str, _depth: int = 0) -> bool:
    if _depth > 2 or "rm" not in command.lower():
        return False
    for seg in _RM_SEGMENT_SPLIT_RE.split(command):
        if "rm" not in seg.lower():
            continue
        tokens = _shell_tokens_linear(seg)
        idx = 0
        while idx < len(tokens):
            base = _exe_basename(tokens[idx])
            if base in _RM_CMD_WRAPPERS:
                idx += 1
                while idx < len(tokens) and (
                    tokens[idx].startswith("-")
                    or (base == "env" and "=" in tokens[idx] and not tokens[idx].startswith(("/", "\\")))
                ):
                    tok = tokens[idx]
                    idx += 1
                    if idx < len(tokens) and (
                        (base == "sudo" and tok in _SUDO_VALUE_FLAGS)
                        or (base == "xargs" and tok in _XARGS_VALUE_FLAGS)
                        or (base == "env" and tok in _ENV_VALUE_FLAGS)
                    ):
                        idx += 1
                continue
            if base == "eval":
                if _is_destructive_rm(" ".join(tokens[idx + 1 :]), _depth + 1):
                    return True
                break
            if base in _RM_SHELL_EVAL_CMDS:
                j = idx + 1
                while j < len(tokens):
                    if tokens[j] in ("-c", "-lc", "-ic") and j + 1 < len(tokens):
                        if _is_destructive_rm(tokens[j + 1], _depth + 1):
                            return True
                        break
                    j += 1
                break
            if base == "rm":
                has_r = False
                has_f = False
                after_dd = False
                targets: list[str] = []
                for tok in tokens[idx + 1 :]:
                    low = tok.lower()
                    if not after_dd and tok == "--":
                        after_dd = True
                        continue
                    if not after_dd and low == "--no-preserve-root":
                        return True
                    if not after_dd and low == "--recursive":
                        has_r = True
                        continue
                    if not after_dd and low == "--force":
                        has_f = True
                        continue
                    if not after_dd and tok.startswith("-") and not tok.startswith("--") and len(tok) > 1:
                        slash_pos = tok.find("/")
                        if slash_pos > 1 and tok[1:slash_pos].isalpha():
                            flags = low[1:slash_pos]
                            if "r" in flags:
                                has_r = True
                            if "f" in flags:
                                has_f = True
                            targets.append(tok[slash_pos:])
                            continue
                        if tok[1:].isalpha():
                            flags = low[1:]
                            if "r" in flags:
                                has_r = True
                            if "f" in flags:
                                has_f = True
                            continue
                    targets.append(tok)
                if has_r and has_f and any(_is_dangerous_rm_target(tgt) for tgt in targets):
                    return True
            break
    return False


def _is_blocked_command(cmd: str) -> bool:
    lines = [" ".join(ln.lower().split()) for ln in cmd.splitlines()]
    normalized = "\n".join(ln for ln in lines if ln)
    if not normalized:
        return False
    if any(tok in normalized for tok in _DANGEROUS_COMMAND_TOKENS):
        return True
    if _is_piped_remote_exec(cmd):
        return True
    if _is_destructive_rm(cmd):
        return True
    if any(pat.search(normalized) is not None for pat in _BLOCK_PATTERNS):
        return True
    try:
        from core.policy_guard import _is_dangerous_command

        return bool(_is_dangerous_command(cmd))
    except Exception:
        return False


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

    if _is_blocked_command(cmd):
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
    from core.paths import ensure_utf8_stdio

    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="vieforge hook-install",
        description="Install project-scoped PreToolUse (Claude Code) & beforeShellExecution (Cursor) hooks.",
    )
    parser.add_argument("--target", choices=["claude", "cursor", "all"], default="all")
    parser.add_argument(
        "--project",
        "--custom-dir",
        dest="project",
        default=".",
        help="Target repository directory (default: current directory; alias: --custom-dir).",
    )
    parser.add_argument("--dry-run", action="store_true", help="Preview files without writing to disk.")
    ns = parser.parse_args(argv)

    res = install_project_hooks(Path(ns.project), target=ns.target, dry_run=ns.dry_run)
    print(json.dumps(res, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
