"""Tests for v0.7.0 features: Local Multi-Agent Log Scanner, Prompt Cache Health,
RTK-style CLI Output Compression (`git`/`docker`/`npm`/`cargo`), `vieforge wrap`,
and Ollama 4K context-length preflight check."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest

from core.agent_log_scanner import scan_local_agent_usage
from core.output_trimmer import trim_output
from scripts.preflight_check import _check_ollama_context_length
from scripts.wrap_cmd import infer_mode_from_cmd
from scripts.wrap_cmd import main as wrap_main


def test_agent_log_scanner_multi_agent_dedupe_windows_and_privacy(tmp_path: Path) -> None:
    now = time.time()
    home = tmp_path / "home"
    proj = tmp_path / "proj"

    # 1. Claude Code JSONL (with streaming duplicate requestId + secret text that must NEVER appear in output)
    claude_dir = home / ".claude" / "projects" / "demo"
    claude_dir.mkdir(parents=True)
    claude_rows = [
        json.dumps(
            {
                "timestamp": now - 600,
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-sonnet-4",
                    "content": "TOP_SECRET_USER_PROMPT_NEVER_EXPORT",
                    "usage": {
                        "input_tokens": 200,
                        "output_tokens": 50,
                        "cache_read_input_tokens": 8000,
                        "cache_creation_input_tokens": 500,
                    },
                },
            }
        ),
        # Final streaming chunk for same requestId with larger output_tokens -> replaces partial chunk
        json.dumps(
            {
                "timestamp": now - 595,
                "requestId": "req_1",
                "message": {
                    "id": "msg_1",
                    "model": "claude-sonnet-4",
                    "usage": {
                        "input_tokens": 200,
                        "output_tokens": 300,
                        "cache_read_input_tokens": 8000,
                        "cache_creation_input_tokens": 500,
                    },
                },
            }
        ),
        # Older event (10 days ago -> outside 7d, inside 30d)
        json.dumps(
            {
                "timestamp": now - 10 * 86400,
                "message": {
                    "model": "claude-opus-4",
                    "usage": {
                        "input_tokens": 1000,
                        "output_tokens": 400,
                        "cache_read_input_tokens": 2000,
                        "cache_creation_input_tokens": 0,
                    },
                },
            }
        ),
        "{corrupt json line ignored safely",
    ]
    (claude_dir / "session1.jsonl").write_text("\n".join(claude_rows) + "\n", encoding="utf-8")

    # 2. Codex CLI JSONL (cached_input_tokens is subset of input_tokens)
    codex_dir = home / ".codex" / "sessions"
    codex_dir.mkdir(parents=True)
    (codex_dir / "rollout.jsonl").write_text(
        json.dumps(
            {
                "timestamp": now - 1200,
                "payload": {
                    "model": "gpt-5-codex",
                    "info": {
                        "last_token_usage": {
                            "input_tokens": 5000,
                            "cached_input_tokens": 4000,
                            "output_tokens": 250,
                            "reasoning_output_tokens": 150,
                        }
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )

    # 3. OpenCode JSON
    oc_dir = home / ".local" / "share" / "opencode" / "storage" / "msg"
    oc_dir.mkdir(parents=True)
    (oc_dir / "m1.json").write_text(
        json.dumps(
            {
                "modelID": "gemini-2.5-pro",
                "time": {"created": int((now - 1800) * 1000)},
                "tokens": {"input": 300, "output": 100, "cache": {"read": 1500, "write": 200}},
            }
        ),
        encoding="utf-8",
    )

    # 4. VieForge local traces
    vf_data = proj / "data"
    vf_data.mkdir(parents=True)
    (vf_data / "genai_traces.jsonl").write_text(
        json.dumps(
            {
                "timestamp": now - 300,
                "model": "qwen2.5:7b",
                "input_tokens": 600,
                "output_tokens": 120,
                "cache_hit": True,
                "cost_usd": 0.0,
            }
        )
        + "\n",
        encoding="utf-8",
    )

    rep = scan_local_agent_usage(project_dir=proj, home_dir=home, now_ts=now)
    serialized = json.dumps(rep)
    assert "TOP_SECRET_USER_PROMPT_NEVER_EXPORT" not in serialized
    assert rep["privacy_mode"] == "local_readonly_counts_only"
    assert rep["scope_mode"] == "MULTI_AGENT_LOCAL"
    assert set(rep["external_agents_detected"]) == {"claude_code", "codex", "opencode"}

    w5 = rep["windows"]["5h"]
    assert w5["events_count"] == 4  # deduped req_1 + codex + opencode + vieforge_local
    assert w5["cache_read_tokens"] == 8000 + 4000 + 1500 + 600
    assert w5["cache_health"] == "WARM"
    assert w5["cache_hit_ratio_pct"] > 80.0
    assert w5["cache_saved_usd"] > 0.0
    assert w5["estimated_usd"] > 0.0

    w30 = rep["windows"]["30d"]
    assert w30["events_count"] == 5  # includes 10-day-old opus event
    assert w30["total_tokens"] > w5["total_tokens"]


def test_agent_log_scanner_detects_cache_thrashing_and_empty_state(tmp_path: Path) -> None:
    now = time.time()
    empty_rep = scan_local_agent_usage(project_dir=tmp_path, home_dir=tmp_path / "no_home", now_ts=now)
    assert empty_rep["scope_mode"] == "VIEFORGE_ONLY"
    assert empty_rep["windows"]["all"]["cache_health"] == "NO_DATA"

    # Simulate cache thrashing (heavy cache writes with minimal cache reads)
    claude_dir = tmp_path / "thrash_home" / ".claude" / "projects" / "p"
    claude_dir.mkdir(parents=True)
    (claude_dir / "thrash.jsonl").write_text(
        json.dumps(
            {
                "timestamp": now - 60,
                "message": {
                    "model": "claude-opus-4",
                    "usage": {
                        "input_tokens": 500,
                        "output_tokens": 100,
                        "cache_read_input_tokens": 1000,
                        "cache_creation_input_tokens": 12000,
                    },
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    thrash_rep = scan_local_agent_usage(home_dir=tmp_path / "thrash_home", now_ts=now)
    assert thrash_rep["windows"]["5h"]["cache_health"] == "THRASHING"


def test_output_trimmer_git_docker_npm_and_cargo_modes() -> None:
    git_log = "\n".join(
        [
            "On branch main",
            "Changes not staged for commit:",
            '  (use "git add <file>..." to update what will be committed)',
            '  (use "git restore <file>..." to discard changes in working directory)',
            "\tmodified:   core/app.py",
            "diff --git a/core/app.py b/core/app.py",
            "@@ -1,10 +1,10 @@",
            " ctx1",
            " ctx2",
            " ctx3",
            " ctx4",
            " ctx5",
            "-old_line",
            "+new_line",
            "Counting objects: 100% (10/10), done.",
            "Compressing objects: 100% (8/8), done.",
        ]
    )
    res_git = trim_output(git_log, mode="auto")
    assert res_git.detected_mode == "git"
    assert "use \"git add" not in res_git.text
    assert "+new_line" in res_git.text and "-old_line" in res_git.text
    assert res_git.saved_pct > 25.0

    docker_log = "\n".join(
        [
            "#1 [internal] load build definition from Dockerfile",
            "#1 sha256:abcdef1234567890",
            "#1 transferring dockerfile: 320B done",
            "a1b2c3d4e5f6: Pulling fs layer",
            "a1b2c3d4e5f6: Waiting",
            "a1b2c3d4e5f6: Downloading 45%",
            "a1b2c3d4e5f6: Verifying Checksum",
            "a1b2c3d4e5f6: Download complete",
            "a1b2c3d4e5f6: Extracting 90%",
            "a1b2c3d4e5f6: Pull complete",
            "#5 [2/2] RUN pytest",
            "ERROR: build failed on step 5",
        ]
    )
    res_docker = trim_output(docker_log, mode="auto")
    assert res_docker.detected_mode == "docker"
    assert "ERROR: build failed on step 5" in res_docker.text
    assert "Pulling fs layer" not in res_docker.text

    npm_log = "\n".join(
        [
            "npm notice New major version of npm available",
            "npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported",
            "npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported",
            "npm warn deprecated glob@7.2.3: Glob versions prior to v9 are no longer supported",
            "idealTree:demo: sill idealTree buildDeps",
            "reify:lodash: timing reifyNode Completed in 12ms",
            "npm ERR! code ERESOLVE",
            "added 124 packages in 4s",
        ]
    )
    res_npm = trim_output(npm_log, mode="auto")
    assert res_npm.detected_mode == "npm"
    assert "npm ERR! code ERESOLVE" in res_npm.text
    assert "idealTree:" not in res_npm.text

    cargo_log = "\n".join(
        [f"   Compiling crate_{i} v0.1.{i}" for i in range(40)]
        + [
            "error[E0308]: mismatched types",
            "   Finished `dev` profile [unoptimized + debuginfo] target(s) in 4.12s",
        ]
    )
    res_cargo = trim_output(cargo_log, mode="auto")
    assert res_cargo.detected_mode == "cargo"
    assert "error[E0308]: mismatched types" in res_cargo.text
    assert "Compiling crate_15" not in res_cargo.text
    assert res_cargo.saved_pct > 70.0


def test_vieforge_wrap_cli_preserves_exit_code_compresses_and_redacts(capsys: pytest.CaptureFixture[str]) -> None:
    assert infer_mode_from_cmd(["git", "status"]) == "git"
    assert infer_mode_from_cmd(["docker", "build", "."]) == "docker"
    assert infer_mode_from_cmd(["npm", "test"]) == "npm"
    assert infer_mode_from_cmd(["cargo", "test"]) == "cargo"
    assert infer_mode_from_cmd([sys.executable, "-m", "pytest"]) == "pytest"

    assert wrap_main(["--install-hint"]) == 0
    hint_out = capsys.readouterr().out
    assert "vieforge wrap --" in hint_out

    # Compresses noisy cargo output, redacts secret key, and preserves exact exit code 3
    py_code = (
        "import sys; "
        "print('\\n'.join(f'   Compiling dep_{i} v1.0.0' for i in range(40))); "
        "print('TOKEN=sk-proj-1234567890abcdefghij'); "
        "print('error[E0425]: cannot find value'); "
        "sys.exit(3)"
    )
    rc = wrap_main(["--mode", "cargo", "--", sys.executable, "-c", py_code])
    captured = capsys.readouterr()
    assert rc == 3
    assert "error[E0425]" in captured.out
    assert "sk-proj-1234567890abcdefghij" not in captured.out
    assert "[REDACTED_API_KEY]" in captured.out
    assert "[vieforge wrap | mode=cargo |" in captured.err

    # Missing executable returns standard 127
    rc_missing = wrap_main(["--", "nonexistent_vieforge_binary_xyz_999"])
    assert rc_missing == 127


def test_preflight_ollama_context_length_warning_and_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("OLLAMA_CONTEXT_LENGTH", raising=False)
    warn_8g = _check_ollama_context_length({"gpus": [{"total_vram_mb": 8192}]})
    assert warn_8g["status"] == "WARN"
    assert warn_8g["effective_est"] == 4096
    assert warn_8g["recommended"] == 32768

    warn_24g = _check_ollama_context_length({"gpus": [{"total_vram_mb": 24576}]})
    assert warn_24g["recommended"] == 65536

    warn_cpu = _check_ollama_context_length({"gpus": []})
    assert warn_cpu["recommended"] == 16384

    monkeypatch.setenv("OLLAMA_CONTEXT_LENGTH", "32768")
    ok_ctx = _check_ollama_context_length({"gpus": [{"total_vram_mb": 8192}]})
    assert ok_ctx["status"] == "OK"
    assert ok_ctx["configured"] == 32768


def test_agent_log_scanner_exact_pricing_timestamp_and_qa_logger_compat(tmp_path: Path) -> None:
    from core.agent_log_scanner import (
        UsageEvent,
        _estimate_event_usd,
        _parse_timestamp,
        _rate_for_model,
    )
    from core.qa_logger import emit_genai_span

    # Exact timestamp boundaries (0 / negative / bool / epoch seconds / epoch ms / ISO-8601 / blank)
    assert _parse_timestamp(0, 123.0) == 123.0
    assert _parse_timestamp(-5, 123.0) == 123.0
    assert _parse_timestamp(True, 123.0) == 123.0
    assert _parse_timestamp(10_000_000_000, 123.0) == 10_000_000_000.0
    assert _parse_timestamp(10_000_000_001, 123.0) == pytest.approx(10_000_000.001)
    assert _parse_timestamp("   ", 123.0) == 123.0
    assert _parse_timestamp("2026-12-06T00:00:00Z", 123.0) > 1_700_000_000.0
    assert _parse_timestamp("not-a-date", 123.0) == 123.0

    # Exact model rate & local zero-cost checks
    assert _rate_for_model("") == (0.0, 0.0)
    assert _rate_for_model("qwen2.5:7b") == (0.0, 0.0)
    assert _rate_for_model("claude-sonnet-4") == (3.0, 15.0)
    assert _rate_for_model("unknown-cloud-model") == (3.0, 15.0)

    # Exact USD math kills all arithmetic/sign/boundary mutants in _estimate_event_usd
    ev_sonnet = UsageEvent(
        agent="claude_code",
        timestamp=1000.0,
        model="claude-sonnet-4",
        input_tokens=1_000_000,
        output_tokens=200_000,
        cache_read_tokens=2_000_000,
        cache_write_tokens=400_000,
    )
    actual, saved = _estimate_event_usd(ev_sonnet)
    # in=3.0, out=3.0, cache_read=2*(3*0.1)=0.6, cache_write=0.4*(3*1.25)=1.5 -> total=8.1
    assert actual == pytest.approx(8.1, abs=1e-6)
    # saved = (2.0*0.9 - 0.4*0.25) * 3.0 = 1.7 * 3.0 = 5.1
    assert saved == pytest.approx(5.1, abs=1e-6)

    # cost_usd_override == 0.0 and negative override boundary
    ev_zero = UsageEvent("vieforge_local", 1000.0, "claude-sonnet-4", 500_000, 100_000, cost_usd_override=0.0)
    assert _estimate_event_usd(ev_zero) == (0.0, 0.0)
    ev_neg = UsageEvent("vieforge_local", 1000.0, "claude-sonnet-4", 1_000_000, 0, cost_usd_override=-1.0)
    assert _estimate_event_usd(ev_neg)[0] == pytest.approx(3.0, abs=1e-6)
    ev_local = UsageEvent("vieforge_local", 1000.0, "qwen2.5:7b", 500_000, 100_000)
    assert _estimate_event_usd(ev_local) == (0.0, 0.0)

    # Compatibility with real emit_genai_span (`vieforge.cache_hit` / `vieforge.cost_usd`) & 7d window
    now = time.time()
    proj = tmp_path / "proj_span"
    trace_file = proj / "data" / "genai_traces.jsonl"
    emit_genai_span(
        operation="chat",
        provider="ollama",
        model="qwen2.5:7b",
        input_tokens=800,
        output_tokens=150,
        cost_usd=0.0,
        cache_hit=True,
        trace_path=trace_file,
    )
    # Also write a 3-day-old Claude event (inside 7d, outside 5h) to pin 7d = 7 * 86400
    c_dir = tmp_path / "h7" / ".claude" / "projects" / "d"
    c_dir.mkdir(parents=True)
    (c_dir / "s.jsonl").write_text(
        json.dumps(
            {
                "timestamp": now - 3 * 86400,
                "message": {
                    "model": "claude-sonnet-4",
                    "usage": {"input_tokens": 500, "output_tokens": 100, "cache_read_input_tokens": 100, "cache_creation_input_tokens": 0},
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    rep = scan_local_agent_usage(project_dir=proj, home_dir=tmp_path / "h7", now_ts=now)
    assert rep["windows"]["5h"]["cache_read_tokens"] == 800
    assert rep["windows"]["5h"]["events_count"] == 1
    assert rep["windows"]["7d"]["events_count"] == 2
    assert rep["windows"]["7d"]["cache_health"] == "WARM"


def test_savings_report_measures_cli_wrap_honestly_without_4200_qa_inflation(tmp_path: Path) -> None:
    from scripts.savings_report import collect_project_savings

    proj = tmp_path / "wrap_proj"
    data_dir = proj / "data"
    data_dir.mkdir(parents=True)
    rows = [
        json.dumps(
            {
                "step_name": "cli_wrap_git",
                "passed": True,
                "raw_chars": 2000,
                "saved_chars": 1600,
                "saved_tokens_est": 400,
            }
        )
        for _ in range(5)
    ]
    (data_dir / "step_audit_log.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")
    rep = collect_project_savings([proj])
    tot = rep["totals"]
    assert tot["tier0_qa_runs"] == 0
    assert tot["cli_wrap_runs"] == 5
    assert tot["cli_wrap_saved_tokens"] == 2000
    # Raw baseline is 5 * 500 = 2,500 tokens (NOT 5 * 4,200 = 21,000!)
    assert tot["cloud_only_tokens"] == 2500


def test_saturated_audit_sandbox_bypasses_bool_tokens_and_trimmer_mutants(tmp_path: Path) -> None:
    from core.agent_log_scanner import _safe_int
    from core.output_trimmer import _dedupe_consecutive, detect_cjk_bleed, detect_log_mode
    from core.subprocess_runner import _enforce_sandbox_root

    # 1. Bool is never counted as integer token
    assert _safe_int(True) == 0
    assert _safe_int(False) == 0
    assert _safe_int(42) == 42

    # 2. All newly hardened sandbox escape vectors raise PermissionError
    box = tmp_path / "box"
    box.mkdir()
    escapes = [
        ["tool", "file://localhost/etc/passwd"],
        ["tool", "file://evil-host/share/secret.txt"],
        ["tool", "-o../outside.txt"],
        ["tool", r"%USERPROFILE%\secret.env"],
        ["tool", "$HOME/.ssh/id_rsa"],
        ["tool", r"\\evil-server\share\secret.txt"],
    ]
    for cmd in escapes:
        with pytest.raises(PermissionError, match="Sandbox violation"):
            _enforce_sandbox_root(cmd, cwd=box, sandbox_root=box)
    # Normal short flags without path escape still pass
    _enforce_sandbox_root(["tool", "-v", "-la", "--verbose", "ok.py"], cwd=box, sandbox_root=box)

    # 3. Kill output_trimmer AST mutants (detect_cjk_bleed, _dedupe_consecutive, detect_log_mode thresholds)
    assert detect_cjk_bleed("hello world")["has_bleed"] is False
    jp_text = "こんにちは 世界"
    assert detect_cjk_bleed(jp_text, allow_japanese=True)["has_bleed"] is False
    assert detect_cjk_bleed(jp_text, allow_japanese=False)["has_bleed"] is True

    # >10 lines & >5 unique Han tokens cap checks
    many_cjk = "\n".join([f"line {i} \u4e00\u4e01{chr(0x4e02 + i)}" for i in range(15)])
    bleed_res = detect_cjk_bleed(many_cjk, allow_japanese=False)
    assert bleed_res["has_bleed"] is True
    assert len(bleed_res["line_numbers"]) == 10
    assert len(bleed_res["samples"]) == 5

    # _dedupe_consecutive exact 2x vs 3x boundary (both mid-list and tail)
    assert _dedupe_consecutive(["a", "a", "b", "b", "b"]) == ["a", "a", "b (repeated 3x)"]
    assert _dedupe_consecutive(["x", "x", "x", "y", "y"]) == ["x (repeated 3x)", "y", "y"]

    # detect_log_mode exact threshold boundaries & >80 lines tail sampling
    assert detect_log_mode(["PASSED a::t1", "PASSED a::t2"]) == "pytest"
    assert detect_log_mode(["a.py:1:1: E501 x", "a.py:2:1: E501 x", "a.py:3:1: E501 x", "a.py:4:1: E501 x"]) == "linter"
    assert detect_log_mode(["    at fn (app.js:1:1)", "    at fn2 (app.js:2:2)"]) == "js_stack"
    assert detect_log_mode(["panic: runtime error"]) == "go_rust"
    tail_panic = ["plain line"] * 85 + ["panic: tail boom"]
    assert detect_log_mode(tail_panic) == "go_rust"


