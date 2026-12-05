"""Zero-Dependency Local 7B/8B LLM Filter & Deterministic Repair Guard (MIT, 100% Python Stdlib).

Addresses four verified failure modes of local 7B/8B models (such as Qwen3-8B on 8 GB GPUs):
1. Protocol-level Think Suppression + 1-Turn Adaptive Thinking (`apply_think_policy`):
   - Injects `think: false` (Ollama native) or `reasoning_effort: "none"` (OpenAI-compatible)
     for fast extraction/classification turns (3-5x speedup, avoids exhausting token caps).
   - Automatically re-enables thinking for ONE turn when trailing tool/user context contains
     a real traceback or test failure (`needs_adaptive_thinking`).
2. Anti-Ping-Pong Silent-Turn Filter (`should_suppress_silent_chatter`):
   - Detects polite non-handoff filler ("silent turn complete", "no further action", "standing by")
     so multi-agent chat rooms do not bounce idle acknowledgements back and forth.
3. Deterministic Python Syntax Guard (`repair_python_source`, `repair_tool_call_arguments`):
   - Repairs literal `\\n`/`\\t` escape drift and accidental markdown fences in `.py` payloads
     ONLY when `ast.parse()` succeeds cleanly.
4. Resilient JSON Extraction (`extract_json_safely`):
   - Strips `<think>...</think>` blocks and markdown fences before JSON parsing.
"""

from __future__ import annotations

import ast
import copy
import json
import re
import textwrap
from typing import Any

THINKING_MODEL_PREFIXES = ("qwen3", "deepseek-r1", "qwq")

PROTOCOL_HANDOFF_MARKERS = (
    "PLAN_READY",
    "READY_FOR_AUDIT",
    "AUDIT_PASS",
    "AUDIT_PASSED",
    "AUDIT_FAIL",
    "AUDIT_FAILED",
    "CHANGES_REQUESTED",
    "APPROVED - DONE",
    "HALTED_GATE - DONE",
    "STATUS:",
    "NEXT_SEAT:",
)

SILENT_CHATTER_PATTERNS = (
    re.compile(r"\bsilent\s+turn\b", re.IGNORECASE),
    re.compile(r"\bno\s+further\s+action\b", re.IGNORECASE),
    re.compile(r"\bno\s+action\s+(?:required|needed)\b", re.IGNORECASE),
    re.compile(r"\bnothing\s+(?:further|more|else)\s+to\s+do\b", re.IGNORECASE),
    re.compile(r"\b(?:staying|remaining)\s+silent\b", re.IGNORECASE),
    re.compile(r"\bstanding\s+by\b", re.IGNORECASE),
    re.compile(r"\bturn\s+(?:is\s+)?complete\b", re.IGNORECASE),
    re.compile(r"\bcompleted\s+my\s+(?:role|turn|part)\b", re.IGNORECASE),
    re.compile(r"\balready\s+(?:handed\s+off|completed|finished)\b", re.IGNORECASE),
    re.compile(r"\b(?:waiting|awaiting)\s+for\s+(?:builder|auditor|governor|architect|next)\b", re.IGNORECASE),
    re.compile(r"^\s*(?:acknowledged|understood|noted|ok|okay|done|no\s+reply)\.?\s*$", re.IGNORECASE),
)

DEBUG_ERROR_PATTERNS = (
    re.compile(r"\bTraceback\s*\(most recent call last\)", re.IGNORECASE),
    re.compile(r"\b(?:SyntaxError|AssertionError|JSONDecodeError|NameError|TypeError|AttributeError|ImportError)\b"),
    re.compile(r"\b(?:ERROR|FAIL):\s+test_", re.IGNORECASE),
    re.compile(r'"exit"\s*:\s*[1-9]\d*'),
    re.compile(r"Could not find oldString", re.IGNORECASE),
    re.compile(r'"is_error"\s*:\s*true', re.IGNORECASE),
)

PY_WRITE_TOOLS = frozenset({"write", "write_file", "create_file", "edit", "edit_file", "patch"})
PATH_KEYS = ("filePath", "file_path", "path", "filename")
CONTENT_KEYS = ("content", "newString", "new_string", "code", "text")
FENCE_RE = re.compile(r"^\s*```(?:python|py)?\s*\r?\n(.*?)\r?\n```\s*$", re.DOTALL | re.IGNORECASE)
JSON_FENCE_RE = re.compile(r"```(?:json)?\s*\r?\n?(.*?)```", re.DOTALL | re.IGNORECASE)
THINK_BLOCK_RE = re.compile(r"<think>.*?</think>", re.DOTALL | re.IGNORECASE)


