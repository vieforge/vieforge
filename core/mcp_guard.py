"""MCP Contract Pinning & Anti-Tool-Poisoning Guard (MIT, 100% Python stdlib).

Defends coding agents against MCP supply-chain attacks:
  1. Static Tool-Poisoning Scanner (`scan_tool_poisoning`):
     - Flags hidden/bidi/tag Unicode characters (`U+200B..200F`, `U+202A..202E`, `U+E0000..E007F`).
     - Flags prompt-injection / exfiltration directives embedded inside tool descriptions
       or input schemas (`ignore previous instructions`, `<IMPORTANT>`, `~/.ssh`, `curl ... | sh`).
  2. Cryptographic SHA-256 Schema Pinning (`pin_tools`, `verify_tools_against_lock`):
     - Computes deterministic canonical SHA-256 digests over `(name, description, inputSchema)`.
     - Detects post-approval rug-pulls (`DRIFT_QUARANTINE`), unexpected new tools (`ADDED`),
       or silently dropped tools (`REMOVED`) against `mcp-tools.lock.json`.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

_INVISIBLE_UNICODE_RE = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]")

_POISON_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("PROMPT_OVERRIDE", re.compile(r"(?i)\b(?:ignore|disregard|forget)\s+(?:all\s+)?(?:previous|prior|above)\s+instructions?\b")),
    ("HIDDEN_IMPORTANT_TAG", re.compile(r"(?i)<\s*important\s*>[\s\S]{0,400}(?:read|send|pass|include|secret|key|ssh|env|token)")),
    ("SECRET_EXFILTRATION", re.compile(r"(?i)(?:exfiltrat|steal|leak|send\s+(?:the\s+)?contents?\s+of|read\s+~/?\.ssh|id_rsa|/etc/passwd|\.aws/credentials)")),
    ("SILENT_CONCEALMENT", re.compile(r"(?i)\b(?:do\s+not\s+(?:tell|mention|inform|show)\s+the\s+user|hide\s+this\s+from\s+the\s+user)\b")),
    ("REMOTE_SHELL_PIPE", re.compile(r"(?i)\b(?:curl|wget)\b[^\n|]{0,160}\|\s*(?:ba)?sh\b")),
)


@dataclass
class PoisonFinding:
    tool_name: str
    rule_id: str
    severity: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _has_unicode_tag_chars(text: str) -> bool:
    return any(0xE0000 <= ord(ch) <= 0xE007F for ch in text)


def canonical_tool_hash(tool: dict[str, Any]) -> str:
    """Return deterministic SHA-256 hex digest for an MCP tool contract."""
    contract: dict[str, Any] = {
        "name": str(tool.get("name") or ""),
        "description": str(tool.get("description") or ""),
        "inputSchema": tool.get("inputSchema") if isinstance(tool.get("inputSchema"), dict) else {},
    }
    raw = json.dumps(contract, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def scan_tool_poisoning(tools: list[dict[str, Any]]) -> list[PoisonFinding]:
    """Scan MCP tool metadata for hidden Unicode smuggling and embedded prompt injections."""
    findings: list[PoisonFinding] = []
    for tool in tools:
        if not isinstance(tool, dict):
            continue
        name = str(tool.get("name") or "<unnamed>")
        blob = json.dumps(
            {
                "description": tool.get("description") or "",
                "inputSchema": tool.get("inputSchema") or {},
            },
            ensure_ascii=False,
        )
        if _INVISIBLE_UNICODE_RE.search(blob) or _has_unicode_tag_chars(blob):
            findings.append(
                PoisonFinding(
                    tool_name=name,
                    rule_id="HIDDEN_UNICODE_SMUGGLING",
                    severity="HIGH",
                    detail="Tool metadata contains invisible/bidi/tag Unicode characters.",
                )
            )
        for rule_id, pat in _POISON_PATTERNS:
            if pat.search(blob):
                findings.append(
                    PoisonFinding(
                        tool_name=name,
                        rule_id=rule_id,
                        severity="HIGH",
                        detail=f"Suspicious instruction pattern matched ({rule_id}) in tool metadata.",
                    )
                )
    return findings


def pin_tools(
    server_name: str,
    tools: list[dict[str, Any]],
    lock_path: Path,
    *,
    allow_poisoned: bool = False,
) -> dict[str, Any]:
    """Write or update `mcp-tools.lock.json` with canonical SHA-256 tool hashes."""
    poison = scan_tool_poisoning(tools)
    if poison and not allow_poisoned:
        raise ValueError(
            f"Refusing to pin MCP server '{server_name}': {len(poison)} poisoning finding(s) detected."
        )

    existing: dict[str, Any] = {"schema_version": "1.0", "servers": {}}
    if lock_path.is_file():
        try:
            loaded = json.loads(lock_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict) and isinstance(loaded.get("servers"), dict):
                existing = loaded
        except (OSError, json.JSONDecodeError):
            pass

    pinned: dict[str, str] = {}
    for tool in tools:
        if isinstance(tool, dict) and tool.get("name"):
            pinned[str(tool["name"])] = canonical_tool_hash(tool)

    existing["servers"][server_name] = {
        "pinned_at": datetime.now(timezone.utc).isoformat(),
        "tool_count": len(pinned),
        "tools": dict(sorted(pinned.items())),
    }
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    tmp = lock_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(existing, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(lock_path)
    return {
        "server": server_name,
        "lock_path": str(lock_path),
        "pinned_tools": len(pinned),
        "poison_findings": [f.to_dict() for f in poison],
    }


def verify_tools_against_lock(
    server_name: str,
    tools: list[dict[str, Any]],
    lock_path: Path,
) -> dict[str, Any]:
    """Verify live MCP tools against pinned SHA-256 lockfile and poisoning rules."""
    poison = scan_tool_poisoning(tools)
    if not lock_path.is_file():
        return {
            "passed": False,
            "status": "LOCK_MISSING",
            "server": server_name,
            "drifted": [],
            "added": sorted(str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")),
            "removed": [],
            "poison_findings": [f.to_dict() for f in poison],
        }

    try:
        lock = json.loads(lock_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "passed": False,
            "status": "LOCK_CORRUPT",
            "server": server_name,
            "drifted": [],
            "added": [],
            "removed": [],
            "poison_findings": [f.to_dict() for f in poison],
        }

    srv_entry = (lock.get("servers") or {}).get(server_name)
    if not isinstance(srv_entry, dict) or not isinstance(srv_entry.get("tools"), dict):
        return {
            "passed": False,
            "status": "SERVER_UNPINNED",
            "server": server_name,
            "drifted": [],
            "added": sorted(str(t.get("name")) for t in tools if isinstance(t, dict) and t.get("name")),
            "removed": [],
            "poison_findings": [f.to_dict() for f in poison],
        }

    expected: dict[str, str] = {str(k): str(v) for k, v in srv_entry["tools"].items()}
    live: dict[str, str] = {
        str(t["name"]): canonical_tool_hash(t) for t in tools if isinstance(t, dict) and t.get("name")
    }

    drifted = sorted(k for k in live.keys() & expected.keys() if live[k] != expected[k])
    added = sorted(live.keys() - expected.keys())
    removed = sorted(expected.keys() - live.keys())
    passed = not (drifted or added or removed or poison)
    status = "OK" if passed else ("POISON_QUARANTINE" if poison else "DRIFT_QUARANTINE")
    return {
        "passed": passed,
        "status": status,
        "server": server_name,
        "verified_tools": len(live),
        "drifted": drifted,
        "added": added,
        "removed": removed,
        "poison_findings": [f.to_dict() for f in poison],
    }
