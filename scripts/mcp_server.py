#!/usr/bin/env python3
"""Lightweight MCP Worker Server exposing TierForge Tier 2/3 tools to Cloud Agents.

Works with Antigravity, Claude Code, Cursor, Windsurf, and Codex CLI.
All tool responses are compact JSON so Tier 1 Cloud Agents save 70-90% context tokens.

Run:
  python mcp/worker_mcp_server.py            # Starts stdio MCP server (requires `mcp` extra)
  python mcp/worker_mcp_server.py --check    # Self-check tool functions without MCP SDK
"""

from __future__ import annotations

import argparse
import contextlib
import csv
import glob
import json
import os
import shlex
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.agent_log_scanner import scan_local_agent_usage
from core.cdp_bridge import discover_cdp_endpoints, run_tier1_cdp
from core.cost_tracker import CostTracker
from core.error_memory import ErrorMemory
from core.extension_bridge import ExtensionBridgeClient
from core.fault_locator import locate_fault
from core.impact_guard import assess_impact
from core.llm_router import LLMRouter
from core.output_trimmer import compact_job_summary, redact_secrets_text, trim_output
from core.paths import default_data_dir, ensure_utf8_stdio
from core.policy_guard import DEFAULT_ROLE_TOOLS, PolicyGuard
from core.qa_logger import emit_mcp_tool_span
from core.repair_loop import RepairLoopManager
from core.repo_map import build_repo_map
from core.state_db import StateDB, compute_input_hash, scoped_job_id
from core.subprocess_runner import run_isolated
from core.vram_manager import recommend_local_model
from core.workspace_snapshot import WorkspaceSnapshotManager
from scripts.benchmark_token_savings import run_all_benchmarks
from scripts.preflight_check import run_preflight
from scripts.savings_report import collect_project_savings

PANEL_APP_URI = "ui://vieforge/panel.html"
PANEL_HTML_PATH = REPO_ROOT / "plugins" / "vieforge-lens" / "ui" / "panel.html"
PANEL_BUNDLED_HTML_PATH = REPO_ROOT / "core" / "_bundled_assets" / "plugins" / "vieforge-lens" / "ui" / "panel.html"

_ENV_DB = os.getenv("TIERFORGE_STATE_DB", "").strip()
DEFAULT_DB = Path(_ENV_DB).expanduser() if _ENV_DB else (default_data_dir() / "tierforge_state.db")


def _resolve_effective_mcp_role(requested_role: str, default_role: str) -> str:
    """Resolve MCP role without allowing callers to escalate above `TIERFORGE_MCP_ROLE`.

    Callers may only keep the trusted environment role, downgrade to a strict subset role,
    or pass an unknown role (which fails closed inside `PolicyGuard` as `policy_denied`).
    """
    env_role = (os.getenv("TIERFORGE_MCP_ROLE", default_role) or "").strip().lower() or default_role.lower()
    req_role = (requested_role or "").strip().lower()
    if not req_role or req_role == env_role:
        return env_role

    env_tools = DEFAULT_ROLE_TOOLS.get(env_role)
    if env_tools is None:
        return env_role

    req_tools = DEFAULT_ROLE_TOOLS.get(req_role)
    if req_tools is None:
        return req_role

    if "*" in env_tools:
        return req_role
    if "*" in req_tools:
        return env_role
    return req_role if req_tools < env_tools else env_role


def tool_preflight_env() -> str:
    """Return compact JSON of Python, SQLite, Ollama, GPU profile, and recommended local model."""
    url = os.getenv("TIERFORGE_LLM_BASE_URL", "http://127.0.0.1:11434")
    report = run_preflight(url)
    report["recommended_local_model"] = recommend_local_model()
    return compact_job_summary(report)


def tool_run_trimmed_command(
    command: str,
    cwd: str = "",
    timeout_sec: float = 120.0,
    max_lines: int = 60,
    role: str = "",
    sandbox_root: str = "",
) -> str:
    """Run a shell command in an isolated child process guarded by PolicyGuard & sandbox_root."""
    raw_parts = shlex.split(command, posix=(os.name != "nt"))
    parts = [
        p[1:-1] if len(p) >= 2 and p[0] == p[-1] and p[0] in ('"', "'") else p
        for p in raw_parts
    ]
    if not parts:
        return compact_job_summary({"error": "Empty command."})

    effective_cwd = cwd or str(REPO_ROOT)
    effective_role = _resolve_effective_mcp_role(role, "developer")
    guard = PolicyGuard()
    decision = guard.authorize(
        role=effective_role,
        action="run_trimmed_command",
        actor="mcp-worker",
        command=command,
        metadata={"cwd": effective_cwd},
    )
    if not decision.allowed:
        return compact_job_summary(
            {
                "error": "policy_denied",
                "reason": decision.reason,
                "role": decision.role,
                "returncode": 126,
            }
        )

    effective_sandbox = (
        sandbox_root.strip()
        or os.getenv("TIERFORGE_MCP_SANDBOX_ROOT", "").strip()
        or effective_cwd
    )
    try:
        res = run_isolated(
            parts,
            cwd=effective_cwd,
            timeout_sec=timeout_sec,
            max_output_lines=max_lines,
            sandbox_root=effective_sandbox,
        )
    except PermissionError as exc:
        return compact_job_summary(
            {
                "error": "sandbox_violation",
                "reason": str(exc),
                "returncode": 126,
            }
        )
    return compact_job_summary(res.to_dict())