def is_thinking_model(model_name: str) -> bool:
    """Return True if the model family natively emits thinking/reasoning blocks."""
    low = (model_name or "").strip().lower()
    if "/" in low:
        low = low.rsplit("/", 1)[-1]
    return any(low.startswith(prefix) for prefix in THINKING_MODEL_PREFIXES)


def _message_text(msg: Any) -> str:
    if not isinstance(msg, dict):
        return ""
    content = msg.get("content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for item in content:
            if isinstance(item, dict) and isinstance(item.get("text"), str):
                parts.append(item["text"])
            elif isinstance(item, str):
                parts.append(item)
        return "\n".join(parts)
    return ""


def needs_adaptive_thinking(messages: Any) -> bool:
    """Enable thinking for ONE turn when trailing tool/user context contains a real error/traceback."""
    if not isinstance(messages, list) or not messages:
        return False
    tail: list[dict[str, Any]] = []
    for msg in reversed(messages):
        if not isinstance(msg, dict):
            continue
        role = str(msg.get("role", "")).lower()
        if role == "assistant":
            break
        tail.append(msg)
    for msg in tail:
        role = str(msg.get("role", "")).lower()
        if role not in {"tool", "user"}:
            continue
        txt = _message_text(msg)
        if any(pat.search(txt) for pat in DEBUG_ERROR_PATTERNS):
            return True
    return False


def apply_think_policy(
    payload: dict[str, Any],
    *,
    endpoint_style: str = "ollama",
    disable_thinking: bool = True,
    adaptive_thinking: bool = True,
) -> tuple[dict[str, Any], dict[str, bool]]:
    """Inject protocol-level think suppression for thinking models unless debug thinking triggers."""
    updated = copy.deepcopy(payload)
    meta = {"think_disabled": False, "adaptive_think_enabled": False}
    if not disable_thinking:
        return updated, meta

    model_name = str(updated.get("model", ""))
    if model_name and not is_thinking_model(model_name):
        return updated, meta

    if adaptive_thinking and needs_adaptive_thinking(updated.get("messages")):
        meta["adaptive_think_enabled"] = True
        if endpoint_style == "ollama":
            updated["think"] = True
        elif endpoint_style == "openai" and updated.get("reasoning_effort") == "none":
            updated.pop("reasoning_effort", None)
        return updated, meta

    if endpoint_style == "openai":
        updated["reasoning_effort"] = "none"
        meta["think_disabled"] = True
    else:
        updated["think"] = False
        meta["think_disabled"] = True
    return updated, meta


def _can_parse_python(source: str, *, allow_indented: bool = False) -> bool:
    try:
        ast.parse(source)
        return True
    except SyntaxError:
        if not allow_indented:
            return False
    dedented = textwrap.dedent(source)
    if dedented == source:
        return False
    try:
        ast.parse(dedented)
        return True
    except SyntaxError:
        return False


def _unescape_outside_quotes(source: str) -> str:
    """Convert literal `\\n` and `\\t` outside Python string literals while respecting comments."""
    out: list[str] = []
    i = 0
    n = len(source)
    quote: str | None = None
    in_comment = False

    while i < n:
        ch = source[i]
        if in_comment:
            if ch == "\\" and i + 1 < n and source[i + 1] == "n":
                out.append("\n")
                in_comment = False
                i += 2
                continue
            out.append(ch)
            if ch == "\n":
                in_comment = False
            i += 1
            continue

        if quote is None:
            if ch == "#":
                in_comment = True
                out.append(ch)
                i += 1
                continue
            if source[i : i + 3] in ('"""', "'''"):
                quote = source[i : i + 3]
                out.append(quote)
                i += 3
                continue
            if ch in ('"', "'"):
                quote = ch
                out.append(ch)
                i += 1
                continue
            if ch == "\\" and i + 1 < n and source[i + 1] == "n":
                out.append("\n")
                i += 2
                continue
            if ch == "\\" and i + 1 < n and source[i + 1] == "t":
                out.append("\t")
                i += 2
                continue
            out.append(ch)
            i += 1
        else:
            if len(quote) == 3:
                if source[i : i + 3] == quote:
                    out.append(quote)
                    quote = None
                    i += 3
                    continue
                if ch == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                out.append(ch)
                i += 1
            else:
                if ch == "\\" and i + 1 < n:
                    out.append(source[i : i + 2])
                    i += 2
                    continue
                out.append(ch)
                if ch == quote or ch == "\n":
                    quote = None
                i += 1
    return "".join(out)


def _unescape_full_double_escaped(source: str) -> str:
    sentinel_n = "\x00ESC_N\x00"
    sentinel_t = "\x00ESC_T\x00"
    protected = source.replace("\\\\n", sentinel_n).replace("\\\\t", sentinel_t)
    unwrapped = protected.replace("\\n", "\n").replace("\\t", "\t")
    return unwrapped.replace(sentinel_n, "\\n").replace(sentinel_t, "\\t")


def repair_python_source(source: str, *, allow_indented: bool = False) -> tuple[str, bool]:
    """Deterministically repair 7B/8B literal-newline or fence drift ONLY when `ast.parse` passes."""
    if not isinstance(source, str) or not source.strip():
        return source, False
    if _can_parse_python(source, allow_indented=allow_indented):
        return source, False

    candidates: list[str] = []
    fence_match = FENCE_RE.match(source)
    if fence_match:
        inner = fence_match.group(1)
        candidates.append(inner)
        candidates.append(_unescape_outside_quotes(inner))

    if "\\n" in source or "\\t" in source:
        candidates.append(_unescape_outside_quotes(source))
        candidates.append(_unescape_full_double_escaped(source))

    for cand in candidates:
        if cand != source and _can_parse_python(cand, allow_indented=allow_indented):
            return cand, True
    return source, False


def repair_tool_call_arguments(
    tool_name: str,
    raw_arguments: str | dict[str, Any],
) -> tuple[str | dict[str, Any], bool]:
    """Repair `.py` code payloads inside file-writing tool call arguments."""
    clean_name = (tool_name or "").strip().lower()
    if clean_name not in PY_WRITE_TOOLS:
        return raw_arguments, False

    was_str = isinstance(raw_arguments, str)
    if isinstance(raw_arguments, str):
        try:
            parsed = json.loads(raw_arguments)
        except json.JSONDecodeError:
            return raw_arguments, False
    elif isinstance(raw_arguments, dict):
        parsed = copy.deepcopy(raw_arguments)
    else:
        return raw_arguments, False

    if not isinstance(parsed, dict):
        return raw_arguments, False

    file_path = ""
    for key in PATH_KEYS:
        val = parsed.get(key)
        if isinstance(val, str) and val.strip():
            file_path = val.strip()
            break
    if not file_path.lower().endswith(".py"):
        return raw_arguments, False

    is_partial_edit = clean_name in {"edit", "edit_file", "patch"}
    repaired_any = False
    for key in CONTENT_KEYS:
        val = parsed.get(key)
        if isinstance(val, str) and val.strip():
            fixed, changed = repair_python_source(val, allow_indented=is_partial_edit)
            if changed:
                parsed[key] = fixed
                repaired_any = True

    if not repaired_any:
        return raw_arguments, False

    if was_str:
        return json.dumps(parsed, ensure_ascii=False), True
    return parsed, True


def should_suppress_silent_chatter(text: str, *, has_tool_calls: bool = False) -> bool:
    """Return True if small-model text is polite silent-turn chatter causing multi-agent ping-pong."""
    if has_tool_calls or not isinstance(text, str):
        return False

    cleaned = re.sub(r"@\[\[[0-9a-f-]+\]\]\s*", "", text).strip()
    cleaned = re.sub(r"^@[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+\s*", "", cleaned).strip()
    if not cleaned:
        return False

    upper = cleaned.upper()
    if any(marker in upper for marker in PROTOCOL_HANDOFF_MARKERS):
        return False
    if len(cleaned) > 300:
        return False
    return any(pattern.search(cleaned) for pattern in SILENT_CHATTER_PATTERNS)


def extract_json_safely(raw_text: str) -> Any:
    """Strip `<think>` blocks and markdown fences (case-insensitive), then parse JSON object or array."""
    cleaned = THINK_BLOCK_RE.sub("", raw_text or "").strip()
    fence = JSON_FENCE_RE.search(cleaned)
    if fence:
        cleaned = fence.group(1).strip()
    try:
        return json.loads(cleaned)
    except json.JSONDecodeError:
        candidates: list[tuple[int, int]] = []
        for open_ch, close_ch in (("{", "}"), ("[", "]")):
            start = cleaned.find(open_ch)
            end = cleaned.rfind(close_ch)
            if start != -1 and end > start:
                candidates.append((start, end))
        candidates.sort(key=lambda pair: pair[0])
        for start, end in candidates:
            try:
                return json.loads(cleaned[start : end + 1])
            except json.JSONDecodeError:
                continue
        raise
