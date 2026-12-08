"""Read-Only Local Multi-Agent Usage & Prompt Cache Scanner (MIT, 100% Python stdlib).

Scans local machine usage logs produced by popular coding agents (Claude Code, Codex CLI,
OpenCode, and VieForge GenAI traces) strictly read-only on localhost:
  - NEVER reads, stores, or transmits raw prompts, messages, or source code.
  - Extracts ONLY numeric token counts, model names, timestamps, and Prompt Cache metrics
    (`cache_read_tokens`, `cache_write_tokens`).
  - Computes per-window (`5h`, `7d`, `30d`, `all`) machine-wide totals and Prompt Cache
    health (`WARM`, `LOW`, `THRASHING`, `NO_DATA`) to detect costly prefix invalidations.
"""

from __future__ import annotations

import json
import os
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MAX_SCAN_FILE_BYTES = 32 * 1024 * 1024
MAX_FILES_PER_SOURCE = 250

WINDOW_SECONDS: dict[str, int] = {
    "5h": 5 * 3600,
    "7d": 7 * 86400,
    "30d": 30 * 86400,
}

# Approximate per-1M-token base USD rates (input, output). Cache read ~0.1x input, write ~1.25x input.
_MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("opus", (15.0, 75.0)),
    ("sonnet", (3.0, 15.0)),
    ("haiku", (0.8, 4.0)),
    ("o3", (2.0, 8.0)),
    ("o1", (15.0, 60.0)),
    ("gpt-5", (2.5, 10.0)),
    ("gpt-4.1", (2.0, 8.0)),
    ("gpt-4o-mini", (0.15, 0.6)),
    ("gpt-4o", (2.5, 10.0)),
    ("codex", (1.5, 6.0)),
    ("gemini-2.5-pro", (1.25, 10.0)),
    ("gemini-2.5-flash", (0.15, 0.6)),
    ("gemini", (1.25, 5.0)),
    ("deepseek", (0.27, 1.1)),
)
_DEFAULT_RATE: tuple[float, float] = (3.0, 15.0)


@dataclass
class UsageEvent:
    agent: str
    timestamp: float
    model: str
    input_tokens: int
    output_tokens: int
    cache_read_tokens: int = 0
    cache_write_tokens: int = 0
    event_id: str = ""
    cost_usd_override: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _parse_timestamp(raw: Any, fallback_mtime: float) -> float:
    if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
        val = float(raw)
        return val / 1000.0 if val > 10_000_000_000 else val
    if isinstance(raw, str) and raw.strip():
        text = raw.strip()
        try:
            dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.timestamp()
        except ValueError:
            pass
    return fallback_mtime


def _rate_for_model(model: str) -> tuple[float, float]:
    low = (model or "").strip().lower()
    if not low or any(tag in low for tag in ("ollama", "qwen", "llama", "mistral", "local")):
        return (0.0, 0.0)
    for key, rate in _MODEL_PRICING_PER_1M:
        if key in low:
            return rate
    return _DEFAULT_RATE


def _estimate_event_usd(ev: UsageEvent) -> tuple[float, float]:
    """Return `(actual_usd, cache_saved_usd)` for a single usage event."""
    if ev.cost_usd_override is not None and ev.cost_usd_override >= 0.0:
        return ev.cost_usd_override, 0.0
    in_rate, out_rate = _rate_for_model(ev.model)
    if in_rate <= 0.0 and out_rate <= 0.0:
        return 0.0, 0.0
    in_usd = (ev.input_tokens / 1_000_000.0) * in_rate
    out_usd = (ev.output_tokens / 1_000_000.0) * out_rate
    cache_read_usd = (ev.cache_read_tokens / 1_000_000.0) * (in_rate * 0.1)
    cache_write_usd = (ev.cache_write_tokens / 1_000_000.0) * (in_rate * 1.25)
    actual = in_usd + out_usd + cache_read_usd + cache_write_usd
    # Net savings from cache = 0.9x saved on cache reads minus 0.25x surcharge on cache writes
    saved = ((ev.cache_read_tokens * 0.9) - (ev.cache_write_tokens * 0.25)) / 1_000_000.0 * in_rate
    return actual, saved


def _as_dict(val: Any) -> dict[str, Any]:
    return val if isinstance(val, dict) else {}