def tool_estimate_batch_dry_run(
    provider: str,
    item_count: int,
    avg_input_tokens: int = 1500,
    avg_output_tokens: int = 500,
) -> str:
    """Estimate job cost via pricing.json before spending and report approval-gate status."""
    tracker = CostTracker(job_id="dry_run_preview")
    est = tracker.estimate_dry_run(
        provider=provider,
        item_count=item_count,
        avg_input_tokens=avg_input_tokens,
        avg_output_tokens=avg_output_tokens,
    )
    return compact_job_summary(est.to_dict())


_BINARY_SUFFIXES = {
    ".png", ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".bmp",
    ".mp4", ".mov", ".mkv", ".avi", ".mp3", ".wav", ".flac",
    ".zip", ".tar", ".gz", ".7z", ".rar", ".pdf", ".exe", ".dll",
    ".so", ".dylib", ".pyc", ".whl", ".db", ".sqlite", ".sqlite3",
}


def _load_disk_items(
    *,
    input_path: str = "",
    input_glob: str = "",
    max_chars_per_item: int = 8000,
) -> tuple[list[dict[str, str]], str, int]:
    """Load batch items directly from disk so Tier 1 Cloud never pays to transmit file contents."""
    items: list[dict[str, str]] = []
    total_raw_chars = 0
    cap = max(200, int(max_chars_per_item))

    if input_path:
        p = Path(input_path).expanduser()
        if not p.exists():
            raise FileNotFoundError(f"input_path not found: {p}")

        if p.is_file():
            suffix = p.suffix.lower()
            if suffix in (".jsonl", ".ndjson"):
                for lineno, line in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
                    s = line.strip()
                    if not s:
                        continue
                    obj = json.loads(s)
                    if isinstance(obj, dict):
                        item_id = str(obj.get("id") or f"line_{lineno}")
                        text = str(obj.get("text") or obj.get("content") or obj.get("body") or json.dumps(obj, ensure_ascii=False))
                    else:
                        item_id = f"line_{lineno}"
                        text = str(obj)
                    total_raw_chars += len(text)
                    items.append({"id": item_id, "text": text[:cap]})
                return items, "disk_jsonl", total_raw_chars

            if suffix == ".json":
                data = json.loads(p.read_text(encoding="utf-8", errors="replace"))
                if not isinstance(data, list):
                    raise ValueError(f"JSON input file must contain a list of items: {p}")
                for idx, entry in enumerate(data, start=1):
                    if isinstance(entry, dict):
                        item_id = str(entry.get("id") or f"item_{idx}")
                        text = str(entry.get("text") or entry.get("content") or entry.get("body") or json.dumps(entry, ensure_ascii=False))
                    else:
                        item_id = f"item_{idx}"
                        text = str(entry)
                    total_raw_chars += len(text)
                    items.append({"id": item_id, "text": text[:cap]})
                return items, "disk_json", total_raw_chars

            if suffix == ".csv":
                with p.open("r", encoding="utf-8", errors="replace", newline="") as fh:
                    reader = csv.DictReader(fh)
                    for idx, row in enumerate(reader, start=1):
                        item_id = str(row.get("id") or f"row_{idx}")
                        text = str(
                            row.get("text")
                            or row.get("content")
                            or " | ".join(f"{k}={v}" for k, v in row.items() if v is not None)
                        )
                        total_raw_chars += len(text)
                        items.append({"id": item_id, "text": text[:cap]})
                return items, "disk_csv", total_raw_chars

            text = p.read_text(encoding="utf-8", errors="replace")
            total_raw_chars += len(text)
            items.append({"id": p.name, "text": text[:cap]})
            return items, "disk_file", total_raw_chars

        # Directory mode
        pattern = input_glob or "*"
        candidates = sorted(f for f in p.glob(pattern) if f.is_file())
        for f in candidates:
            if f.suffix.lower() in _BINARY_SUFFIXES or f.name.startswith("."):
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if not text.strip():
                continue
            rel_id = str(f.relative_to(p)).replace("\\", "/")
            total_raw_chars += len(text)
            items.append({"id": rel_id, "text": text[:cap]})
        return items, "disk_dir", total_raw_chars

    if input_glob:
        matched = sorted(Path(m) for m in glob.glob(input_glob, recursive=True) if Path(m).is_file())
        for f in matched:
            if f.suffix.lower() in _BINARY_SUFFIXES or f.name.startswith("."):
                continue
            text = f.read_text(encoding="utf-8", errors="replace")
            if not text.strip():
                continue
            total_raw_chars += len(text)
            items.append({"id": str(f).replace("\\", "/"), "text": text[:cap]})
        return items, "disk_glob", total_raw_chars

    raise ValueError("Provide either items_json, input_path, or input_glob.")


