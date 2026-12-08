"""Clean-Room Output Trimmer & Token-Savings Counter (MIT, 100% original stdlib code).

Thin public Facade delegating pattern rules (`core._trimmers.rules`) and domain
compressors (`core._trimmers.profiles`) while preserving 100% backward compatibility.
"""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass
from typing import Any

from core._trimmers.profiles import (
    _cap_tracebacks,
    _compress_cargo_lines,
    _compress_docker_lines,
    _compress_git_lines,
    _compress_go_rust_stack,
    _compress_gradle_lines,
    _compress_jest_lines,
    _compress_js_stack,
    _compress_kubectl_lines,
    _compress_linter_lines,
    _compress_npm_lines,
    _compress_pytest_lines,
    _compress_terraform_lines,
)
from core._trimmers.rules import (
    ANSI_RE,
    HIGH_SIGNAL_ERROR_RE,
    PROGRESS_BAR_RE,
    _dedupe_consecutive,
    _strip_ansi_and_cr,
    detect_cjk_bleed,
    detect_log_mode,
    redact_secrets_text,
)

__all__ = [
    "ANSI_RE",
    "HIGH_SIGNAL_ERROR_RE",
    "PROGRESS_BAR_RE",
    "TrimResult",
    "compact_job_summary",
    "detect_cjk_bleed",
    "detect_log_mode",
    "redact_secrets_text",
    "trim_output",
]


@dataclass
class TrimResult:
    text: str
    raw_chars: int
    trimmed_chars: int
    saved_pct: float
    truncated: bool
    traceback_trimmed: bool
    secrets_redacted: int = 0
    detected_mode: str = "generic"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def trim_output(
    raw_text: str,
    *,
    max_lines: int = 60,
    max_chars: int = 4000,
    max_traceback_lines: int = 20,
    redact_secrets: bool = True,
    mode: str = "auto",
) -> TrimResult:
    """Compress raw worker stdout/stderr for low-token, secret-safe Tier 1 consumption."""
    raw_chars = len(raw_text)
    if raw_chars == 0:
        return TrimResult(
            text="",
            raw_chars=0,
            trimmed_chars=0,
            saved_pct=0.0,
            truncated=False,
            traceback_trimmed=False,
            secrets_redacted=0,
            detected_mode="generic",
        )

    lines = _strip_ansi_and_cr(raw_text)
    lines = [ln for ln in lines if not PROGRESS_BAR_RE.match(ln)]
    lines = _dedupe_consecutive(lines)

    norm_mode = (mode or "auto").strip().lower()
    detected = detect_log_mode(lines) if norm_mode == "auto" else norm_mode

    truncated = False
    tb_trimmed = False

    if detected == "pytest":
        lines, did_pytest = _compress_pytest_lines(lines)
        truncated = truncated or did_pytest
    elif detected == "linter":
        lines, did_lint = _compress_linter_lines(lines)
        truncated = truncated or did_lint
    elif detected == "js_stack":
        lines, did_js = _compress_js_stack(lines)
        tb_trimmed = tb_trimmed or did_js
    elif detected == "go_rust":
        lines, did_gr = _compress_go_rust_stack(lines, max_stack_lines=max(8, max_traceback_lines))
        tb_trimmed = tb_trimmed or did_gr
    elif detected == "git":
        lines, did_git = _compress_git_lines(lines)
        truncated = truncated or did_git
    elif detected == "docker":
        lines, did_docker = _compress_docker_lines(lines)
        truncated = truncated or did_docker
    elif detected == "npm":
        lines, did_npm = _compress_npm_lines(lines)
        truncated = truncated or did_npm
    elif detected == "cargo":
        lines, did_cargo = _compress_cargo_lines(lines)
        truncated = truncated or did_cargo
    elif detected == "gradle":
        lines, did_gradle = _compress_gradle_lines(lines)
        truncated = truncated or did_gradle
    elif detected == "jest":
        lines, did_jest = _compress_jest_lines(lines)
        truncated = truncated or did_jest
    elif detected == "terraform":
        lines, did_tf = _compress_terraform_lines(lines)
        truncated = truncated or did_tf
    elif detected == "kubectl":
        lines, did_k8s = _compress_kubectl_lines(lines)
        truncated = truncated or did_k8s

    lines, py_tb_trimmed = _cap_tracebacks(lines, max_tb_lines=max(4, max_traceback_lines))
    tb_trimmed = tb_trimmed or py_tb_trimmed

    if len(lines) > max_lines:
        budget = max(1, max_lines)
        if budget <= 2:
            lines = lines[-budget:]
        else:
            avail = budget - 1
            head_n = max(1, min(max(1, budget // 3), avail - 1))
            tail_n = max(1, avail - head_n)
            middle = lines[head_n : len(lines) - tail_n]

            max_retained = min(max(0, avail - 4), max(2, min(8, budget // 5)))
            retained_errors = (
                [ln for ln in middle if HIGH_SIGNAL_ERROR_RE.search(ln)][:max_retained]
                if max_retained > 0
                else []
            )
            if retained_errors:
                rem = max(2, avail - len(retained_errors) - 1)
                head_n = max(1, min(head_n, rem - 1))
                tail_n = max(1, rem - head_n)
                middle_count = max(0, len(lines) - head_n - tail_n - len(retained_errors))
                lines = (
                    lines[:head_n]
                    + [f"[... {middle_count} non-error lines omitted; {len(retained_errors)} key error lines retained ...]"]
                    + retained_errors
                    + ["[... end of retained error lines ...]"]
                    + lines[-tail_n:]
                )
            else:
                omitted = max(1, len(lines) - head_n - tail_n)
                lines = lines[:head_n] + [f"[... {omitted} lines omitted ...]"] + lines[-tail_n:]
        truncated = True

    text = "\n".join(lines).strip()
    secrets_redacted = 0
    if redact_secrets and text:
        text, secrets_redacted = redact_secrets_text(text)

    if len(text) > max_chars:
        char_budget = max(1, max_chars)
        if char_budget < 80:
            text = text[:char_budget]
        else:
            avail_c = max(2, char_budget - 40)
            head_c = max(1, avail_c // 3)
            tail_c = max(1, avail_c - head_c)
            if head_c + tail_c < len(text):
                omitted_c = len(text) - head_c - tail_c
                text = f"{text[:head_c]}\n[... {omitted_c} chars omitted ...]\n{text[-tail_c:]}"
            else:
                text = text[:char_budget]
        truncated = True

    trimmed_chars = len(text)
    saved_pct = (
        round(max(0.0, (raw_chars - trimmed_chars) / raw_chars) * 100.0, 1)
        if raw_chars > 0
        else 0.0
    )
    return TrimResult(
        text=text,
        raw_chars=raw_chars,
        trimmed_chars=trimmed_chars,
        saved_pct=saved_pct,
        truncated=truncated,
        traceback_trimmed=tb_trimmed,
        secrets_redacted=secrets_redacted,
        detected_mode=detected,
    )


def compact_job_summary(summary: dict[str, Any]) -> str:
    """Serialize a job summary dict into minimal-whitespace JSON for Tier 1."""
    return json.dumps(summary, ensure_ascii=False, separators=(",", ":"))
