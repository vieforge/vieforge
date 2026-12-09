#!/usr/bin/env python3
"""CLI for MCP Contract Pinning & Anti-Tool-Poisoning (`vieforge mcp-pin`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.mcp_guard import pin_tools, scan_tool_poisoning, verify_tools_against_lock


def _load_manifest_tools(manifest_path: Path) -> list[dict[str, Any]]:
    raw = json.loads(manifest_path.read_text(encoding="utf-8"))
    if isinstance(raw, list):
        return [t for t in raw if isinstance(t, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("tools"), list):
        return [t for t in raw["tools"] if isinstance(t, dict)]
    raise ValueError("Manifest JSON must be a list of tool objects or {'tools': [...]}.")


def _default_vieforge_tools() -> list[dict[str, Any]]:
    from scripts.mcp_server import (
        tool_ask_web_ai,
        tool_diagnose_and_locate,
        tool_estimate_batch_dry_run,
        tool_get_job_summary,
        tool_open_vieforge_panel,
        tool_preflight_env,
        tool_run_local_batch,
        tool_run_trimmed_command,
        tool_workspace_guard,
    )

    funcs = [
        ("preflight_env", tool_preflight_env),
        ("run_trimmed_command", tool_run_trimmed_command),
        ("estimate_batch_dry_run", tool_estimate_batch_dry_run),
        ("run_local_batch", tool_run_local_batch),
        ("get_job_summary", tool_get_job_summary),
        ("diagnose_and_locate", tool_diagnose_and_locate),
        ("workspace_guard", tool_workspace_guard),
        ("ask_web_ai", tool_ask_web_ai),
        ("open_vieforge_panel", tool_open_vieforge_panel),
    ]
    return [
        {
            "name": name,
            "description": (fn.__doc__ or "").strip(),
            "inputSchema": {"type": "object", "properties": {k: {"type": "string"} for k in fn.__code__.co_varnames[: fn.__code__.co_argcount]}},
        }
        for name, fn in funcs
    ]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge mcp-pin",
        description="Pin & verify MCP tool schemas with SHA-256 + anti-tool-poisoning scan.",
    )
    parser.add_argument("action", choices=["pin", "verify", "scan"], help="Operation to run.")
    parser.add_argument("--server", default="vieforge-lens", help="MCP server name in lockfile.")
    parser.add_argument("--manifest", default="", help="Path to JSON file containing MCP `tools/list` output.")
    parser.add_argument("--lock", default=".vieforge/mcp-tools.lock.json", help="Lockfile path.")
    ns = parser.parse_args(argv)

    tools = _load_manifest_tools(Path(ns.manifest)) if ns.manifest else _default_vieforge_tools()
    lock_path = Path(ns.lock)

    if ns.action == "scan":
        findings = [f.to_dict() for f in scan_tool_poisoning(tools)]
        print(json.dumps({"server": ns.server, "tools_scanned": len(tools), "passed": not findings, "findings": findings}, indent=2))
        return 0 if not findings else 1

    if ns.action == "pin":
        try:
            res = pin_tools(ns.server, tools, lock_path)
            print(json.dumps(res, indent=2))
            return 0
        except ValueError as exc:
            print(json.dumps({"passed": False, "error": str(exc)}, indent=2), file=sys.stderr)
            return 1

    res = verify_tools_against_lock(ns.server, tools, lock_path)
    print(json.dumps(res, indent=2))
    return 0 if res.get("passed") else 1


if __name__ == "__main__":
    raise SystemExit(main())