def tool_run_local_batch(
    job_id: str,
    items_json: str = "",
    system_prompt: str = "Extract a concise JSON summary.",
    required_keys_csv: str = "",
    model: str = "",
    mock: bool = False,
    db_path: str = "",
    project_id: str = "",
    input_path: str = "",
    input_glob: str = "",
    max_chars_per_item: int = 8000,
) -> str:
    """Process a batch via Tier 2 local LLM with SQLite checkpointing and VRAM hygiene.

    Prefer `input_path` (directory / .jsonl / .json / .csv) or `input_glob` (e.g. `"docs/*.md"`)
    so Tier 2 reads files directly from disk with zero Cloud token transfer.
    Alternatively pass inline `items_json`: `[{"id": "item_1", "text": "..."}, ...]`.
    Pass `project_id` when running multiple workspaces concurrently so job_ids stay isolated.
    """
    input_source = "inline_json"
    total_raw_chars = 0
    if input_path or input_glob:
        try:
            raw_items, input_source, total_raw_chars = _load_disk_items(
                input_path=input_path,
                input_glob=input_glob,
                max_chars_per_item=max_chars_per_item,
            )
            if not raw_items:
                return compact_job_summary({"error": "No readable text items matched input_path/input_glob."})
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            return compact_job_summary({"error": f"Failed loading disk batch input: {exc}"})
    else:
        try:
            raw_items = json.loads(items_json)
            if not isinstance(raw_items, list):
                raise ValueError("items_json must be a JSON list.")
            total_raw_chars = sum(len(str(e.get("text", ""))) for e in raw_items if isinstance(e, dict))
        except (json.JSONDecodeError, ValueError) as exc:
            return compact_job_summary({"error": f"Invalid items_json: {exc}"})

    effective_job_id = scoped_job_id(project_id, job_id) if project_id else job_id
    req_keys = [k.strip() for k in required_keys_csv.split(",") if k.strip()]
    resolved_db = Path(db_path) if db_path else DEFAULT_DB
    router = LLMRouter(model=model or None, mock=mock)
    tracker = CostTracker(job_id=effective_job_id)

    item_map: dict[str, str] = {}
    reg_pairs: list[tuple[str, str]] = []
    for idx, entry in enumerate(raw_items):
        item_id = str(entry.get("id", f"item_{idx + 1}"))
        text = str(entry.get("text", ""))
        item_map[item_id] = text
        reg_pairs.append((item_id, compute_input_hash(text)))

    processed_now = 0
    with StateDB(resolved_db) as db:
        db.register_items(effective_job_id, reg_pairs)
        pending = db.get_pending_items(effective_job_id, max_retries=tracker.max_retry_per_item)

        if pending:
            with router.batch_session(keep_alive="2m", unload_on_exit=True):
                for rec in pending:
                    text = item_map.get(rec.item_id, "")
                    try:
                        resp = router.generate_json(
                            text,
                            system=system_prompt,
                            required_keys=req_keys or None,
                            max_retries=2,
                        )
                        db.mark_done(effective_job_id, rec.item_id, output=resp.parsed_json, cost_usd=0.0)
                        tracker.record("tier2_local", f"ollama/{router.model}", 0.0, item_id=rec.item_id)
                        processed_now += 1
                    except Exception as exc:
                        db.mark_failed(effective_job_id, rec.item_id, str(exc), cost_usd=0.0)

        summary = db.get_job_summary(effective_job_id)

    receipt = tracker.build_savings_receipt(
        items_processed=summary["done"],
        cloud_baseline_provider="external/text-frontier",
    )
    return compact_job_summary(
        {
            "input_source": input_source,
            "total_raw_chars_loaded": total_raw_chars,
            "summary": summary,
            "processed_this_run": processed_now,
            "skipped_from_checkpoint": len(raw_items) - len(pending),
            "savings_receipt": receipt.to_dict(),
        }
    )


