"""Domain-specific output compression profiles (12 dev & DevOps tools)."""

from __future__ import annotations

from collections import OrderedDict
from typing import Any

from core._trimmers.rules import (
    _CARGO_NOISE_RE,
    _DOCKER_NOISE_RE,
    _GIT_NOISE_RE,
    _GO_RUST_PANIC_RE,
    _GRADLE_NOISE_RE,
    _JEST_NOISE_RE,
    _JS_FRAME_RE,
    _JS_NODE_MODULES_RE,
    _KUBECTL_NOISE_KEY_RE,
    _LINTER_PY_RE,
    _LINTER_TS_RE,
    _NPM_NOISE_RE,
    _PYTEST_PASSED_LINE_RE,
    _TERRAFORM_NOISE_RE,
    HIGH_SIGNAL_ERROR_RE,
)


def _compress_git_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Strip git hint boilerplate, transfer progress, and long unchanged diff context."""
    out: list[str] = []
    omitted = 0
    in_diff = False
    unchanged_run = 0
    for ln in lines:
        if _GIT_NOISE_RE.match(ln):
            omitted += 1
            continue
        if ln.startswith("diff --git "):
            in_diff = True
            unchanged_run = 0
            out.append(ln)
            continue
        if in_diff and ln.startswith(" ") and not ln.startswith((" +", " -")):
            unchanged_run += 1
            if unchanged_run > 2:
                omitted += 1
                continue
        else:
            unchanged_run = 0
        out.append(ln)
    if omitted > 0:
        out.append(f"[... {omitted} verbose git lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_docker_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop repetitive Docker layer download/checksum progress while keeping errors and final IDs."""
    out: list[str] = []
    omitted = 0
    for ln in lines:
        if _DOCKER_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.insert(min(2, len(out)), f"[... {omitted} Docker progress lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_npm_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop npm notice/http/progress noise and collapse duplicate npm warnings."""
    out: list[str] = []
    seen_warns: set[str] = set()
    omitted = 0
    for ln in lines:
        if _NPM_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        low = ln.lower()
        if low.startswith("npm warn"):
            if low in seen_warns:
                omitted += 1
                continue
            seen_warns.add(low)
        out.append(ln)
    if omitted > 0:
        out.append(f"[... {omitted} verbose npm lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_cargo_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Collapse repetitive Cargo Compiling/Downloading lines while keeping errors, warnings & summary."""
    out: list[str] = []
    omitted = 0
    for ln in lines:
        if _CARGO_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.insert(0, f"[... {omitted} Cargo build/download lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_gradle_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop UP-TO-DATE Gradle tasks and Maven download spam while preserving failures and summaries."""
    out: list[str] = []
    omitted = 0
    for ln in lines:
        if _GRADLE_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.insert(0, f"[... {omitted} Gradle/Maven progress lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_jest_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop passing Jest/Vitest files & checkmarks while preserving FAIL blocks and summaries."""
    out: list[str] = []
    omitted = 0
    for ln in lines:
        if _JEST_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.insert(0, f"[... {omitted} passing Jest/Vitest lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_terraform_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop Terraform state-refresh noise while keeping Plan/Apply summaries, +/-/~ changes and errors."""
    out: list[str] = []
    omitted = 0
    for ln in lines:
        if _TERRAFORM_NOISE_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.insert(0, f"[... {omitted} Terraform refresh lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_kubectl_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Strip noisy Kubernetes managedFields/uid/resourceVersion metadata while keeping status & errors."""
    out: list[str] = []
    omitted = 0
    in_managed_fields = False
    mf_indent = 0
    for ln in lines:
        stripped = ln.lstrip()
        indent = len(ln) - len(stripped)
        if stripped.startswith("managedFields:"):
            in_managed_fields = True
            mf_indent = indent
            omitted += 1
            continue
        if in_managed_fields:
            if stripped and indent <= mf_indent:
                in_managed_fields = False
            else:
                omitted += 1
                continue
        if _KUBECTL_NOISE_KEY_RE.match(ln) and not HIGH_SIGNAL_ERROR_RE.search(ln):
            omitted += 1
            continue
        out.append(ln)
    if omitted > 0:
        out.append(f"[... {omitted} Kubernetes metadata lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_pytest_lines(lines: list[str]) -> tuple[list[str], bool]:
    """Drop verbose PASSED test lines while preserving failures, assertions, and summary."""
    out: list[str] = []
    passed_omitted = 0
    for ln in lines:
        if _PYTEST_PASSED_LINE_RE.match(ln):
            passed_omitted += 1
            continue
        out.append(ln)
    if passed_omitted > 0:
        insert_idx = min(3, len(out))
        out.insert(insert_idx, f"[... {passed_omitted} PASSED pytest lines omitted by VieForge ...]")
        return out, True
    return lines, False


def _compress_linter_lines(lines: list[str], *, max_samples_per_code: int = 4) -> tuple[list[str], bool]:
    """Group repetitive ruff/mypy/flake8/tsc diagnostics by error code."""
    grouped: OrderedDict[str, dict[str, Any]] = OrderedDict()
    passthrough: list[str] = []
    matched_total = 0

    for ln in lines:
        m_py = _LINTER_PY_RE.match(ln)
        m_ts = _LINTER_TS_RE.match(ln) if m_py is None else None
        if m_py is not None:
            code = m_py.group("code") or m_py.group("code2") or m_py.group("sev") or "LINT"
            msg = (m_py.group("msg") or m_py.group("msg2") or "").strip()
            loc = f"{m_py.group('file')}:{m_py.group('line')}"
        elif m_ts is not None:
            code = m_ts.group("code")
            msg = m_ts.group("msg").strip()
            loc = f"{m_ts.group('file')}:{m_ts.group('line')}"
        else:
            passthrough.append(ln)
            continue

        matched_total += 1
        bucket = grouped.setdefault(code, {"msg": msg, "locs": [], "count": 0})
        bucket["count"] += 1
        if len(bucket["locs"]) < max_samples_per_code:
            bucket["locs"].append(loc)

    if matched_total < 8 or matched_total <= len(grouped) + 2:
        return lines, False

    summary_lines: list[str] = [
        f"[VieForge linter summary: {matched_total} diagnostics grouped into {len(grouped)} codes]"
    ]
    for code, info in grouped.items():
        sample_locs = ", ".join(info["locs"])
        extra = info["count"] - len(info["locs"])
        suffix = f" (+{extra} more)" if extra > 0 else ""
        summary_lines.append(f"  {code} ({info['count']}x): {info['msg']} -> {sample_locs}{suffix}")

    for extra_ln in passthrough:
        if extra_ln.strip():
            summary_lines.append(extra_ln)
    return summary_lines, True


def _compress_js_stack(lines: list[str]) -> tuple[list[str], bool]:
    """Collapse repetitive node_modules / internal JS frames while keeping user frames."""
    out: list[str] = []
    skipped_vendor = 0
    changed = False
    for ln in lines:
        if _JS_FRAME_RE.match(ln) and _JS_NODE_MODULES_RE.search(ln):
            skipped_vendor += 1
            changed = True
            continue
        if skipped_vendor > 0:
            out.append(f"    [... {skipped_vendor} node_modules/internal frames collapsed ...]")
            skipped_vendor = 0
        out.append(ln)
    if skipped_vendor > 0:
        out.append(f"    [... {skipped_vendor} node_modules/internal frames collapsed ...]")
    return out, changed


def _compress_go_rust_stack(lines: list[str], max_stack_lines: int) -> tuple[list[str], bool]:
    """Keep panic header and top user frames; cap long Go/Rust runtime dumps."""
    panic_idx = -1
    for idx, ln in enumerate(lines):
        if _GO_RUST_PANIC_RE.search(ln):
            panic_idx = idx
            break
    if panic_idx < 0:
        return lines, False
    tail = lines[panic_idx:]
    if len(tail) <= max_stack_lines:
        return lines, False
    head_keep = max(4, max_stack_lines // 2)
    tail_keep = max(3, max_stack_lines - head_keep - 1)
    omitted = len(tail) - head_keep - tail_keep
    capped = (
        tail[:head_keep]
        + [f"  [... {omitted} Go/Rust stack frames trimmed by VieForge ...]"]
        + tail[-tail_keep:]
    )
    return lines[:panic_idx] + capped, True


def _cap_tracebacks(lines: list[str], max_tb_lines: int) -> tuple[list[str], bool]:
    """If a Python traceback is present, cap its body to the last `max_tb_lines` lines."""
    tb_indices = [
        idx for idx, ln in enumerate(lines) if ln.startswith("Traceback (most recent call last):")
    ]
    if not tb_indices:
        return lines, False

    last_tb_start = tb_indices[-1]
    prefix = lines[:last_tb_start]
    tb_block = lines[last_tb_start:]
    if len(tb_block) <= max_tb_lines:
        return lines, False

    omitted = len(tb_block) - max_tb_lines
    capped = [
        tb_block[0],
        f"  [... {omitted} traceback lines trimmed by TierForge ...]",
        *tb_block[-(max_tb_lines - 1) :],
    ]
    return prefix + capped, True
