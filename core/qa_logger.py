"""Single-Key QA Gate Feedback Logger (`qa_feedback.jsonl`).

Maps concise single-key review codes from `config/qa_error_codes.json` into structured
JSONL records and produces compact failure summaries for Tier 1 root-cause patching.
100% Python stdlib.
"""

from __future__ import annotations

import json
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.paths import default_data_dir, resolve_asset

ROOT_DIR = Path(__file__).resolve().parent.parent
DEFAULT_QA_CODES_PATH = resolve_asset("config/qa_error_codes.json")
DEFAULT_QA_LOG_PATH = default_data_dir() / "qa_feedback.jsonl"


def load_qa_codes(codes_path: Path | None = None) -> dict[str, dict[str, Any]]:
    path = codes_path or DEFAULT_QA_CODES_PATH
    if path.exists():
        data = json.loads(path.read_text(encoding="utf-8"))
        return dict(data.get("codes", {}))
    return {
        "OK": {"key": "y", "severity": "info", "description": "Passed quality gate."},
        "REJECT_OTHER": {"key": "x", "severity": "error", "description": "Rejected."},
    }


class QALogger:
    """Append-only JSONL logger for human/automated QA gate decisions."""

    def __init__(
        self,
        log_path: Path | str | None = None,
        codes_path: Path | str | None = None,
    ) -> None:
        self.log_path = Path(log_path) if log_path is not None else DEFAULT_QA_LOG_PATH
        self.codes = load_qa_codes(Path(codes_path) if codes_path is not None else None)
        self._key_to_code = {
            str(meta.get("key", "")).lower(): code
            for code, meta in self.codes.items()
            if meta.get("key")
        }

    def resolve_code(self, code_or_key: str) -> str:
        token = code_or_key.strip()
        upper = token.upper()
        if upper in self.codes:
            return upper
        lower = token.lower()
        if lower in self._key_to_code:
            return self._key_to_code[lower]
        return "REJECT_OTHER"

    def log(
        self,
        job_id: str,
        item_id: str | int,
        code_or_key: str,
        *,
        stage: str = "",
        note: str = "",
    ) -> dict[str, Any]:
        code = self.resolve_code(code_or_key)
        meta = self.codes.get(code, {})
        record = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "job_id": job_id,
            "item_id": str(item_id),
            "stage": stage,
            "code": code,
            "severity": meta.get("severity", "error"),
            "note": note.strip(),
        }
        self.log_path.parent.mkdir(parents=True, exist_ok=True)
        with self.log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def summarize(self, job_id: str | None = None) -> dict[str, Any]:
        if not self.log_path.exists():
            return {"total": 0, "ok": 0, "pass_rate_pct": 0.0, "by_code": {}}
        counts: Counter[str] = Counter()
        for line in self.log_path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                continue
            if job_id is not None and rec.get("job_id") != job_id:
                continue
            counts[str(rec.get("code", "REJECT_OTHER"))] += 1
        total = sum(counts.values())
        ok = counts.get("OK", 0)
        return {
            "total": total,
            "ok": ok,
            "pass_rate_pct": round((ok / total) * 100.0, 1) if total > 0 else 0.0,
            "by_code": dict(counts),
        }


def emit_genai_span(
    *,
    operation: str,
    provider: str,
    model: str,
    input_tokens: int = 0,
    output_tokens: int = 0,
    cost_usd: float = 0.0,
    cache_hit: bool = False,
    trace_path: Path | str | None = None,
) -> dict[str, Any]:
    """Emit an OpenTelemetry GenAI Semantic Convention span record to JSONL."""
    span = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gen_ai.operation.name": operation,
        "gen_ai.provider.name": provider,
        "gen_ai.request.model": model,
        "gen_ai.usage.input_tokens": int(input_tokens),
        "gen_ai.usage.output_tokens": int(output_tokens),
        "vieforge.cost_usd": round(float(cost_usd), 6),
        "vieforge.cache_hit": bool(cache_hit),
    }
    out = Path(trace_path) if trace_path is not None else (default_data_dir() / "genai_traces.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(span, ensure_ascii=False) + "\n")
    return span


def emit_mcp_tool_span(
    *,
    tool_name: str,
    tool_call_id: str = "",
    mcp_protocol_version: str = "2025-11-25",
    status: str = "ok",
    duration_ms: float = 0.0,
    trace_path: Path | str | None = None,
) -> dict[str, Any]:
    """Emit an OpenTelemetry GenAI `execute_tool` span for MCP calls (opt-in payloads: zero code/prompts logged)."""
    span = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "gen_ai.operation.name": "execute_tool",
        "gen_ai.tool.name": str(tool_name),
        "gen_ai.tool.call.id": str(tool_call_id),
        "mcp.protocol.version": str(mcp_protocol_version),
        "vieforge.tool_status": str(status),
        "vieforge.duration_ms": round(float(duration_ms), 3),
    }
    out = Path(trace_path) if trace_path is not None else (default_data_dir() / "genai_traces.jsonl")
    out.parent.mkdir(parents=True, exist_ok=True)
    with out.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(span, ensure_ascii=False) + "\n")
    return span