def tool_get_job_summary(job_id: str, db_path: str = "", project_id: str = "") -> str:
    """Fetch a compact SQLite checkpoint summary for an existing job."""
    resolved_db = Path(db_path) if db_path else DEFAULT_DB
    effective_job_id = scoped_job_id(project_id, job_id) if project_id else job_id
    if not resolved_db.exists():
        return compact_job_summary({"job_id": effective_job_id, "error": "State DB not found."})
    with StateDB(resolved_db) as db:
        return compact_job_summary(db.get_job_summary(effective_job_id))


def tool_diagnose_and_locate(
    log_text: str,
    repo_root: str = "",
    max_symbols: int = 3,
) -> str:
    """Read-only: trim error log, query local ErrorMemory (<5ms), and AST-slice failing symbols."""
    root = Path(repo_root).expanduser().resolve() if repo_root else Path.cwd().resolve()
    trimmed = trim_output(log_text, max_lines=120, max_chars=12000)
    report = locate_fault(
        log_text,
        repo_root=root,
        include_git=True,
        include_callers=True,
        max_symbols=max(1, min(5, int(max_symbols))),
    )
    mem_db = root / ".vieforge" / "error_memory.db"
    known_fixes: list[dict[str, Any]] = []
    if mem_db.is_file():
        with ErrorMemory(mem_db) as mem:
            known_fixes = [
                m.to_dict()
                for m in mem.lookup(
                    fingerprint=report.fingerprint,
                    error_type=report.error_type,
                    query_text=report.error_message,
                    limit=3,
                )
            ]
    return compact_job_summary(
        {
            "fingerprint": report.fingerprint,
            "error_type": report.error_type,
            "error_message": report.error_message,
            "detected_log_mode": trimmed.detected_mode,
            "log_saved_pct": trimmed.saved_pct,
            "known_fixes": known_fixes,
            "located_symbols": [s.to_dict() for s in report.located_symbols],
            "estimated_tokens": report.estimated_tokens,
        }
    )


def tool_workspace_guard(
    action: str,
    repo_root: str = "",
    targets_json: str = "[]",
    token_budget: int = 1200,
    snapshot_id: str = "",
) -> str:
    """Read-only workspace intelligence: action='map' | 'impact' | 'snapshot_list' | 'snapshot_diff'."""
    root = Path(repo_root).expanduser().resolve() if repo_root else Path.cwd().resolve()
    act = (action or "").strip().lower()
    if act == "map":
        rep = build_repo_map(root, token_budget=max(200, int(token_budget)))
        return compact_job_summary(
            {
                "action": "map",
                "total_files": rep.total_files,
                "included_files": rep.included_files,
                "estimated_tokens": rep.estimated_tokens,
                "markdown": rep.markdown,
            }
        )
    if act == "impact":
        targets = json.loads(targets_json) if targets_json else []
        if not isinstance(targets, list):
            return compact_job_summary({"error": "targets_json must be a JSON list of file paths."})
        imp = assess_impact(root, [str(t) for t in targets])
        return compact_job_summary({"action": "impact", **imp.to_dict()})
    if act == "snapshot_list":
        mgr = WorkspaceSnapshotManager(root)
        return compact_job_summary(
            {"action": "snapshot_list", "snapshots": [s.to_dict() for s in mgr.list_snapshots(limit=10)]}
        )
    if act == "snapshot_diff":
        mgr = WorkspaceSnapshotManager(root)
        try:
            diff = mgr.diff_snapshot(snapshot_id or None)
            return compact_job_summary({"action": "snapshot_diff", **diff})
        except FileNotFoundError as exc:
            return compact_job_summary({"action": "snapshot_diff", "error": str(exc)})
    return compact_job_summary(
        {"error": f"Unknown workspace_guard action '{action}'. Use map, impact, snapshot_list, or snapshot_diff."}
    )


def _emit_mcp_span_safe(
    tool_name: str,
    status: str,
    started_at: float,
    tool_call_id: str = "",
) -> None:
    """Emit an OTel GenAI `execute_tool` span without logging prompts or source code."""
    if os.getenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", "").strip() == "1":
        return
    duration_ms = max(0.0, (time.perf_counter() - started_at) * 1000.0)
    with contextlib.suppress(OSError):
        emit_mcp_tool_span(
            tool_name=tool_name,
            tool_call_id=tool_call_id,
            status=status,
            duration_ms=duration_ms,
        )


def tool_ask_web_ai(
    prompt: str,
    service: str = "gemini",
    mode: str = "auto",
    timeout_sec: float = 120.0,
    role: str = "",
) -> str:
    """Send a redacted prompt to a local Web AI tab via Extension Bridge or Direct CDP (127.0.0.1 only)."""
    t0 = time.perf_counter()

    def _finish(payload: dict[str, Any], status: str) -> str:
        _emit_mcp_span_safe("ask_web_ai", status, t0)
        return compact_job_summary(payload)

    selected_mode = (mode or "auto").strip().lower()
    svc = (service or "gemini").strip().lower()
    effective_role = _resolve_effective_mcp_role(role, "developer")
    decision = PolicyGuard().authorize(
        role=effective_role,
        action="ask_web_ai",
        actor="mcp-worker",
        metadata={"service": svc, "mode": selected_mode},
    )
    if not decision.allowed:
        return _finish(
            {
                "ok": False,
                "error": "policy_denied",
                "reason": decision.reason,
                "role": decision.role,
                "returncode": 126,
            },
            "policy_denied",
        )

    raw_prompt = (prompt or "").strip()
    if not raw_prompt:
        return _finish({"ok": False, "error": "empty_prompt"}, "error")

    clean_prompt, redacted_count = redact_secrets_text(raw_prompt)
    timeout = max(5.0, float(timeout_sec))

    if selected_mode not in ("auto", "extension", "cdp"):
        return _finish(
            {"ok": False, "error": f"invalid_mode: {mode!r}. Use 'auto', 'extension', or 'cdp'."},
            "error",
        )

    if selected_mode in ("auto", "extension"):
        client = ExtensionBridgeClient()
        ext_ready = selected_mode == "extension" or client.is_ready(timeout=0.8)
        if ext_ready:
            try:
                text = client.dispatch_prompt(
                    clean_prompt,
                    service=svc,
                    timeout_sec=timeout,
                    redact_secrets=False,
                )
                return _finish(
                    {
                        "ok": True,
                        "transport": "extension_bridge",
                        "service": svc,
                        "secrets_redacted": redacted_count,
                        "response_text": text,
                    },
                    "ok",
                )
            except Exception as exc:
                if selected_mode == "extension":
                    return _finish(
                        {
                            "ok": False,
                            "transport": "extension_bridge",
                            "service": svc,
                            "secrets_redacted": redacted_count,
                            "error": str(exc),
                        },
                        "error",
                    )

    if selected_mode in ("auto", "cdp"):
        live_eps = discover_cdp_endpoints(timeout=0.8) if selected_mode == "auto" else []
        if selected_mode == "cdp" or live_eps:
            try:
                text = run_tier1_cdp(
                    clean_prompt,
                    service=svc,
                    timeout_sec=timeout,
                    redact_secrets=False,
                )
                return _finish(
                    {
                        "ok": True,
                        "transport": "direct_cdp",
                        "service": svc,
                        "secrets_redacted": redacted_count,
                        "response_text": text,
                    },
                    "ok",
                )
            except Exception as exc:
                return _finish(
                    {
                        "ok": False,
                        "transport": "direct_cdp",
                        "service": svc,
                        "secrets_redacted": redacted_count,
                        "error": str(exc),
                    },
                    "error",
                )

    return _finish(
        {
            "ok": False,
            "error": "no_browser_bridge_connected",
            "service": svc,
            "secrets_redacted": redacted_count,
            "hint": (
                "Start the Extension Bridge (`vieforge bridge serve`) or launch an isolated CDP browser "
                "(`python scripts/browser_bridge.py login --service gemini`)."
            ),
        },
        "error",
    )


def _load_panel_html() -> str:
    for candidate in (PANEL_HTML_PATH, PANEL_BUNDLED_HTML_PATH):
        if candidate.is_file():
            return candidate.read_text(encoding="utf-8")
    return "<!doctype html><html><body><h3>VieForge Lens UI asset not found.</h3></body></html>"


USER_PLAN_PATH = Path.home() / ".tierforge" / "user_plan.json"

DEFAULT_USER_PLANS: dict[str, dict[str, Any]] = {
    "ag_claude_5h": {"plan_id": "ag_claude_5h", "plan_label": "Antigravity / Claude / Codex (5h)", "quota_tokens": 500_000, "window": "5h"},
    "ag_claude_7d": {"plan_id": "ag_claude_7d", "plan_label": "Antigravity / Claude / Codex (7d)", "quota_tokens": 2_000_000, "window": "7d"},
    "cursor_windsurf_7d": {"plan_id": "cursor_windsurf_7d", "plan_label": "Cursor / Windsurf (7d)", "quota_tokens": 1_500_000, "window": "7d"},
    "copilot_api_30d": {"plan_id": "copilot_api_30d", "plan_label": "Copilot / API (30d)", "quota_tokens": 5_000_000, "window": "30d"},
    "pro_20": {"plan_id": "ag_claude_7d", "plan_label": "Antigravity / Claude / Codex (7d)", "quota_tokens": 2_000_000, "window": "7d"},
}