def _safe_int(val: Any) -> int:
    if isinstance(val, bool):
        return 0
    try:
        n = int(val or 0)
        return n if n > 0 else 0
    except (TypeError, ValueError):
        return 0


def _iter_recent_files(root: Path, pattern: str, max_files: int = MAX_FILES_PER_SOURCE) -> list[Path]:
    if not root.is_dir():
        return []
    candidates: list[tuple[float, Path]] = []
    try:
        for p in root.rglob(pattern):
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file() or st.st_size <= 0 or st.st_size > MAX_SCAN_FILE_BYTES:
                continue
            candidates.append((st.st_mtime, p))
    except OSError:
        return []
    candidates.sort(key=lambda pair: pair[0], reverse=True)
    return [p for _, p in candidates[:max_files]]


def _scan_claude_code_dir(root: Path) -> list[UsageEvent]:
    events_by_id: dict[str, UsageEvent] = {}
    anonymous: list[UsageEvent] = []
    for fpath in _iter_recent_files(root, "*.jsonl"):
        try:
            mtime = fpath.stat().st_mtime
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for ln in lines:
            if "usage" not in ln:
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            msg = _as_dict(rec.get("message"))
            raw_usage = msg.get("usage") if "usage" in msg else rec.get("usage")
            usage = _as_dict(raw_usage)
            if not usage:
                continue
            in_tok = _safe_int(usage.get("input_tokens"))
            out_tok = _safe_int(usage.get("output_tokens"))
            c_read = _safe_int(usage.get("cache_read_input_tokens"))
            c_write = _safe_int(usage.get("cache_creation_input_tokens"))
            if in_tok + out_tok + c_read + c_write == 0:
                continue
            model = str(msg.get("model") or rec.get("model") or "claude-sonnet")
            ts = _parse_timestamp(rec.get("timestamp"), mtime)
            eid = str(rec.get("requestId") or msg.get("id") or "")
            ev = UsageEvent(
                agent="claude_code",
                timestamp=ts,
                model=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
                event_id=eid,
            )
            if eid:
                prev = events_by_id.get(eid)
                if prev is None or (ev.output_tokens + ev.input_tokens) >= (prev.output_tokens + prev.input_tokens):
                    events_by_id[eid] = ev
            else:
                anonymous.append(ev)
    return [*events_by_id.values(), *anonymous]


def _scan_codex_dir(root: Path) -> list[UsageEvent]:
    events: list[UsageEvent] = []
    for fpath in _iter_recent_files(root, "*.jsonl"):
        try:
            mtime = fpath.stat().st_mtime
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for ln in lines:
            if "token" not in ln and "usage" not in ln:
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            payload = _as_dict(rec.get("payload")) or rec
            info = _as_dict(payload.get("info"))
            usage = _as_dict(info.get("last_token_usage")) or _as_dict(payload.get("usage"))
            if not usage:
                continue
            in_tok = _safe_int(usage.get("input_tokens"))
            c_read = _safe_int(usage.get("cached_input_tokens") or usage.get("cache_read_input_tokens"))
            c_write = _safe_int(usage.get("cache_creation_input_tokens"))
            out_tok = _safe_int(usage.get("output_tokens")) + _safe_int(usage.get("reasoning_output_tokens"))
            # OpenAI/Codex reports `cached_input_tokens` as a subset of `input_tokens`
            non_cached_in = max(0, in_tok - c_read) if c_read > 0 and in_tok >= c_read else in_tok
            if non_cached_in + out_tok + c_read + c_write == 0:
                continue
            model = str(payload.get("model") or rec.get("model") or "codex")
            ts = _parse_timestamp(rec.get("timestamp") or payload.get("timestamp"), mtime)
            events.append(
                UsageEvent(
                    agent="codex",
                    timestamp=ts,
                    model=model,
                    input_tokens=non_cached_in,
                    output_tokens=out_tok,
                    cache_read_tokens=c_read,
                    cache_write_tokens=c_write,
                )
            )
    return events


