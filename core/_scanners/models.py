"""Data models, pricing lookup, timestamp & safe numeric helpers for local usage scanning."""

from __future__ import annotations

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