WINDOW_SECONDS: dict[str, int] = {
    "5h": 5 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}


def _compact_window_balance(totals: dict[str, Any]) -> dict[str, Any]:
    spent = int(totals.get("vieforge_tokens", 0) or 0)
    saved = int(totals.get("saved_tokens", 0) or 0)
    baseline = int(totals.get("cloud_only_tokens", 0) or 0)
    spent_usd = float(totals.get("vieforge_usd", 0.0) or 0.0)
    saved_usd = float(totals.get("saved_usd", 0.0) or 0.0)
    return {
        "spent_tokens": spent,
        "saved_tokens": saved,
        "net_tokens": saved - spent,
        "cloud_baseline_tokens": baseline,
        "spent_usd": spent_usd,
        "saved_usd": saved_usd,
        "net_usd": round(saved_usd - spent_usd, 4),
        "burn_pct": round((spent / baseline) * 100.0, 2) if baseline > 0 else 0.0,
        "shield_pct": round((saved / baseline) * 100.0, 2) if baseline > 0 else 0.0,
        "shield_ratio": round(saved / max(1, spent), 1) if saved > 0 else 0.0,
        "reduction_pct": float(totals.get("reduction_pct", 0.0) or 0.0),
        "multiplier": float(totals.get("multiplier", 1.0) or 1.0),
        "local_saved_tokens": int(totals.get("local_saved_tokens", 0) or 0),
        "bridge_saved_tokens": int(totals.get("bridge_saved_tokens", 0) or 0),
        "checkpoint_done_items": int(totals.get("checkpoint_done_items", 0) or 0),
        "tier0_qa_runs": int(totals.get("tier0_qa_runs", 0) or 0),
        "cli_wrap_runs": int(totals.get("cli_wrap_runs", 0) or 0),
        "cli_wrap_saved_tokens": int(totals.get("cli_wrap_saved_tokens", 0) or 0),
        "bridge_offload_jobs": int(totals.get("bridge_offload_jobs", 0) or 0),
        "llm_cache_hits": int(totals.get("llm_cache_hits", 0) or 0),
    }


VALID_WINDOWS = ("5h", "7d", "30d", "all")
VALID_LANGS = ("en", "vi", "ja", "de", "ko")


def _normalize_lang(lang: str) -> str:
    clean = (lang or "").strip().lower()
    return clean if clean in VALID_LANGS else ""


def _resolve_panel_target(project_dir: str = "") -> Path:
    """Resolve the active project root (avoiding falling into a bare `data/` subdir)."""
    if project_dir:
        return Path(project_dir).expanduser().resolve()
    cwd = Path.cwd().resolve()
    if (cwd / "data").is_dir():
        return cwd
    data_dir = default_data_dir().resolve()
    parent = data_dir.parent
    if data_dir.name == "data" and (
        (parent / ".vieforge").is_dir()
        or (parent / "pyproject.toml").is_file()
        or (parent / "core").is_dir()
    ):
        return parent
    return data_dir


def _normalize_window(win: str, plan_id: str = "") -> str:
    clean = (win or "").strip().lower()
    if clean in VALID_WINDOWS:
        return clean
    preset = DEFAULT_USER_PLANS.get(plan_id)
    if preset and preset.get("window") in VALID_WINDOWS:
        return str(preset["window"])
    return "7d"


def load_user_plan(plan_path: Path | None = None) -> dict[str, Any]:
    """Load the user's configured subscription/API token quota, window & UI language."""
    env_q = os.getenv("TIERFORGE_USER_QUOTA_TOKENS", "").strip()
    if env_q.isdigit() and int(env_q) >= 10_000:
        plan_id = os.getenv("TIERFORGE_USER_PLAN_ID", "custom").strip() or "custom"
        return {
            "plan_id": plan_id,
            "plan_label": os.getenv("TIERFORGE_USER_PLAN_LABEL", "Custom Plan").strip() or "Custom Plan",
            "quota_tokens": int(env_q),
            "window": _normalize_window(os.getenv("TIERFORGE_USER_PLAN_WINDOW", ""), plan_id),
            "lang": _normalize_lang(os.getenv("TIERFORGE_LENS_LANG", "")),
            "source": "env",
        }
    p = plan_path or USER_PLAN_PATH
    if p.is_file():
        try:
            raw = json.loads(p.read_text(encoding="utf-8"))
            q = int(raw.get("quota_tokens", 0) or 0)
            if q >= 10_000:
                pid = str(raw.get("plan_id") or "custom")
                return {
                    "plan_id": pid,
                    "plan_label": str(raw.get("plan_label") or "Custom Plan"),
                    "quota_tokens": q,
                    "window": _normalize_window(str(raw.get("window") or ""), pid),
                    "lang": _normalize_lang(str(raw.get("lang") or "")),
                    "source": "saved",
                }
        except (OSError, ValueError, TypeError, json.JSONDecodeError):
            pass
    default_plan = dict(DEFAULT_USER_PLANS["pro_20"])
    default_plan["lang"] = ""
    default_plan["source"] = "default"
    return default_plan