def _scan_opencode_dir(root: Path) -> list[UsageEvent]:
    events: list[UsageEvent] = []
    for fpath in _iter_recent_files(root, "*.json"):
        try:
            mtime = fpath.stat().st_mtime
            rec = json.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(rec, dict):
            continue
        tokens = _as_dict(rec.get("tokens"))
        if not tokens:
            continue
        cache = _as_dict(tokens.get("cache"))
        in_tok = _safe_int(tokens.get("input"))
        out_tok = _safe_int(tokens.get("output")) + _safe_int(tokens.get("reasoning"))
        c_read = _safe_int(cache.get("read"))
        c_write = _safe_int(cache.get("write"))
        if in_tok + out_tok + c_read + c_write == 0:
            continue
        time_obj = _as_dict(rec.get("time"))
        ts = _parse_timestamp(time_obj.get("created") or rec.get("timestamp"), mtime)
        model = str(rec.get("modelID") or rec.get("model") or "opencode")
        events.append(
            UsageEvent(
                agent="opencode",
                timestamp=ts,
                model=model,
                input_tokens=in_tok,
                output_tokens=out_tok,
                cache_read_tokens=c_read,
                cache_write_tokens=c_write,
            )
        )
    return events


def _scan_cline_dir(root: Path) -> list[UsageEvent]:
    """Read-only scan of Cline VS Code / CLI `ui_messages.json` numeric token counters."""
    events: list[UsageEvent] = []
    for fpath in _iter_recent_files(root, "ui_messages.json"):
        try:
            mtime = fpath.stat().st_mtime
            raw = json.loads(fpath.read_text(encoding="utf-8", errors="ignore"))
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, list):
            continue
        for item in raw:
            if not isinstance(item, dict) or item.get("say") != "api_req_started":
                continue
            payload = item.get("text")
            if isinstance(payload, str):
                try:
                    payload = json.loads(payload)
                except json.JSONDecodeError:
                    continue
            info = _as_dict(payload)
            if not info:
                continue
            in_tok = _safe_int(info.get("tokensIn"))
            out_tok = _safe_int(info.get("tokensOut"))
            c_read = _safe_int(info.get("cacheReads"))
            c_write = _safe_int(info.get("cacheWrites"))
            if in_tok + out_tok + c_read + c_write == 0:
                continue
            ts = _parse_timestamp(item.get("ts") or item.get("timestamp"), mtime)
            cost_val = info.get("cost")
            cost_override = (
                float(cost_val)
                if isinstance(cost_val, (int, float)) and not isinstance(cost_val, bool) and cost_val >= 0
                else None
            )
            events.append(
                UsageEvent(
                    agent="cline",
                    timestamp=ts,
                    model=str(info.get("apiModelId") or info.get("model") or "cline"),
                    input_tokens=in_tok,
                    output_tokens=out_tok,
                    cache_read_tokens=c_read,
                    cache_write_tokens=c_write,
                    cost_usd_override=cost_override,
                )
            )
    return events


def _scan_gemini_cli_dir(root: Path) -> list[UsageEvent]:
    """Read-only scan of Gemini CLI `~/.gemini/tmp/*/chats/*.json*` numeric usage records."""
    events: list[UsageEvent] = []
    files = _iter_recent_files(root, "*.json", max_files=120) + _iter_recent_files(root, "*.jsonl", max_files=120)
    for fpath in files:
        if "chats" not in fpath.parts:
            continue
        try:
            mtime = fpath.stat().st_mtime
            text = fpath.read_text(encoding="utf-8", errors="ignore")
        except OSError:
            continue
        records: list[dict[str, Any]] = []
        if fpath.suffix == ".jsonl":
            for ln in text.splitlines():
                if not ln.strip():
                    continue
                try:
                    obj = json.loads(ln)
                    if isinstance(obj, dict):
                        records.append(obj)
                except json.JSONDecodeError:
                    continue
        else:
            try:
                parsed = json.loads(text)
            except json.JSONDecodeError:
                continue
            if isinstance(parsed, dict) and isinstance(parsed.get("messages"), list):
                records.extend(m for m in parsed["messages"] if isinstance(m, dict))
            elif isinstance(parsed, list):
                records.extend(m for m in parsed if isinstance(m, dict))
            elif isinstance(parsed, dict):
                records.append(parsed)
        for rec in records:
            tok = _as_dict(rec.get("tokens")) or _as_dict(rec.get("usageMetadata"))
            if not tok:
                continue
            in_tok = _safe_int(tok.get("input") or tok.get("promptTokenCount"))
            out_tok = _safe_int(tok.get("output") or tok.get("candidatesTokenCount")) + _safe_int(
                tok.get("thoughts") or tok.get("thoughtsTokenCount")
            )
            c_read = _safe_int(tok.get("cached") or tok.get("cachedContentTokenCount"))
            non_cached_in = max(0, in_tok - c_read) if c_read > 0 and in_tok >= c_read else in_tok
            if non_cached_in + out_tok + c_read == 0:
                continue
            ts = _parse_timestamp(rec.get("timestamp") or rec.get("time"), mtime)
            model = str(rec.get("model") or "gemini-2.5-pro")
            events.append(
                UsageEvent(
                    agent="gemini_cli",
                    timestamp=ts,
                    model=model,
                    input_tokens=non_cached_in,
                    output_tokens=out_tok,
                    cache_read_tokens=c_read,
                    cache_write_tokens=0,
                )
            )
    return events


