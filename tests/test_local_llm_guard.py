"""Unit, boundary & mutation-guard tests for core.local_llm_guard and LLMRouter Qwen3 resilience."""

from __future__ import annotations

import io
import json
import urllib.error
from typing import Any

import pytest

from core.llm_router import LLMRouter
from core.local_llm_guard import (
    _can_parse_python,
    _message_text,
    _unescape_outside_quotes,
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
    assert is_thinking_model("ollama/deepseek-r1:8b") is True
    assert is_thinking_model("hf.co/Qwen/QwQ-32B") is True
    assert is_thinking_model("qwen2.5:7b") is False
    assert is_thinking_model("") is False

    base = {"model": "qwen3:8b", "messages": [{"role": "user", "content": "Extract 4 JSON fields."}]}
    out, meta = apply_think_policy(base, endpoint_style="ollama")
    assert out["think"] is False
    assert meta == {"think_disabled": True, "adaptive_think_enabled": False}

    # OpenAI-compatible style sets reasoning_effort="none"
    out_oai, meta_oai = apply_think_policy(base, endpoint_style="openai")
    assert out_oai["reasoning_effort"] == "none"
    assert meta_oai["think_disabled"] is True

    # Non-thinking model or disable_thinking=False leaves payload untouched
    out_non, meta_non = apply_think_policy({"model": "qwen2.5:7b", "messages": []}, endpoint_style="ollama")
    assert "think" not in out_non and meta_non["think_disabled"] is False
    out_off, meta_off = apply_think_policy(base, disable_thinking=False)
    assert "think" not in out_off and meta_off["think_disabled"] is False

    debug = {
        "model": "qwen3:8b",
        "reasoning_effort": "none",
        "messages": [
            {"role": "assistant", "content": "Running pytest"},
            {"role": "tool", "content": "Traceback (most recent call last):\nAssertionError: expected 2"},
        ],
    }
    assert needs_adaptive_thinking(debug["messages"]) is True
    out_dbg, meta_dbg = apply_think_policy(debug, endpoint_style="ollama")
    assert out_dbg["think"] is True
    assert meta_dbg["adaptive_think_enabled"] is True

    # OpenAI adaptive thinking clears stale reasoning_effort="none" but preserves explicit "high"
    out_dbg_oai, meta_dbg_oai = apply_think_policy(debug, endpoint_style="openai")
    assert meta_dbg_oai["adaptive_think_enabled"] is True
    assert "reasoning_effort" not in out_dbg_oai

    debug_high = dict(debug, reasoning_effort="high")
    out_dbg_high, _ = apply_think_policy(debug_high, endpoint_style="openai")
    assert out_dbg_high.get("reasoning_effort") == "high"

    # adaptive_thinking=False still disables think even on traceback
    out_forced, meta_forced = apply_think_policy(debug, endpoint_style="ollama", adaptive_thinking=False)
    assert out_forced["think"] is False and meta_forced["think_disabled"] is True


def test_message_text_and_adaptive_thinking_edge_cases() -> None:
    assert _message_text("not-a-dict") == ""
    assert _message_text({"role": "user", "content": 123}) == ""
    assert (
        _message_text(
            {
                "role": "user",
                "content": [
                    {"type": "image", "url": "x"},
                    {"type": "text", "text": "line1"},
                    "line2",
                    42,
                ],
            }
        )
        == "line1\nline2"
    )

    assert needs_adaptive_thinking(None) is False
    assert needs_adaptive_thinking("not-a-list") is False
    assert needs_adaptive_thinking([]) is False

    # Old error BEFORE last assistant message must NOT re-trigger adaptive thinking
    stale_msgs = [
        {"role": "tool", "content": "SyntaxError: bad"},
        {"role": "assistant", "content": "Fixed it."},
        "non-dict-noise",
        {"role": "system", "content": "Traceback (most recent call last): ignored"},
        {"role": "user", "content": [{"type": "text", "text": "Great, continue."}]},
    ]
    assert needs_adaptive_thinking(stale_msgs) is False

    # Structured multipart user message with error triggers adaptive thinking
    multipart_err = [
        {"role": "user", "content": [{"type": "image"}, {"type": "text", "text": '{"exit": 1, "is_error": true}'}]}
    ]
    assert needs_adaptive_thinking(multipart_err) is True


def test_python_escape_repair_unescape_quotes_comments_and_indented() -> None:
    # 1. Literal \n outside quotes while preserving \n inside double quotes
    broken = 'def f(x):\\n    s = "a\\nb"\\n    return x + len(s)'
    fixed, changed = repair_python_source(broken)
    assert changed is True
    assert 's = "a\\nb"' in fixed
    assert "\n    return x + len(s)" in fixed

    # 2. Comments with literal \n, literal \t inside comment (must stay untouched), real \n followed by code, and EOF backslash
    comment_src = '# heading\\tkeep\\nx = 1\\n# real comment\\tkeep\ny = 2\\nz = 3\\n# trail\\'
    unesc_comment = _unescape_outside_quotes(comment_src)
    assert unesc_comment == "# heading\\tkeep\nx = 1\n# real comment\\tkeep\ny = 2\nz = 3\n# trail\\"

    tab_src = "if True:\\n\\tval = 1\\n# end"
    assert _unescape_outside_quotes(tab_src) == "if True:\n\tval = 1\n# end"
    assert _unescape_outside_quotes("x = 1\\") == "x = 1\\"

    # 3. Triple-quoted strings & escaped quotes inside strings stay intact (direct + repair_python_source)
    triple = 'def g():\\n    doc = """line1\\n\\"\\"\\"quoted\\"\\"\\"\\nline2"""\\n    s = \'it\\\'s\\tok\'\\n    return doc + s'
    unesc_triple = _unescape_outside_quotes(triple)
    assert 'doc = """line1\\n\\"\\"\\"quoted\\"\\"\\"\\nline2"""\n    s = \'it\\\'s\\tok\'\n' in unesc_triple
    fixed_triple, ok_triple = repair_python_source(triple)
    assert ok_triple is True
    assert '"""line1\\n\\"\\"\\"quoted\\"\\"\\"\\nline2"""' in fixed_triple
    assert "\n    return doc + s" in fixed_triple
    assert _unescape_outside_quotes('"""unclosed\\') == '"""unclosed\\'
    assert _unescape_outside_quotes('"unclosed\\') == '"unclosed\\'

    # 4. Markdown fenced python block (including CRLF) & double-escaped fallback
    fenced = "```python\r\nx = 1\\nprint(x)\r\n```"
    fixed_fence, ok_fence = repair_python_source(fenced)
    assert ok_fence is True
    assert fixed_fence == "x = 1\nprint(x)"

    # 5. Indented snippet repair (allow_indented=True vs False) & unrepairable source
    indented_ok = "    x = 1\n    return x"
    assert _can_parse_python(indented_ok, allow_indented=False) is False
    assert _can_parse_python(indented_ok, allow_indented=True) is True
    assert _can_parse_python("def (", allow_indented=True) is False  # dedented == source
    assert _can_parse_python("    def (", allow_indented=True) is False  # dedented still SyntaxError

    indented_broken = "    x = 1\\n    y = x + 2"
    fixed_ind, ok_ind = repair_python_source(indented_broken, allow_indented=True)
    assert ok_ind is True and fixed_ind == "    x = 1\n    y = x + 2"

    assert repair_python_source("   ") == ("   ", False)
    assert repair_python_source(None) == (None, False)  # type: ignore[arg-type]
    assert repair_python_source("x = 1\n") == ("x = 1\n", False)
    assert repair_python_source("def broken(:") == ("def broken(:", False)


def test_repair_tool_call_arguments_all_branches() -> None:
    # JSON string payload for write_file (.py)
    args = json.dumps({"filePath": "worker.py", "content": "x = 1\\nprint(x)"})
    repaired, rep_ok = repair_tool_call_arguments("write_file", args)
    assert rep_ok is True
    assert "x = 1\nprint(x)" in json.loads(str(repaired))["content"]

    # Dict payload for partial edit_file (.py) with indented snippet
    dict_args = {"file_path": "pkg/mod.py", "new_string": "    a = 1\\n    b = a + 1"}
    rep_dict, ok_dict = repair_tool_call_arguments("edit_file", dict_args)
    assert ok_dict is True
    assert isinstance(rep_dict, dict) and rep_dict["new_string"] == "    a = 1\n    b = a + 1"

    # Guard rails: non-write tool, invalid JSON, non-dict JSON, non-.py path, already-valid .py
    assert repair_tool_call_arguments("read_file", args) == (args, False)
    assert repair_tool_call_arguments("write_file", "{bad json") == ("{bad json", False)
    assert repair_tool_call_arguments("write_file", "[1, 2]") == ("[1, 2]", False)
    md_args = {"path": "README.md", "content": "x = 1\\nprint(x)"}
    assert repair_tool_call_arguments("write_file", md_args) == (md_args, False)
    valid_py = {"path": "ok.py", "content": "x = 1\n"}
    assert repair_tool_call_arguments("write_file", valid_py) == (valid_py, False)


def test_silent_chatter_filter_and_resilient_json_extraction() -> None:
    assert should_suppress_silent_chatter("No further action required. Silent turn complete.") is True
    assert should_suppress_silent_chatter("@[[abc123-def]] @team/auditor Standing by.") is True
    assert should_suppress_silent_chatter("AUDIT_PASS\nNEXT_SEAT: governor") is False
    assert should_suppress_silent_chatter("Standing by.", has_tool_calls=True) is False
    assert should_suppress_silent_chatter("@[[abc123]]   ") is False
    # Exact 300-char boundary: <= 300 suppressed; 301 not suppressed
    pad_300 = "Standing by. " + ("a" * (300 - len("Standing by. ")))
    pad_301 = pad_300 + "a"
    assert len(pad_300) == 300 and should_suppress_silent_chatter(pad_300) is True
    assert len(pad_301) == 301 and should_suppress_silent_chatter(pad_301) is False

    # JSON extraction: <think>, uppercase ```JSON, plain ```, prose-wrapped object & array
    assert extract_json_safely('<think>hmm</think>\n{"ok": true}') == {"ok": True}
    assert extract_json_safely('```JSON\n{"case": "upper"}\n```') == {"case": "upper"}
    assert extract_json_safely('```\n[1, 2, 3]\n```') == [1, 2, 3]
    assert extract_json_safely('Here are the items:\n[{"id": 1}, {"id": 2}]\nDone.') == [{"id": 1}, {"id": 2}]
    assert extract_json_safely('Result: {"a": 1} end') == {"a": 1}
    with pytest.raises(json.JSONDecodeError):
        extract_json_safely("No JSON here at all")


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
