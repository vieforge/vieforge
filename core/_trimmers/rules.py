"""Compiled regex patterns, secret redaction, CJK bleed check & log mode detection."""

from __future__ import annotations

import re
from typing import Any

ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]")
PROGRESS_BAR_RE = re.compile(
    r"^\s*(\d{1,3}%\|.*\|.*|[\[\(]?[=#\-\u2588\u2591\u2592\u2593]{4,}[\]\)]?.*\d+%.*|"
    r"(downloading|extracting|loading)\s+.*\d{1,3}%\s*)$",
    re.IGNORECASE,
)

# High-signal error patterns preserved even when middle lines are truncated
HIGH_SIGNAL_ERROR_RE = re.compile(
    r"(?:^|\b)(?:ERROR|FAILED|FATAL|CRITICAL|Traceback|AssertionError|SyntaxError|"
    r"TypeError|ValueError|RuntimeError|ModuleNotFoundError|ImportError|KeyError|"
    r"ReferenceError|RangeError|panic:|UnhandledPromiseRejection|ECONNREFUSED|"
    r"exit code [1-9]|TS\d{4}:|error\[E\d{4}\]|thread .* panicked)",
    re.IGNORECASE,
)

# Tool-specific detection and parsing regexes
_PYTEST_MARKER_RE = re.compile(
    r"(?:={3,}\s*(?:test session starts|FAILURES|ERRORS|short test summary info)\s*={3,}|"
    r"^\s*(?:PASSED|FAILED|ERROR)\s+\S+::\S+)",
    re.IGNORECASE,
)
_PYTEST_PASSED_LINE_RE = re.compile(
    r"^\s*(?:PASSED\s+\S+|\S+::\S+\s+PASSED(?:\s+\[\s*\d+%\])?)\s*$"
)
_LINTER_PY_RE = re.compile(
    r"^(?P<file>[^:\s][^:]*?):(?P<line>\d+)(?::(?P<col>\d+))?:\s*"
    r"(?:(?P<code>[A-Z]{1,4}\d{2,5})\s+(?P<msg>.+)|(?P<sev>error|warning|note):\s*(?P<msg2>.+?)(?:\s+\[(?P<code2>[^\]]+)\])?)$"
)
_LINTER_TS_RE = re.compile(
    r"^(?P<file>.+?)\((?P<line>\d+),(?P<col>\d+)\):\s*(?P<sev>error|warning)\s+(?P<code>TS\d+):\s*(?P<msg>.+)$"
)
_JS_FRAME_RE = re.compile(r"^\s+at\s+.+:\d+:\d+\)?\s*$")
_JS_NODE_MODULES_RE = re.compile(r"(?:node_modules[/\\]|node:internal/|internal/modules/)")
_GO_RUST_PANIC_RE = re.compile(r"(?:^panic:|^\s*goroutine\s+\d+\s+\[|^thread\s+'.+'\s+panicked\s+at)")
_GIT_MARKER_RE = re.compile(
    r"^(?:On branch |diff --git |@@ -\d+|Changes not staged for commit:|Changes to be committed:|Untracked files:)"
)
_GIT_NOISE_RE = re.compile(
    r'^\s*\(use "git [^"]+"[^)]*\)\s*$|^(?:Counting objects:|Compressing objects:|Writing objects:|'
    r"Delta compression using|Enumerating objects:|Total \d+ \(delta \d+\)|remote: Counting|remote: Compressing)"
)
_DOCKER_MARKER_RE = re.compile(
    r"^(?:#\d+\s+\[|Step \d+/\d+\s*:|[0-9a-f]{12}:\s+(?:Pulling|Waiting|Downloading|Extracting|Pull complete))"
)
_DOCKER_NOISE_RE = re.compile(
    r"^(?:[0-9a-f]{12}:\s+(?:Pulling fs layer|Waiting|Downloading|Extracting|Verifying Checksum|Download complete|Already exists)|"
    r"#\d+\s+(?:sha256:|transferring |load metadata|DONE \d+\.\d+s\s*$))"
)
_NPM_MARKER_RE = re.compile(r"^(?:npm\s+(?:warn|WARN|notice|error|ERR!)|added \d+ packages|up to date, audited)")
_NPM_NOISE_RE = re.compile(r"^(?:npm\s+(?:notice|http fetch|timing)|(?:idealTree|reify):)")
_CARGO_MARKER_RE = re.compile(r"^\s*(?:Compiling|Downloading|Downloaded|Fresh|Checking|Finished)\s+\S+\s+v?\d")
_CARGO_NOISE_RE = re.compile(r"^\s*(?:Compiling|Downloading|Downloaded|Fresh|Updating crates\.io index|Locking)\s+")
_GRADLE_MARKER_RE = re.compile(
    r"^(?:> Task :\S+|BUILD (?:SUCCESSFUL|FAILED) in |\[INFO\] (?:Building |Downloading from |--- ))"
)
_GRADLE_NOISE_RE = re.compile(
    r"^(?:> Task :\S+\s+(?:UP-TO-DATE|FROM-CACHE|NO-SOURCE)\s*$|\[INFO\] (?:Downloading from |Downloaded from |--- |Building ))"
)
_JEST_MARKER_RE = re.compile(
    r"^(?:\s*(?:PASS|FAIL)\s+\S+\.(?:[jt]sx?|mjs|cjs)|\s*Test Files\s+\d+|\s*Test Suites:\s+)"
)
_JEST_NOISE_RE = re.compile(r"^\s*(?:PASS\s+\S+|[\u2713\u2714]\s+.+\(\d+\s*m?s\)\s*$)")
_TERRAFORM_MARKER_RE = re.compile(
    r"^(?:Terraform (?:used the selected|will perform)|Plan: \d+ to add,|Apply complete!|\s*Refreshing state\.\.\.)"
)
_TERRAFORM_NOISE_RE = re.compile(
    r"^(?:\S+:\s+(?:Refreshing state\.\.\.|Reading\.\.\.|Read complete after)|No changes\.)"
)
_KUBECTL_MARKER_RE = re.compile(
    r"^(?:apiVersion:\s+\S+|Name:\s+\S+|Namespace:\s+\S+|NAME\s+READY\s+STATUS\s+RESTARTS)"
)
_KUBECTL_NOISE_KEY_RE = re.compile(
    r"^\s*(?:managedFields:|f:[A-Za-z0-9_.\-]+:|selfLink:|uid:\s+[0-9a-f\-]{36}|resourceVersion:\s+)"
)
_CJK_HAN_RE = re.compile(r"[\u4e00-\u9fff]+")
_JP_KANA_RE = re.compile(r"[\u3040-\u30ff]")

