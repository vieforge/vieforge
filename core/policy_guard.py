"""Pluggable Role-Based Policy & Tool Execution Guard (100% Python stdlib, MIT Core).

Provides a clean, auditable policy enforcement boundary for teams and enterprise
deployments:
  - Role-based tool allowlists (`viewer`, `developer`, `operator`, `admin`)
  - Command prefix blocklist for shell/subprocess execution
  - Append-only JSONL policy audit log (`policy_audit.jsonl`)
  - Extension hook (`custom_authorizer`) for Enterprise SSO / SAML / OPA / RBAC add-ons
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable

from core.paths import default_data_dir

DEFAULT_ROLE_TOOLS: dict[str, set[str]] = {
    "viewer": {
        "preflight_env",
        "get_job_summary",
        "estimate_batch_dry_run",
        "diagnose_and_locate",
        "workspace_guard",
        "open_vieforge_panel",
    },
    "developer": {
        "preflight_env",
        "get_job_summary",
        "estimate_batch_dry_run",
        "diagnose_and_locate",
        "workspace_guard",
        "open_vieforge_panel",
        "run_local_batch",
        "run_trimmed_command",
        "ask_web_ai",
    },
    "operator": {
        "preflight_env",
        "get_job_summary",
        "estimate_batch_dry_run",
        "diagnose_and_locate",
        "workspace_guard",
        "open_vieforge_panel",
        "run_local_batch",
        "run_trimmed_command",
        "ask_web_ai",
    },
    "admin": {"*"},
}

DANGEROUS_COMMAND_TOKENS = (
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

DANGEROUS_COMMAND_REGEXES = (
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
        r"\brm\b(?=[^\n;|&)]*(?:-[a-z]*r[a-z]*\b|--recursive\b))(?=[^\n;|&)]*(?:-[a-z]*f[a-z]*\b|--force\b))[^\n;|&)]*(?:(?:\s+|(?:\s+-[a-z]*[rf][a-z]*))['\"`]?(?:\\*/+(?:(?:\.(?:/+(?:\*/*)?)?|\.\*/*|\*/*))?(?:['\"`]*(?:\s|$|[;|&)]))|\\*/+(?:etc|usr|bin|sbin|boot|lib|lib64|sys|proc|dev|root)(?:['\"`]*(?:\s|$|/|[;|&)*]))|\\*/+(?:home|var|opt)(?:/+(?:\*/*)?)?(?:['\"`]*(?:\s|$|[;|&)]))|(?:\\*/+|\$(?:home|\{home\})/|~[a-z0-9_.-]*/)(?:[^\s'\"`;|&)]*/)?\.\.(?:/|['\"`]*(?:\s|$|[;|&)*]))|(?:\$(?:home|\{home\})|~[a-z0-9_.-]*)(?:/+(?:\*/*)?)?(?:['\"`]*(?:\s|$|[;|&)])))|\s+['\"](?:\\*/+|\$(?:home|\{home\})/|~[a-z0-9_.-]*/)(?:[^'\"`;|&)\n]*/)?\.\.(?:/|['\"`]*(?:\s|$|[;|&)*]))|\s+--no-preserve-root\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:rd|rmdir)\b[^\n]*(?:/s\b[^\n]*/q\b|/q\b[^\n]*/s\b)[^\n]*(?:['\"]?[a-z]:[/\\](?:['\"]|\s|$|\*)|\\(?:\s|$))",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:remove-item|ri|del|erase)\b(?=[^\n]*-(?:recurse|r)\b)(?=[^\n]*-(?:force|fo)\b)[^\n]*\s+['\"]?(?:[a-z]:[/\\]|/)(?:['\"]|\s|$|\*)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\bshutil\.rmtree\s*\(\s*['\"](?:/|[a-z]:[/\\]{1,2})['\"]",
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
    """Detect `curl|wget` piped through any number of intermediate stages into a shell/interpreter."""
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


def _is_dangerous_command(command: str) -> bool:
    """Normalize whitespace per line and check literal destructive tokens, multi-stage pipes, and shell-injection patterns."""
    lines = [" ".join(ln.lower().split()) for ln in command.splitlines()]
    normalized = "\n".join(ln for ln in lines if ln)
    if not normalized:
        return False
    if any(tok in normalized for tok in DANGEROUS_COMMAND_TOKENS):
        return True
    if _is_piped_remote_exec(command):
        return True
    return any(rx.search(normalized) is not None for rx in DANGEROUS_COMMAND_REGEXES)


@dataclass(frozen=True)
class PolicyDecision:
    allowed: bool
    role: str
    action: str
    reason: str


class PolicyGuard:
    """Deterministic local RBAC + command guardrail with optional Enterprise hook."""

    def __init__(
        self,
        *,
        role_tools: dict[str, set[str]] | None = None,
        audit_log_path: Path | str | None = None,
        custom_authorizer: Callable[[str, str, dict[str, Any]], bool] | None = None,
    ) -> None:
        self.role_tools = role_tools or DEFAULT_ROLE_TOOLS
        self.audit_log_path = Path(audit_log_path) if audit_log_path else (default_data_dir() / "policy_audit.jsonl")
        self.custom_authorizer = custom_authorizer

    def _record(self, decision: PolicyDecision, actor: str, metadata: dict[str, Any]) -> None:
        entry = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "actor": actor,
            "role": decision.role,
            "action": decision.action,
            "allowed": decision.allowed,
            "reason": decision.reason,
            "metadata": metadata,
        }
        self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.audit_log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def authorize(
        self,
        *,
        role: str,
        action: str,
        actor: str = "local-user",
        command: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> PolicyDecision:
        meta = metadata or {}
        norm_role = role.strip().lower()
        allowed_tools = self.role_tools.get(norm_role)

        if allowed_tools is None:
            dec = PolicyDecision(False, norm_role, action, f"Unknown role: {norm_role}")
        elif "*" not in allowed_tools and action not in allowed_tools:
            dec = PolicyDecision(False, norm_role, action, f"Role '{norm_role}' is not permitted to invoke '{action}'")
        elif command and _is_dangerous_command(command):
            dec = PolicyDecision(False, norm_role, action, "Blocked dangerous OS/destructive command pattern")
        elif self.custom_authorizer is not None and not self.custom_authorizer(norm_role, action, meta):
            dec = PolicyDecision(False, norm_role, action, "Denied by custom enterprise authorizer")
        else:
            dec = PolicyDecision(True, norm_role, action, "Allowed")

        self._record(dec, actor=actor, metadata=meta)
        return dec
