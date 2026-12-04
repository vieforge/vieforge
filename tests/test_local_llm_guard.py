"""Unit tests for core.local_llm_guard and LLMRouter Qwen3 think/HTTP-500 resilience."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

from core.llm_router import LLMRouter
from core.local_llm_guard import (
    apply_think_policy,
    extract_json_safely,
    is_thinking_model,
    needs_adaptive_thinking,
    repair_python_source,
    repair_tool_call_arguments,
    should_suppress_silent_chatter,
)


def test_qwen3_think_suppression_and_adaptive_debug_toggle() -> None:
    assert is_thinking_model("qwen3:8b") is True
    assert is_thinking_model("qwen2.5:7b") is False

    base = {"model": "qwen3:8b", "messages": [{"role": "user", "content": "Extract 4 JSON fields."}]}
    out, meta = apply_think_policy(base, endpoint_style="ollama")
    assert out["think"] is False
    assert meta["think_disabled"] is True

    debug = {
        "model": "qwen3:8b",
        "messages": [
            {"role": "assistant", "content": "Running pytest"},
            {"role": "tool", "content": "Traceback (most recent call last):\nAssertionError: expected 2"},
        ],
    }
    assert needs_adaptive_thinking(debug["messages"]) is True
    out_dbg, meta_dbg = apply_think_policy(debug, endpoint_style="ollama")
    assert out_dbg["think"] is True
    assert meta_dbg["adaptive_think_enabled"] is True


def test_python_escape_repair_and_silent_chatter_filter() -> None:
    broken = 'def f(x):\\n    s = "a\\nb"\\n    return x + len(s)'
    fixed, changed = repair_python_source(broken)
    assert changed is True
    assert 's = "a\\nb"' in fixed
    assert "\n    return x + len(s)" in fixed

    args = json.dumps({"filePath": "worker.py", "content": "x = 1\\nprint(x)"})
    repaired, rep_ok = repair_tool_call_arguments("write_file", args)
    assert rep_ok is True
    assert "x = 1\nprint(x)" in json.loads(str(repaired))["content"]

    assert should_suppress_silent_chatter("No further action required. Silent turn complete.") is True
    assert should_suppress_silent_chatter("AUDIT_PASS\nNEXT_SEAT: governor") is False
    assert extract_json_safely('<think>hmm</think>\n{"ok": true}') == {"ok": True}


def test_llm_router_injects_think_false_and_recovers_from_http_500_json_format() -> None:
    router = LLMRouter(base_url="http://127.0.0.1:11434", model="qwen3:8b", api_style="ollama")
    seen_payloads: list[dict[str, Any]] = []

    def _fake_post(_url: str, payload: dict[str, Any], _headers: dict[str, str]) -> dict[str, Any]:
        seen_payloads.append(dict(payload))
        if payload.get("format") == "json":
            raise urllib.error.HTTPError(
                url="http://127.0.0.1:11434/api/chat",
                code=500,
                msg="Internal Server Error",
                hdrs=None,  # type: ignore[arg-type]
                fp=io.BytesIO(b'{"error":"token repeat limit reached"}'),
            )
        return {"message": {"content": '{"title":"OK","category":"gpu"}'}}

    router._post_json = _fake_post  # type: ignore[method-assign]
    res = router.generate_json("Incident #1", required_keys=["title", "category"])
    assert res.parsed_json == {"title": "OK", "category": "gpu"}
    assert len(seen_payloads) == 2
    assert seen_payloads[0]["think"] is False
    assert seen_payloads[0].get("format") == "json"
    assert "format" not in seen_payloads[1]