# Clean-room secret redaction patterns (prevents accidental credential leaks to Cloud Agents)
_SECRET_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (
        re.compile(
            r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----[\s\S]*?-----END [A-Z0-9 ]*PRIVATE KEY-----"
        ),
        "[REDACTED_PRIVATE_KEY]",
    ),
    (re.compile(r"\b(?:sk-(?:proj-|ant-)?[A-Za-z0-9_-]{16,})\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\b(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}\b"), "[REDACTED_STRIPE_KEY]"),
    (re.compile(r"\bpypi-[A-Za-z0-9_-]{16,}\b"), "[REDACTED_PYPI_TOKEN]"),
    (re.compile(r"\bhf_[A-Za-z0-9]{20,}\b"), "[REDACTED_HF_TOKEN]"),
    (re.compile(r"\bglpat-[A-Za-z0-9_-]{20,}\b"), "[REDACTED_GITLAB_TOKEN]"),
    (re.compile(r"\b(?:(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{25,}\b"), "[REDACTED_GOOGLE_KEY]"),
    (re.compile(r"\b(?:AKIA|ASIA)[0-9A-Z]{16}\b"), "[REDACTED_AWS_KEY]"),
    (re.compile(r"\bxox[baprs]-[0-9A-Za-z-]{10,}\b"), "[REDACTED_SLACK_TOKEN]"),
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9\-._~+/=]{16,}"), r"\1[REDACTED]"),
    (re.compile(r"(?i)(Authorization\s*:\s*Basic\s+)[A-Za-z0-9\-._~+/=]{8,}"), r"\1[REDACTED]"),
    (
        re.compile(
            r"(?i)\b((?:https?|s?ftp|ssh|mssql|postgres(?:ql)?|mysql|rediss?|mongodb(?:\+srv)?|amqps?)://[^/\s:@]*:)([^/\s]+)(@)"
        ),
        r"\1[REDACTED]\3",
    ),
    (
        re.compile(
            r"""(?i)("(?:[A-Z0-9_-]{0,40}(?:api[_-]?key|secret(?:[_-]?key|[_-]?access[_-]?key)?|private[_-]?key|password|passwd)|(?:[A-Z0-9_-]{1,40}[_-])?(?:pass|token))"\s*:\s*)" """.rstrip()
            + r"""(?!\[REDACTED|your_|example|placeholder|ollama\b|none"|null"|true"|false")((?:\\.|[^"\\\r\n]){6,})" """.rstrip()
        ),
        r'\1"[REDACTED]"',
    ),
    (
        re.compile(
            r"""(?i)('(?:[A-Z0-9_-]{0,40}(?:api[_-]?key|secret(?:[_-]?key|[_-]?access[_-]?key)?|private[_-]?key|password|passwd)|(?:[A-Z0-9_-]{1,40}[_-])?(?:pass|token))'\s*:\s*)'"""
            r"""(?!\[REDACTED|your_|example|placeholder|ollama\b|none'|null'|true'|false')((?:\\.|[^'\\\r\n]){6,})'"""
        ),
        r"\1'[REDACTED]'",
    ),
    (
        re.compile(
            r"""(?i)(\b(?:[A-Z0-9_-]{0,40}(?:API[-_]?KEY|SECRET(?:[-_]?KEY|[-_]?ACCESS[-_]?KEY)?|PRIVATE[-_]?KEY|PASSWORD|PASSWD)|(?:[A-Z0-9_-]{1,40}[-_])?(?:PASS|TOKEN))\b\s*[:=]\s*)" """.rstrip()
            + r"""(?!\[REDACTED|your_|example|placeholder|ollama\b)((?:\\.|[^"\\\r\n]){6,})" """.rstrip()
        ),
        r'\1"[REDACTED]"',
    ),
    (
        re.compile(
            r"""(?i)(\b(?:[A-Z0-9_-]{0,40}(?:API[-_]?KEY|SECRET(?:[-_]?KEY|[-_]?ACCESS[-_]?KEY)?|PRIVATE[-_]?KEY|PASSWORD|PASSWD)|(?:[A-Z0-9_-]{1,40}[-_])?(?:PASS|TOKEN))\b\s*[:=]\s*)'"""
            r"""(?!\[REDACTED|your_|example|placeholder|ollama\b)((?:\\.|[^'\\\r\n]){6,})'"""
        ),
        r"\1'[REDACTED]'",
    ),
    (
        re.compile(
            r"(?i)(\b(?:[A-Z0-9_-]{0,40}(?:API[-_]?KEY|SECRET(?:[-_]?KEY|[-_]?ACCESS[-_]?KEY)?|PRIVATE[-_]?KEY|PASSWORD|PASSWD)|(?:[A-Z0-9_-]{1,40}[-_])?(?:PASS|TOKEN))\b\s*[:=]\s*)"
            r"(?!\[REDACTED|your_|example|placeholder|ollama\b|none\b|null\b|true\b|false\b)[^\s\"',;}\])]{6,}"
        ),
        r"\1[REDACTED]",
    ),
)