def tool_app_set_user_plan(
    plan_id: str = "ag_claude_7d",
    quota_tokens: int = 2_000_000,
    plan_label: str = "",
    window: str = "",
    lang: str = "",
    project_dir: str = "",
    plan_path: Path | None = None,
) -> dict[str, Any]:
    """App-only helper: persist the user's actual plan/token quota, window & language locally."""
    clean_id = (plan_id or "custom").strip()[:40]
    preset = DEFAULT_USER_PLANS.get(clean_id)
    try:
        parsed_q = int(quota_tokens)
    except (TypeError, ValueError):
        parsed_q = 0
    final_quota = parsed_q if parsed_q >= 10_000 else int(preset["quota_tokens"] if preset else 2_000_000)
    final_label = (plan_label or (preset["plan_label"] if preset else "Custom")).strip()[:40]
    final_window = _normalize_window(window, clean_id)
    target_path = plan_path or USER_PLAN_PATH
    existing_lang = load_user_plan(plan_path=target_path).get("lang", "")
    final_lang = _normalize_lang(lang) or existing_lang
    target_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target_path.with_suffix(".tmp")
    payload_obj: dict[str, Any] = {
        "plan_id": clean_id,
        "plan_label": final_label,
        "quota_tokens": final_quota,
        "window": final_window,
    }
    if final_lang:
        payload_obj["lang"] = final_lang
    tmp_path.write_text(
        json.dumps(payload_obj, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    tmp_path.replace(target_path)
    return tool_open_vieforge_panel(project_dir=project_dir)


def tool_open_vieforge_panel(project_dir: str = "", role: str = "") -> dict[str, Any]:
    """Return structured live savings, repair health + 3-tier health payload for the VieForge Lens Side Pane."""
    t0 = time.perf_counter()
    effective_role = _resolve_effective_mcp_role(role, "viewer")
    decision = PolicyGuard().authorize(
        role=effective_role,
        action="open_vieforge_panel",
        actor="mcp-worker",
        metadata={"has_project_dir": bool(project_dir)},
    )
    if not decision.allowed:
        _emit_mcp_span_safe("open_vieforge_panel", "policy_denied", t0)
        return {
            "ok": False,
            "error": "policy_denied",
            "reason": decision.reason,
            "role": decision.role,
            "returncode": 126,
        }

    try:
        target = _resolve_panel_target(project_dir)
        url = os.getenv("TIERFORGE_LLM_BASE_URL", "http://127.0.0.1:11434")
        preflight = run_preflight(url)
        preflight["recommended_local_model"] = recommend_local_model()
        savings = collect_project_savings([target])

        mem_incidents = 0
        mem_hits = 0
        mem_db = target / ".vieforge" / "error_memory.db"
        if mem_db.is_file():
            with ErrorMemory(mem_db) as mem:
                st = mem.stats()
                mem_incidents = int(st.get("total_incidents", 0))
                mem_hits = int(st.get("total_hits", 0))

        snapshots_count = len(WorkspaceSnapshotManager(target).list_snapshots(limit=50))
        sessions = RepairLoopManager(target).list_sessions(limit=50)
        pending_approvals = sum(1 for s in sessions if s.get("last_status") == "AWAITING_APPROVAL")

        totals = savings.get("totals") or {}
        account_balance = _compact_window_balance(totals)
        now_ts = time.time()
        window_summaries: dict[str, Any] = {"all": account_balance}
        for win_key, sec in WINDOW_SECONDS.items():
            win_sav = collect_project_savings([target], since_ts=now_ts - sec)
            window_summaries[win_key] = _compact_window_balance(win_sav.get("totals") or {})
        user_plan = load_user_plan()
        machine_usage = scan_local_agent_usage(project_dir=target, now_ts=now_ts)

        _emit_mcp_span_safe("open_vieforge_panel", "ok", t0)
        return {
            "panel": "vieforge-lens",
            "refreshed_at": datetime.now(timezone.utc).isoformat(),
            "project_root": str(target),
            "savings": savings,
            "integrity_audit": savings.get("integrity_audit"),
            "user_plan": user_plan,
            "account_balance": account_balance,
            "window_summaries": window_summaries,
            "machine_usage": machine_usage,
            "preflight": preflight,
            "repair_health": {
                "memory_incidents": mem_incidents,
                "memory_hits": mem_hits,
                "snapshots_count": snapshots_count,
                "pending_approvals": pending_approvals,
            },
        }
    except Exception:
        _emit_mcp_span_safe("open_vieforge_panel", "error", t0)
        raise


def tool_app_run_benchmark() -> dict[str, Any]:
    """App-only helper: run reproducible 0.3s benchmark and return updated panel telemetry."""
    t0 = time.perf_counter()
    bm = run_all_benchmarks()
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 1)
    bm["elapsed_ms"] = elapsed_ms
    payload = tool_open_vieforge_panel()
    payload["benchmark"] = bm
    return payload


def build_mcp_server() -> Any:
    """Create and configure the MCP server (supports both mcp 2.x MCPServer and 1.x FastMCP)."""
    server_cls: Any = None
    is_v2 = False
    try:
        from mcp.server.mcpserver import MCPServer

        server_cls = MCPServer
        is_v2 = True
    except ImportError:
        try:
            import mcp.server.fastmcp as _fastmcp_mod

            server_cls = getattr(_fastmcp_mod, "FastMCP", None)
            if server_cls is None:
                raise ImportError("FastMCP not available")
        except ImportError as exc:
            raise RuntimeError(
                "The optional 'mcp' package is not installed in this Python environment. "
                'Install it matching your setup: uv tool install --force "vieforge[mcp]", '
                'pipx inject vieforge mcp, or pip install -U "vieforge[mcp]" (virtualenv).'
            ) from exc

    mcp = server_cls("tierforge-worker")
    mcp.tool(name="preflight_env")(tool_preflight_env)
    mcp.tool(name="run_trimmed_command")(tool_run_trimmed_command)
    mcp.tool(name="estimate_batch_dry_run")(tool_estimate_batch_dry_run)
    mcp.tool(name="run_local_batch")(tool_run_local_batch)
    mcp.tool(name="get_job_summary")(tool_get_job_summary)
    mcp.tool(name="diagnose_and_locate")(tool_diagnose_and_locate)
    mcp.tool(name="workspace_guard")(tool_workspace_guard)
    mcp.tool(name="ask_web_ai")(tool_ask_web_ai)

    pane_meta = {
        "ui": {"resourceUri": PANEL_APP_URI},
        "com.google.antigravity/ui": {
            "entrypoints": [
                {"type": "aux_pane", "title": "VieForge Lens"},
                {"type": "global", "title": "VieForge Lens"},
            ]
        },
    }
    app_only_meta = {"ui": {"visibility": ["app"]}}

    if is_v2:
        mcp.tool(name="open_vieforge_panel", title="VieForge Lens", meta=pane_meta, structured_output=True)(
            tool_open_vieforge_panel
        )
        mcp.tool(name="app_refresh_panel", meta=app_only_meta, structured_output=True)(tool_open_vieforge_panel)
        mcp.tool(name="app_run_benchmark", meta=app_only_meta, structured_output=True)(tool_app_run_benchmark)
        mcp.tool(name="app_set_user_plan", meta=app_only_meta, structured_output=True)(tool_app_set_user_plan)
        mcp.resource(
            PANEL_APP_URI,
            name="VieForge Lens UI",
            mime_type="text/html;profile=mcp-app",
            meta={"ui": {"prefersBorder": False}},
        )(_load_panel_html)
    else:
        mcp.tool(name="open_vieforge_panel")(tool_open_vieforge_panel)
        mcp.resource(PANEL_APP_URI, mime_type="text/html;profile=mcp-app")(_load_panel_html)

    return mcp


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(description="VieForge lightweight MCP Worker Server.")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Run a local self-check of tool functions and exit without starting stdio MCP.",
    )
    args = parser.parse_args()

    if args.check:
        out = json.loads(tool_preflight_env())
        print(json.dumps({"mcp_worker_self_check": "OK", "preflight": out["overall"]}, indent=2))
        return 0

    try:
        server = build_mcp_server()
    except RuntimeError as exc:
        print(f"[VieForge MCP] {exc}", file=sys.stderr)
        print(
            '[VieForge MCP] Quick fix: uv tool install --force "vieforge[mcp]" '
            '| pipx inject vieforge mcp | pip install -U "vieforge[mcp]"',
            file=sys.stderr,
        )
        return 1
    server.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
