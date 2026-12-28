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
    "rm -rf /",
    "format c:",
    "reg delete",
    "netsh ",
    "sc config",
    "mkfs.",
    "dd if=",
)

DANGEROUS_COMMAND_REGEXES = (
    re.compile(
        r"\b(?:curl|wget)\b[^|\n]*\|\s*(?:(?:/[^\s|]+/)?(?:sudo|env)\s+(?:-[a-z0-9]+\s+)*)?(?:/[^\s|]+/)?(?:sh|bash|zsh|dash|ksh|pwsh|powershell|python(?:\d+(?:\.\d+)?)?|perl|ruby|node)\b",
        re.IGNORECASE,
    ),
    re.compile(
        r"\b(?:powershell|pwsh)\b[^\n]*(?:-(?:e|ec|en|enc|encodedcommand)\b|invoke-expression|\biex\b)",
        re.IGNORECASE,
    ),
    re.compile(
        r"\brm\b(?=[^\n]*(?:-[a-z]*r[a-z]*\b|--recursive\b))(?=[^\n]*(?:-[a-z]*f[a-z]*\b|--force\b))[^\n]*(?:\s+/(?:\s|$|\*)|\s+--no-preserve-root\b)",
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


def _is_dangerous_command(command: str) -> bool:
    """Normalize whitespace and check both literal destructive tokens and obfuscated shell-injection patterns."""
    normalized = " ".join(command.lower().split())
    if not normalized:
        return False
    if any(tok in normalized for tok in DANGEROUS_COMMAND_TOKENS):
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