def redact_secrets_text(text: str) -> tuple[str, int]:
    """Redact common API keys, Bearer tokens, and secret env assignments in log text."""
    redacted = text
    total = 0
    for pattern, repl in _SECRET_PATTERNS:
        redacted, count = pattern.subn(repl, redacted)
        total += count
    return redacted, total


def detect_cjk_bleed(text: str, *, allow_japanese: bool = True) -> dict[str, Any]:
    """Detect unintended Chinese/CJK Han characters leaking into Vietnamese/English text."""
    if not text:
        return {"has_bleed": False, "cjk_count": 0, "is_japanese": False, "samples": [], "line_numbers": []}

    has_kana = bool(_JP_KANA_RE.search(text))
    if allow_japanese and has_kana:
        return {"has_bleed": False, "cjk_count": 0, "is_japanese": True, "samples": [], "line_numbers": []}

    samples: list[str] = []
    line_numbers: list[int] = []
    total_chars = 0
    for lineno, ln in enumerate(text.splitlines(), start=1):
        hits = _CJK_HAN_RE.findall(ln)
        if not hits:
            continue
        if len(line_numbers) < 10:
            line_numbers.append(lineno)
        for token in hits:
            total_chars += len(token)
            if len(samples) < 5 and token not in samples:
                samples.append(token)

    return {
        "has_bleed": total_chars > 0,
        "cjk_count": total_chars,
        "is_japanese": False,
        "samples": samples,
        "line_numbers": line_numbers,
    }


