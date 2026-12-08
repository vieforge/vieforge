"""Stateless HTTP request builders, SQLite WAL response cache & OTel trace writer for `core.llm_router`."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import time
from pathlib import Path
from typing import Any

from core._llm.providers import _is_reasoning_model


def build_openai_request(
    *,
    model: str,
    api_key: str,
    endpoint: str,
    messages: list[dict[str, str]],
    json_mode: bool,
    temperature: float,
    stream: bool = False,
) -> tuple[dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    payload: dict[str, Any] = {
        "model": model,
        "messages": messages,
        "stream": stream,
    }
    if stream:
        payload["stream_options"] = {"include_usage": True}
    if not _is_reasoning_model(model):
        payload["temperature"] = temperature
    if json_mode:
        payload["response_format"] = {"type": "json_object"}
    sys_text = "".join(m.get("content", "") for m in messages if m.get("role") == "system")
    explicit_cache_key = os.getenv("TIERFORGE_OPENAI_PROMPT_CACHE_KEY", "").strip()
    if explicit_cache_key:
        payload["prompt_cache_key"] = explicit_cache_key
    elif len(sys_text) >= 3500 and "api.openai.com" in endpoint.lower():
        payload["prompt_cache_key"] = f"vf:{hashlib.sha256(sys_text.encode('utf-8')).hexdigest()[:16]}"
    return headers, payload


def build_anthropic_request(
    *,
    model: str,
    api_key: str,
    prompt: str,
    system: str,
    temperature: float,
    stream: bool = False,
) -> tuple[dict[str, str], dict[str, Any]]:
    headers: dict[str, str] = {
        "Content-Type": "application/json",
        "anthropic-version": os.getenv("TIERFORGE_ANTHROPIC_VERSION", "2023-06-01"),
    }
    if api_key:
        headers["x-api-key"] = api_key
    payload: dict[str, Any] = {
        "model": model,
        "max_tokens": int(os.getenv("TIERFORGE_ANTHROPIC_MAX_TOKENS", "4096")),
        "temperature": temperature,
        "messages": [{"role": "user", "content": prompt}],
    }
    if stream:
        payload["stream"] = True
    if system:
        force_cache = os.getenv("TIERFORGE_ANTHROPIC_PROMPT_CACHE", "").strip() == "1"
        if len(system) >= 3500 or force_cache:
            cache_ctrl: dict[str, str] = {"type": "ephemeral"}
            ttl = os.getenv("TIERFORGE_ANTHROPIC_CACHE_TTL", "").strip()
            if ttl in ("5m", "1h"):
                cache_ctrl["ttl"] = ttl
            payload["system"] = [{"type": "text", "text": system, "cache_control": cache_ctrl}]
        else:
            payload["system"] = system
    return headers, payload


def init_llm_cache_db(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(db_path, timeout=5.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute(
            "CREATE TABLE IF NOT EXISTS llm_cache ("
            "cache_key TEXT PRIMARY KEY, model TEXT NOT NULL, "
            "response_text TEXT NOT NULL, created_at REAL NOT NULL)"
        )


def compute_cache_key(model: str, prompt: str, system: str, json_mode: bool) -> str:
    raw = json.dumps(
        {"model": model, "system": system, "prompt": prompt, "json_mode": json_mode},
        sort_keys=True,
        ensure_ascii=False,
    )
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def read_llm_cache(db_path: Path, key: str) -> str | None:
    with sqlite3.connect(db_path, timeout=5.0) as conn:
        row = conn.execute("SELECT response_text FROM llm_cache WHERE cache_key = ?", (key,)).fetchone()
        return str(row[0]) if row is not None else None


def write_llm_cache(db_path: Path, key: str, model: str, text: str) -> None:
    with sqlite3.connect(db_path, timeout=5.0) as conn:
        conn.execute(
            "INSERT OR REPLACE INTO llm_cache (cache_key, model, response_text, created_at) VALUES (?, ?, ?, ?)",
            (key, model, text, time.time()),
        )


def append_genai_trace(
    trace_path: Path,
    *,
    provider: str,
    model: str,
    usage: dict[str, int],
    cache_hit: bool = False,
    streamed: bool = False,
) -> None:
    """Append numeric-only OTel `gen_ai.*` usage + Prompt Cache telemetry."""
    if (
        usage.get("input_tokens", 0)
        + usage.get("output_tokens", 0)
        + usage.get("cache_read_tokens", 0)
        + usage.get("cache_creation_tokens", 0)
        <= 0
    ):
        return
    rec = {
        "timestamp": time.time(),
        "gen_ai.system": provider,
        "gen_ai.request.model": model,
        "gen_ai.usage.input_tokens": int(usage.get("input_tokens", 0)),
        "gen_ai.usage.output_tokens": int(usage.get("output_tokens", 0)),
        "gen_ai.usage.cache_read_input_tokens": int(usage.get("cache_read_tokens", 0)),
        "gen_ai.usage.cache_creation_input_tokens": int(usage.get("cache_creation_tokens", 0)),
        "vieforge.cache_hit": bool(cache_hit),
        "vieforge.streamed": bool(streamed),
    }
    try:
        trace_path.parent.mkdir(parents=True, exist_ok=True)
        with trace_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass
