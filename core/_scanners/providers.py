"""Read-only per-agent numeric log parsers (Claude Code, Codex, OpenCode, Cline, Gemini CLI, Copilot CLI, VieForge)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core._scanners.models import (
    UsageEvent,
    _as_dict,
    _iter_recent_files,
    _parse_timestamp,
    _safe_int,
)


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
        attrs = _as_dict(rec.get("attributes"))
        in_tok = _safe_int(
            rec.get("gen_ai.usage.input_tokens")
            or attrs.get("gen_ai.usage.input_tokens")
            or rec.get("input_tokens")
        )
        out_tok = _safe_int(
            rec.get("gen_ai.usage.output_tokens")
            or attrs.get("gen_ai.usage.output_tokens")
            or rec.get("output_tokens")
        )
        api_c_read = _safe_int(
            rec.get("gen_ai.usage.cache_read_input_tokens")
            or attrs.get("gen_ai.usage.cache_read_input_tokens")
        )
        api_c_write = _safe_int(
            rec.get("gen_ai.usage.cache_creation_input_tokens")
            or attrs.get("gen_ai.usage.cache_creation_input_tokens")
        )
        if in_tok + out_tok + api_c_read + api_c_write == 0:
            continue
        cache_hit = bool(rec.get("vieforge.cache_hit") or attrs.get("vieforge.cache_hit") or rec.get("cache_hit"))
        model = str(
            rec.get("gen_ai.request.model")
            or attrs.get("gen_ai.request.model")
            or rec.get("model")
            or "ollama"
        )
        ts = _parse_timestamp(rec.get("timestamp") or rec.get("created_at") or rec.get("ts"), mtime)
        cost_val = (
            rec.get("vieforge.cost_usd")
            if rec.get("vieforge.cost_usd") is not None
            else attrs.get("vieforge.cost_usd", rec.get("cost_usd"))
        )
        cost_override = (
            float(cost_val)
            if isinstance(cost_val, (int, float)) and not isinstance(cost_val, bool) and cost_val >= 0
            else None
        )
        c_read_total = api_c_read if api_c_read > 0 else (in_tok if cache_hit else 0)
        eff_in = 0 if (cache_hit and api_c_read == 0) else in_tok
        events.append(
            UsageEvent(
                agent="vieforge_local",
                timestamp=ts,
                model=model,
                input_tokens=eff_in,
                output_tokens=out_tok,
                cache_read_tokens=c_read_total,
                cache_write_tokens=api_c_write,
                cost_usd_override=cost_override,
            )
        )
    return events
