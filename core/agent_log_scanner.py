"""Read-Only Local Multi-Agent Usage & Prompt Cache Scanner (MIT, 100% Python stdlib).

Thin public Facade delegating data models (`core._scanners.models`) and per-agent
log readers (`core._scanners.providers`) while preserving 100% backward compatibility.
"""

from __future__ import annotations

import os
import time
from pathlib import Path
from typing import Any

from core._scanners.models import (
    MAX_FILES_PER_SOURCE,
    MAX_SCAN_FILE_BYTES,
    WINDOW_SECONDS,
    UsageEvent,
    _as_dict,
    _estimate_event_usd,
    _iter_recent_files,
    _parse_timestamp,
    _rate_for_model,
    _safe_int,
)
from core._scanners.providers import (
    _scan_claude_code_dir,
    _scan_cline_dir,
    _scan_codex_dir,
    _scan_copilot_cli_dir,
    _scan_gemini_cli_dir,
    _scan_opencode_dir,
    _scan_vieforge_traces,
)

__all__ = [
    "MAX_FILES_PER_SOURCE",
    "MAX_SCAN_FILE_BYTES",
    "WINDOW_SECONDS",
    "UsageEvent",
    "_as_dict",
    "_estimate_event_usd",
    "_iter_recent_files",
    "_parse_timestamp",
    "_rate_for_model",
    "_safe_int",
    "_scan_claude_code_dir",
    "_scan_cline_dir",
    "_scan_codex_dir",
    "_scan_copilot_cli_dir",
    "_scan_gemini_cli_dir",
    "_scan_opencode_dir",
    "_scan_vieforge_traces",
    "_summarize_events",
    "scan_local_agent_usage",
]


def _summarize_events(events: list[UsageEvent]) -> dict[str, Any]:
    in_tok = 0
    out_tok = 0
    c_read = 0
    c_write = 0
    total_usd = 0.0
    cache_saved_usd = 0.0
    per_agent: dict[str, dict[str, Any]] = {}

    for ev in events:
        ev_usd, ev_saved = _estimate_event_usd(ev)
        in_tok += ev.input_tokens
        out_tok += ev.output_tokens
        c_read += ev.cache_read_tokens
        c_write += ev.cache_write_tokens
        total_usd += ev_usd
        cache_saved_usd += ev_saved

        bucket = per_agent.setdefault(
            ev.agent,
            {
                "agent": ev.agent,
                "events": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "cache_read_tokens": 0,
                "cache_write_tokens": 0,
                "total_tokens": 0,
                "estimated_usd": 0.0,
            },
        )
        bucket["events"] += 1
        bucket["input_tokens"] += ev.input_tokens
        bucket["output_tokens"] += ev.output_tokens
        bucket["cache_read_tokens"] += ev.cache_read_tokens
        bucket["cache_write_tokens"] += ev.cache_write_tokens
        bucket["total_tokens"] += ev.input_tokens + ev.output_tokens + ev.cache_read_tokens + ev.cache_write_tokens
        bucket["estimated_usd"] = round(bucket["estimated_usd"] + ev_usd, 4)

    cache_denom = in_tok + c_read + c_write
    cache_hit_pct = round((c_read / cache_denom) * 100.0, 1) if cache_denom > 0 else 0.0
    if c_read + c_write == 0:
        cache_health = "NO_DATA"
    elif c_write >= 2000 and c_write > int(c_read * 1.2):
        cache_health = "THRASHING"
    elif cache_hit_pct >= 50.0:
        cache_health = "WARM"
    else:
        cache_health = "LOW"

    return {
        "events_count": len(events),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "cache_read_tokens": c_read,
        "cache_write_tokens": c_write,
        "total_tokens": in_tok + out_tok + c_read + c_write,
        "estimated_usd": round(total_usd, 4),
        "cache_hit_ratio_pct": cache_hit_pct,
        "cache_saved_usd": round(cache_saved_usd, 4),
        "cache_health": cache_health,
        "per_agent": sorted(per_agent.values(), key=lambda x: x["total_tokens"], reverse=True),
    }


def scan_local_agent_usage(
    *,
    project_dir: Path | None = None,
    home_dir: Path | None = None,
    now_ts: float | None = None,
) -> dict[str, Any]:
    """Scan local machine coding-agent logs read-only and summarize across 5h/7d/30d/all windows."""
    home = (home_dir or Path.home()).expanduser().resolve()
    now = float(now_ts if now_ts is not None else time.time())

    events: list[UsageEvent] = []
    events.extend(_scan_claude_code_dir(home / ".claude" / "projects"))
    events.extend(_scan_codex_dir(home / ".codex" / "sessions"))
    events.extend(_scan_opencode_dir(home / ".local" / "share" / "opencode" / "storage"))
    local_app = os.getenv("LOCALAPPDATA", "").strip()
    if home_dir is None and local_app:
        win_oc = Path(local_app) / "opencode" / "storage"
        if win_oc.is_dir():
            events.extend(_scan_opencode_dir(win_oc))

    cline_candidates = [
        home / ".cline" / "data" / "sessions",
        home / ".config" / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks",
        home / "Library" / "Application Support" / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks",
    ]
    appdata = os.getenv("APPDATA", "").strip()
    if home_dir is None and appdata:
        cline_candidates.append(
            Path(appdata) / "Code" / "User" / "globalStorage" / "saoudrizwan.claude-dev" / "tasks"
        )
    for c_dir in cline_candidates:
        if c_dir.is_dir():
            events.extend(_scan_cline_dir(c_dir))

    events.extend(_scan_gemini_cli_dir(home / ".gemini" / "tmp"))
    copilot_home = os.getenv("COPILOT_HOME", "").strip()
    copilot_root = (
        Path(copilot_home) / "session-state"
        if home_dir is None and copilot_home
        else home / ".copilot" / "session-state"
    )
    events.extend(_scan_copilot_cli_dir(copilot_root))

    if project_dir is not None:
        events.extend(_scan_vieforge_traces(project_dir / "data" / "genai_traces.jsonl"))

    windows: dict[str, dict[str, Any]] = {}
    for key, secs in WINDOW_SECONDS.items():
        cutoff = now - secs
        windows[key] = _summarize_events([e for e in events if e.timestamp >= cutoff])
    windows["all"] = _summarize_events(events)

    external_agents = sorted({e.agent for e in events if e.agent != "vieforge_local"})
    all_agents = sorted({e.agent for e in events})
    return {
        "privacy_mode": "local_readonly_counts_only",
        "detected_agents": all_agents,
        "external_agents_detected": external_agents,
        "scope_mode": "MULTI_AGENT_LOCAL" if external_agents else "VIEFORGE_ONLY",
        "windows": windows,
    }