def _scan_copilot_cli_dir(root: Path) -> list[UsageEvent]:
    """Read-only scan of GitHub Copilot CLI `~/.copilot/session-state/*/events.jsonl` usage records."""
    events: list[UsageEvent] = []
    for fpath in _iter_recent_files(root, "*.jsonl"):
        try:
            mtime = fpath.stat().st_mtime
            lines = fpath.read_text(encoding="utf-8", errors="ignore").splitlines()
        except OSError:
            continue
        for ln in lines:
            if "usage" not in ln and "token" not in ln:
                continue
            try:
                rec = json.loads(ln)
            except json.JSONDecodeError:
                continue
            if not isinstance(rec, dict):
                continue
            data = _as_dict(rec.get("data"))
            usage = _as_dict(data.get("usage")) or _as_dict(rec.get("usage"))
            if not usage:
                continue
            in_tok = _safe_int(usage.get("input_tokens") or usage.get("prompt_tokens"))
            out_tok = _safe_int(usage.get("output_tokens") or usage.get("completion_tokens"))
            c_read = _safe_int(usage.get("cached_input_tokens") or usage.get("cache_read_input_tokens"))
            non_cached_in = max(0, in_tok - c_read) if c_read > 0 and in_tok >= c_read else in_tok
            if non_cached_in + out_tok + c_read == 0:
                continue
            ts = _parse_timestamp(rec.get("timestamp"), mtime)
            model = str(data.get("model") or rec.get("model") or "copilot-cli")
            events.append(
                UsageEvent(
                    agent="copilot_cli",
                    timestamp=ts,
                    model=model,
                    input_tokens=non_cached_in,
                    output_tokens=out_tok,
                    cache_read_tokens=c_read,
                    cache_write_tokens=0,
                )
            )
    return events


def _scan_vieforge_traces(trace_path: Path) -> list[UsageEvent]:
    if not trace_path.is_file():
        return []
    events: list[UsageEvent] = []
    try:
        mtime = trace_path.stat().st_mtime
        lines = trace_path.read_text(encoding="utf-8", errors="ignore").splitlines()
    except OSError:
        return []
    for ln in lines:
        if not ln.strip():
            continue
        try:
            rec = json.loads(ln)
        except json.JSONDecodeError:
            continue
        if not isinstance(rec, dict):
            continue
        in_tok = _safe_int(rec.get("gen_ai.usage.input_tokens") or rec.get("input_tokens"))
        out_tok = _safe_int(rec.get("gen_ai.usage.output_tokens") or rec.get("output_tokens"))
        if in_tok + out_tok == 0:
            continue
        cache_hit = bool(rec.get("vieforge.cache_hit") or rec.get("cache_hit"))
        model = str(rec.get("gen_ai.request.model") or rec.get("model") or "ollama")
        ts = _parse_timestamp(rec.get("timestamp") or rec.get("created_at") or rec.get("ts"), mtime)
        cost_val = rec.get("vieforge.cost_usd") if rec.get("vieforge.cost_usd") is not None else rec.get("cost_usd")
        cost_override = (
            float(cost_val)
            if isinstance(cost_val, (int, float)) and not isinstance(cost_val, bool) and cost_val >= 0
            else None
        )
        events.append(
            UsageEvent(
                agent="vieforge_local",
                timestamp=ts,
                model=model,
                input_tokens=0 if cache_hit else in_tok,
                output_tokens=out_tok,
                cache_read_tokens=in_tok if cache_hit else 0,
                cache_write_tokens=0,
                cost_usd_override=cost_override,
            )
        )
    return events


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

    # Cline VS Code / CLI (read-only numeric usage only)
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

    # Gemini CLI & GitHub Copilot CLI (read-only numeric usage only)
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
