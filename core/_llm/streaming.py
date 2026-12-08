"""Zero-dependency SSE & NDJSON streaming parsers for OpenAI, Anthropic, and Ollama."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from typing import Any

from core._llm.providers import _as_dict, _safe_nonneg_int, extract_usage_metrics


@dataclass
class StreamChunk:
    delta: str
    done: bool = False
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    cache_creation_tokens: int = 0


def iter_sse_json_events(raw_lines: Iterable[bytes | str]) -> Iterator[dict[str, Any]]:
    """Parse Server-Sent Events (`data: {...}`) lines into JSON dicts until `[DONE]`."""
    for raw in raw_lines:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        stripped = line.strip()
        if not stripped or stripped.startswith(":"):
            continue
        if not stripped.startswith("data:"):
            continue
        data_str = stripped[5:].strip()
        if not data_str or data_str == "[DONE]":
            if data_str == "[DONE]":
                break
            continue
        try:
            obj = json.loads(data_str)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def iter_ndjson_events(raw_lines: Iterable[bytes | str]) -> Iterator[dict[str, Any]]:
    """Parse newline-delimited JSON objects (used by native Ollama `/api/chat`)."""
    for raw in raw_lines:
        line = raw.decode("utf-8", errors="replace") if isinstance(raw, bytes) else raw
        stripped = line.strip()
        if not stripped:
            continue
        try:
            obj = json.loads(stripped)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            yield obj


def parse_openai_sse_stream(raw_lines: Iterable[bytes | str]) -> Iterator[StreamChunk]:
    """Yield text deltas and final usage/cache counters from an OpenAI-compatible SSE stream."""
    usage = {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_creation_tokens": 0}
    for ev in iter_sse_json_events(raw_lines):
        if isinstance(ev.get("usage"), dict):
            usage = extract_usage_metrics("openai", ev)
        choices = ev.get("choices")
        if isinstance(choices, list) and choices:
            first = _as_dict(choices[0])
            delta_obj = _as_dict(first.get("delta"))
            piece = delta_obj.get("content")
            if isinstance(piece, str) and piece:
                yield StreamChunk(delta=piece, done=False)
    yield StreamChunk(
        delta="",
        done=True,
        input_tokens=usage["input_tokens"],
        output_tokens=usage["output_tokens"],
        cache_read_tokens=usage["cache_read_tokens"],
        cache_creation_tokens=usage["cache_creation_tokens"],
    )


def parse_anthropic_sse_stream(raw_lines: Iterable[bytes | str]) -> Iterator[StreamChunk]:
    """Yield text deltas and final usage/Prompt Cache counters from an Anthropic Messages SSE stream."""
    in_tok = 0
    out_tok = 0
    c_read = 0
    c_write = 0
    for ev in iter_sse_json_events(raw_lines):
        ev_type = str(ev.get("type") or "")
        if ev_type == "message_start":
            msg = _as_dict(ev.get("message"))
            m_usage = extract_usage_metrics("anthropic", msg)
            in_tok = max(in_tok, m_usage["input_tokens"])
            out_tok = max(out_tok, m_usage["output_tokens"])
            c_read = max(c_read, m_usage["cache_read_tokens"])
            c_write = max(c_write, m_usage["cache_creation_tokens"])
        elif ev_type == "content_block_delta":
            delta_obj = _as_dict(ev.get("delta"))
            if delta_obj.get("type") == "text_delta":
                piece = delta_obj.get("text")
                if isinstance(piece, str) and piece:
                    yield StreamChunk(delta=piece, done=False)
        elif ev_type == "message_delta":
            u = _as_dict(ev.get("usage"))
            out_tok = max(out_tok, _safe_nonneg_int(u.get("output_tokens")))
            if "input_tokens" in u:
                in_tok = max(in_tok, _safe_nonneg_int(u.get("input_tokens")))
            if "cache_read_input_tokens" in u:
                c_read = max(c_read, _safe_nonneg_int(u.get("cache_read_input_tokens")))
            if "cache_creation_input_tokens" in u:
                c_write = max(c_write, _safe_nonneg_int(u.get("cache_creation_input_tokens")))
    yield StreamChunk(
        delta="",
        done=True,
        input_tokens=in_tok,
        output_tokens=out_tok,
        cache_read_tokens=c_read,
        cache_creation_tokens=c_write,
    )


def parse_ollama_ndjson_stream(raw_lines: Iterable[bytes | str]) -> Iterator[StreamChunk]:
    """Yield text deltas and final eval token counts from an Ollama `/api/chat` NDJSON stream."""
    in_tok = 0
    out_tok = 0
    for ev in iter_ndjson_events(raw_lines):
        msg = _as_dict(ev.get("message"))
        piece = msg.get("content")
        if isinstance(piece, str) and piece:
            yield StreamChunk(delta=piece, done=False)
        if ev.get("done"):
            usage = extract_usage_metrics("ollama", ev)
            in_tok = usage["input_tokens"]
            out_tok = usage["output_tokens"]
            break
    yield StreamChunk(delta="", done=True, input_tokens=in_tok, output_tokens=out_tok)