def _strip_ansi_and_cr(raw: str) -> list[str]:
    cleaned = ANSI_RE.sub("", raw)
    lines: list[str] = []
    for raw_line in cleaned.splitlines():
        if "\r" in raw_line:
            parts = [p for p in raw_line.split("\r") if p.strip()]
            raw_line = parts[-1] if parts else ""
        lines.append(raw_line.rstrip())
    return lines


def _dedupe_consecutive(lines: list[str]) -> list[str]:
    if not lines:
        return []
    out: list[str] = []
    prev = lines[0]
    count = 1
    for line in lines[1:]:
        if line == prev:
            count += 1
        else:
            out.append(f"{prev} (repeated {count}x)" if count > 2 else prev)
            if count == 2:
                out.append(prev)
            prev = line
            count = 1
    out.append(f"{prev} (repeated {count}x)" if count > 2 else prev)
    if count == 2:
        out.append(prev)
    return out


def detect_log_mode(lines: list[str]) -> str:
    """Fast O(sample) classifier for common developer tool outputs."""
    if not lines:
        return "generic"
    sample = lines[:80] + (lines[-40:] if len(lines) > 80 else [])
    pytest_hits = linter_hits = js_hits = go_rust_hits = 0
    git_hits = docker_hits = npm_hits = cargo_hits = 0
    gradle_hits = jest_hits = terraform_hits = kubectl_hits = 0
    for ln in sample:
        if _PYTEST_MARKER_RE.search(ln) or _PYTEST_PASSED_LINE_RE.match(ln):
            pytest_hits += 1
        if _LINTER_PY_RE.match(ln) or _LINTER_TS_RE.match(ln):
            linter_hits += 1
        if _JS_FRAME_RE.match(ln):
            js_hits += 1
        if _GO_RUST_PANIC_RE.search(ln):
            go_rust_hits += 1
        if _GIT_MARKER_RE.match(ln):
            git_hits += 1
        if _DOCKER_MARKER_RE.match(ln):
            docker_hits += 1
        if _NPM_MARKER_RE.match(ln):
            npm_hits += 1
        if _CARGO_MARKER_RE.match(ln):
            cargo_hits += 1
        if _GRADLE_MARKER_RE.match(ln):
            gradle_hits += 1
        if _JEST_MARKER_RE.match(ln):
            jest_hits += 1
        if _TERRAFORM_MARKER_RE.match(ln):
            terraform_hits += 1
        if _KUBECTL_MARKER_RE.match(ln):
            kubectl_hits += 1

    if pytest_hits >= 2:
        return "pytest"
    if linter_hits >= 4:
        return "linter"
    if jest_hits >= 2:
        return "jest"
    if js_hits >= 2:
        return "js_stack"
    if go_rust_hits >= 1:
        return "go_rust"
    if git_hits >= 1:
        return "git"
    if docker_hits >= 2:
        return "docker"
    if cargo_hits >= 2:
        return "cargo"
    if gradle_hits >= 2:
        return "gradle"
    if terraform_hits >= 1:
        return "terraform"
    if kubectl_hits >= 2:
        return "kubectl"
    if npm_hits >= 2:
        return "npm"
    return "generic"
