"""Zero-Illusion Mutation & Security Guards for telemetry, gatekeeper, hooks_engine, and extension_bridge."""

from __future__ import annotations

import csv
import datetime as dt
import subprocess
import time
from pathlib import Path
from unittest import mock

import pytest

from core.extension_bridge import (
    ConnectedBrowser,
    ExtensionBridgeState,
    _estimate_tokens,
    record_bridge_offload,
)
from core.gatekeeper import (
    lint_license_and_os_safety,
    run_dry_run_sandbox,
    validate_physical_bounds_and_placeholders,
)
from core.hooks_engine import HooksEngine
from core.telemetry import (
    ActiveTelemetry,
    TelemetryStore,
    compute_rollup_kpis,
    verify_telemetry_integrity,
)
from scripts import hooks as hooks_cli

# ---------------------------------------------------------------------------
# 1. core/telemetry.py — Zero-Data Rate Fix & Exact Integrity/Archive Guards
# ---------------------------------------------------------------------------


def test_telemetry_zero_data_rate_and_exact_integrity_boundaries(tmp_path: Path) -> None:
    # Zero Tier-3 responses must report 0.0% (never a misleading 100.0%)
    empty_kpis = compute_rollup_kpis(ActiveTelemetry())
    assert empty_kpis["tier3_first_pass_rate_pct"] == 0.0

    # Exact 5x boundary in verify_telemetry_integrity: 500 * 5 == 2500 -> LOW; 2501 -> HIGH blindspot
    act = ActiveTelemetry(tokens_saved_estimated=1000, tokens_consumed_cloud=500)
    at_cap = verify_telemetry_integrity(act, host_ide_tokens_observed=2500, includes_hidden_thinking_tokens=True)
    assert at_cap["illusion_risk"] == "LOW"
    assert at_cap["safe_to_claim_total_machine_usage"] is True
    assert not any("HOST_IDE_BLINDSPOT_DETECTED" in w for w in at_cap["warnings"])

    over_cap = verify_telemetry_integrity(act, host_ide_tokens_observed=2501, includes_hidden_thinking_tokens=True)
    assert over_cap["illusion_risk"] == "HIGH"
    assert any("HOST_IDE_BLINDSPOT_DETECTED" in w for w in over_cap["warnings"])

    # Second archive writes row without repeating CSV header and records finite non-negative duration
    db_p = tmp_path / "m.db"
    csv_p = tmp_path / "hist.csv"
    store = TelemetryStore(db_path=db_p, csv_path=csv_p)
    store.record_metrics(tasks=2, tier0_calls=2, tokens_saved_estimated=500)
    r1 = store.archive_and_reset(reason="run1")
    assert r1.archive is not None and 0.0 <= r1.archive.cycle_duration_sec < 60.0

    store.record_metrics(tasks=3, tier0_calls=3, tokens_saved_estimated=900)
    r2 = store.archive_and_reset(reason="run2")
    assert r2.archive is not None and 0.0 <= r2.archive.cycle_duration_sec < 60.0
    with csv_p.open("r", encoding="utf-8", newline="") as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 2
    assert [r["reset_reason"] for r in rows] == ["run1", "run2"]


# ---------------------------------------------------------------------------
# 2. core/gatekeeper.py — AST Security Aliases, UNC/Traversal & FFmpeg Probe
# ---------------------------------------------------------------------------


def test_gatekeeper_policy_linter_unc_traversal_and_ellipsis(tmp_path: Path) -> None:
    # Both \\ and // UNC paths blocked
    v_bs = lint_license_and_os_safety({"file_path": "\\\\fileserver\\share\\a.py"}, workspace_root=tmp_path)
    assert any(v.code == "UNC_PATH_BLOCKED" for v in v_bs)
    v_fs = lint_license_and_os_safety({"file_path": "//fileserver/share/a.py"}, workspace_root=tmp_path)
    assert any(v.code == "UNC_PATH_BLOCKED" for v in v_fs)

    # Path traversal variants
    for bad_path in ("../outside.py", "sub/../../outside.py", "a/.."):
        v_tr = lint_license_and_os_safety({"files": {bad_path: "x = 1"}}, workspace_root=tmp_path)
        assert any(v.code == "PATH_TRAVERSAL_BLOCKED" for v in v_tr), f"Missed traversal: {bad_path}"

    # Placeholder "..." blocked vs real content allowed
    v_dots = validate_physical_bounds_and_placeholders({"files": {"ok.py": "..."}})
    assert any(v.code == "PLACEHOLDER_VALUE" for v in v_dots)
    assert validate_physical_bounds_and_placeholders({"files": {"ok.py": "x = 1"}}) == []

    # Safe relative file inside workspace passes cleanly
    v_ok = lint_license_and_os_safety({"files": {"src/ok.py": "x = 1\n", "": "ignored"}}, workspace_root=tmp_path)
    assert v_ok == []


def test_gatekeeper_sandbox_ast_security_and_ffmpeg_probe() -> None:
    # Non-.py file with non-Python text must NOT be AST-parsed
    assert run_dry_run_sandbox({"files": {"README.md": "not python {{{"}}) == []

    # Relative import (`from . import helper`, node.module is None) + safe calls must pass
    safe_py = (
        "from . import helper\n"
        "import importlib\n"
        "import subprocess as sp\n"
        "import math\n"
        "importlib.import_module('json')\n"
        "sp.run(['pytest'], shell=False)\n"
        "math.sqrt(9)\n"
    )
    assert run_dry_run_sandbox({"python_code": safe_py}) == []

    # Aliased direct import `from os import system as run_sh` -> AST_DANGEROUS_OS_CALL
    v_os_alias = run_dry_run_sandbox({"python_code": "from os import system as run_sh\nrun_sh('id')\n"})
    assert any(v.code == "AST_DANGEROUS_OS_CALL" for v in v_os_alias)

    # Direct `from subprocess import run` with shell=True vs shell=False
    v_sp_direct_bad = run_dry_run_sandbox({"python_code": "from subprocess import run\nrun('id', shell=True)\n"})
    assert any(v.code == "AST_SUBPROCESS_SHELL_TRUE" for v in v_sp_direct_bad)
    assert run_dry_run_sandbox({"python_code": "from subprocess import run\nrun(['id'], shell=False)\n"}) == []

    # Module attribute `os.popen` & aliased `subprocess.Popen(..., shell=True)`
    v_os_attr = run_dry_run_sandbox({"python_code": "import os as _o\n_o.popen('id')\n"})
    assert any(v.code == "AST_DANGEROUS_OS_CALL" for v in v_os_attr)
    v_sp_attr = run_dry_run_sandbox({"python_code": "import subprocess as _sp\n_sp.Popen('id', shell=True)\n"})
    assert any(v.code == "AST_SUBPROCESS_SHELL_TRUE" for v in v_sp_attr)

    # Dynamic importlib of forbidden module (`winreg`)
    v_imp = run_dry_run_sandbox({"python_code": "import importlib as il\nil.import_module('winreg')\n"})
    assert any(v.code == "AST_FORBIDDEN_IMPORT" for v in v_imp)

    # Optional FFmpeg probe via `ffmpeg_filter_template`: rc=1 fails, rc=0 passes
    fail_proc = subprocess.CompletedProcess(args=["ffmpeg"], returncode=1, stdout="", stderr="No such filter")
    ok_proc = subprocess.CompletedProcess(args=["ffmpeg"], returncode=0, stdout="", stderr="")
    with mock.patch("core.gatekeeper.subprocess.run", return_value=fail_proc):
        v_ff_bad = run_dry_run_sandbox({"ffmpeg_filter_template": "badfilter=1"}, run_ffmpeg_probe=True)
        assert any(v.code == "FFMPEG_FILTER_INVALID" for v in v_ff_bad)
    with mock.patch("core.gatekeeper.subprocess.run", return_value=ok_proc):
        v_ff_ok = run_dry_run_sandbox({"ffmpeg_filter_template": "scale=1280:720"}, run_ffmpeg_probe=True)
        assert v_ff_ok == []


# ---------------------------------------------------------------------------
# 3. core/hooks_engine.py & scripts/hooks.py — Exact Third-Patch, Drift & CLI
# ---------------------------------------------------------------------------


def test_hooks_engine_boundaries_third_patch_doc_drift_and_cli_aliases(tmp_path: Path) -> None:
    (tmp_path / ".git").mkdir()
    engine = HooksEngine(tmp_path)

    # Empty files list skips impact_guard & cjk_bleed_scan cleanly
    empty_post = engine.run_post_edit([])
    assert empty_post.passed is True
    assert not any(c.name in ("impact_guard", "cjk_bleed_scan") for c in empty_post.checks)

    # Missing file & clean file (0 secrets) pass pre_commit secret_scan; leaked file fails
    clean_file = tmp_path / "clean.py"
    clean_file.write_text("x = 1\n", encoding="utf-8")
    res_clean = engine.run_pre_commit(["clean.py", "missing.py"])
    assert res_clean.passed is True

    # _check_third_patch_local exact threshold (cnt == threshold -> blocked; cnt < threshold -> pass)
    fake_log = (
        "@aaa|fix: patch one\n"
        "core/a.py\n"
        "@bbb|fix: patch two\n"
        "core/a.py\n"
        "@ccc|feat: normal feature\n"
        "core/b.py\n"
        "@ddd|fix: single fix\n"
        "core/b.py\n"
    )
    ok_git = subprocess.CompletedProcess(args=["git"], returncode=0, stdout=fake_log, stderr="")
    bad_git = subprocess.CompletedProcess(args=["git"], returncode=1, stdout="", stderr="err")

    with mock.patch("core.hooks_engine.subprocess.run", return_value=ok_git):
        chk_block = engine._check_third_patch_local(["core/a.py"], hours=72, threshold=2)
        assert chk_block.passed is False and "core/a.py" in chk_block.detail

        chk_pass_b = engine._check_third_patch_local(["core/b.py"], hours=72, threshold=2)
        assert chk_pass_b.passed is True

        # Incomplete diagnosis (missing required section) still blocks
        diag_dir = tmp_path / "docs" / "diagnosis"
        diag_dir.mkdir(parents=True)
        diag_file = diag_dir / "a_diag.md"
        diag_file.write_text("Target: a.py\n## Symptom\nSlow\n", encoding="utf-8")
        assert engine._has_valid_diagnosis("core/a.py") is False

        # Complete diagnosis with all 3 required sections unblocks
        diag_file.write_text(
            "Target: a.py\n## Symptom\nFail\n## Hypothesis\nRace\n## Observation\nFixed\n",
            encoding="utf-8",
        )
        assert engine._has_valid_diagnosis("core/a.py") is True
        chk_unblocked = engine._check_third_patch_local(["core/a.py"], hours=72, threshold=2)
        assert chk_unblocked.passed is True

    with mock.patch("core.hooks_engine.subprocess.run", return_value=bad_git):
        assert engine._check_third_patch_local(["core/a.py"], hours=72, threshold=2).passed is True
        assert engine._get_git_staged_files() == []

    # _check_doc_drift_local exact max_age_days boundary: age == 30 passes, age == 31 fails
    day_30 = (dt.date.today() - dt.timedelta(days=30)).isoformat()
    day_31 = (dt.date.today() - dt.timedelta(days=31)).isoformat()
    (tmp_path / "ok.md").write_text(f"<!-- measure: bench=16.8x @{day_30} -->\n", encoding="utf-8")
    (tmp_path / "old.md").write_text(f"<!-- measure: bench=16.8x @{day_31} -->\n", encoding="utf-8")
    assert engine._check_doc_drift_local(["ok.md"], max_age_days=30).passed is True
    assert engine._check_doc_drift_local(["old.md"], max_age_days=30).passed is False

    # CLI accepts hyphenated `pre-commit` alias as well as `pre_commit`
    assert hooks_cli.main(["--repo", str(tmp_path), "run", "pre-commit", "--file", "clean.py"]) == 0


# ---------------------------------------------------------------------------
# 4. core/extension_bridge.py — Services, Token Math, Pruning & TOFU Pairing
# ---------------------------------------------------------------------------


def test_extension_bridge_services_tokens_pruning_and_pairing(tmp_path: Path) -> None:
    # All 4 service matchers + negative mismatches + unknown fallback
    b_gem = ConnectedBrowser("c1", "chrome", ["https://gemini.google.com/app"])
    assert b_gem.has_service("gemini") is True and b_gem.has_service("claude") is False

    b_flow1 = ConnectedBrowser("c2", "chrome", ["https://flow.google.com/project/1"])
    b_flow2 = ConnectedBrowser("c3", "chrome", ["https://labs.google/fx/tools/flow"])
    assert b_flow1.has_service("flow") is True and b_flow2.has_service("flow") is True
    assert b_flow1.has_service("chatgpt") is False

    b_gpt1 = ConnectedBrowser("c4", "chrome", ["https://chatgpt.com/c/123"])
    b_gpt2 = ConnectedBrowser("c5", "chrome", ["https://chat.openai.com/"])
    assert b_gpt1.has_service("chatgpt") is True and b_gpt2.has_service("chatgpt") is True
    assert b_gpt1.has_service("flow") is False

    b_cl = ConnectedBrowser("c6", "chrome", ["https://claude.ai/chat/1"])
    assert b_cl.has_service("claude") is True and b_cl.has_service("gemini") is False
    assert b_cl.has_service("custom_unknown") is True

    # Exact token estimator ceil(len/4)
    assert _estimate_tokens("") == 0
    assert _estimate_tokens("a") == 1
    assert _estimate_tokens("abcd") == 1
    assert _estimate_tokens("abcde") == 2

    # record_bridge_offload exact fields, fallback defaults, and sum in_tok + out_tok
    log_file = tmp_path / "bridge.jsonl"
    rec1 = record_bridge_offload("gemini", "12345678", "1234", job_id="explicit_1", log_path=log_file)
    assert rec1["job_id"] == "explicit_1"
    assert rec1["service"] == "gemini"
    assert rec1["prompt_chars"] == 8 and rec1["response_chars"] == 4
    assert rec1["input_tokens"] == 2 and rec1["output_tokens"] == 1
    assert rec1["offloaded_tokens"] == 3

    rec2 = record_bridge_offload("", "", "", log_path=log_file)
    assert rec2["job_id"].startswith("job_")
    assert rec2["service"] == "web"
    assert rec2["offloaded_tokens"] == 0

    # Bounded `_jobs` eviction: exact max_jobs kept; completed evicted before queued; all-queued evicted down to max_jobs
    st = ExtensionBridgeState(token="tok", browser_ttl_sec=5.0, offload_log_path=log_file, max_jobs=3)
    j1 = st.enqueue_job("gemini", "p1")
    j2 = st.enqueue_job("gemini", "p2")
    j3 = st.enqueue_job("gemini", "p3")
    st._prune_jobs_locked()
    assert len(st._jobs) == 3  # exact boundary -> no eviction
    st.complete_job(j1.job_id, ok=True, response_text="done1")
    st.complete_job(j2.job_id, ok=True, response_text="done2")
    j4 = st.enqueue_job("gemini", "p4")
    assert len(st._jobs) == 3
    assert j1.job_id not in st._jobs  # oldest completed evicted; second completed kept at exact max_jobs
    assert j2.job_id in st._jobs and j3.job_id in st._jobs and j4.job_id in st._jobs

    # Unknown job completion must not crash or append offload record
    before_lines = len(log_file.read_text(encoding="utf-8").splitlines())
    assert st.complete_job("missing_job_id", ok=True, response_text="noop") is False
    assert len(log_file.read_text(encoding="utf-8").splitlines()) == before_lines

    # All queued exceeding max_jobs -> evicts oldest queued down to exact max_jobs
    st2 = ExtensionBridgeState(token="tok", browser_ttl_sec=5.0, offload_log_path=None, max_jobs=2)
    q1 = st2.enqueue_job("gemini", "p1")
    q2 = st2.enqueue_job("gemini", "p2")
    q3 = st2.enqueue_job("gemini", "p3")
    assert len(st2._jobs) == 2
    assert q1.job_id not in st2._jobs and q2.job_id in st2._jobs and q3.job_id in st2._jobs

    # Multi-browser origin allowlist (cap=4) & stale browser pruning + empty browser name fallback
    assert st.try_pair_origin("https://evil.example") == (False, "extension_origin_required")
    assert st.try_pair_origin("chrome-extension://aaa") == (True, "chrome-extension://aaa")
    assert st.try_pair_origin("chrome-extension://aaa") == (True, "chrome-extension://aaa")
    assert st.try_pair_origin("moz-extension://bbb") == (True, "moz-extension://bbb")
    assert st.try_pair_origin("chrome-extension://ccc") == (True, "chrome-extension://ccc")
    assert st.try_pair_origin("chrome-extension://ddd") == (True, "chrome-extension://ddd")
    assert st.try_pair_origin("chrome-extension://eee") == (False, "already_paired_to_another_origin")

    st.register_heartbeat("fresh", "chrome", ["https://gemini.google.com/app"])
    st.register_heartbeat("anon", "", [])
    st.register_heartbeat("stale", "chrome", ["https://gemini.google.com/app"])
    assert st._browsers["fresh"].browser == "chrome"
    assert st._browsers["anon"].browser == "unknown"
    st._browsers["stale"].last_seen = time.time() - 30.0
    active = st.active_browsers()
    assert sorted(b.client_id for b in active) == ["anon", "fresh"]


def test_extension_bridge_http_nonce_auth_and_defaults(tmp_path: Path) -> None:
    import json as _json
    import urllib.error
    import urllib.request

    from core.extension_bridge import ExtensionBridgeServer

    token = "tf_sec_mut_tok"
    server = ExtensionBridgeServer(port=0, token=token)
    server.state.offload_log_path = tmp_path / "http_offload.jsonl"
    server.start_background()
    try:
        # 1. Wrong nonce WITH valid localhost Origin MUST still be rejected (401)
        req_bad_nonce = urllib.request.Request(
            f"{server.base_url}/setup/launch-browser",
            data=_json.dumps({"service": "gemini"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": server.base_url,
                "X-TierForge-Setup-Nonce": "wrong_nonce_value",
            },
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_bad:
            urllib.request.urlopen(req_bad_nonce, timeout=5.0)
        assert exc_bad.value.code == 401

        # 2. Valid token auth (without nonce) succeeds & defaults empty service to "gemini"
        fake_ep = mock.MagicMock(browser="chrome", url="http://127.0.0.1:9222")
        with mock.patch("core.cdp_bridge.launch_managed_browser", return_value=fake_ep) as m_launch:
            req_tok = urllib.request.Request(
                f"{server.base_url}/setup/launch-browser",
                data=_json.dumps({"service": ""}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-TierForge-Token": token},
                method="POST",
            )
            with urllib.request.urlopen(req_tok, timeout=5.0) as resp:
                assert resp.status == 200
            assert m_launch.call_args.kwargs.get("service") == "gemini"

        # 3. Heartbeat with empty client_id & browser uses defaults ("default", "chromium")
        req_hb = urllib.request.Request(
            f"{server.base_url}/extension/heartbeat",
            data=_json.dumps({"tabs": []}).encode("utf-8"),
            headers={"Content-Type": "application/json", "X-TierForge-Token": token},
            method="POST",
        )
        with urllib.request.urlopen(req_hb, timeout=5.0) as resp:
            assert resp.status == 200
        assert "default" in server.state._browsers
        assert server.state._browsers["default"].browser == "chromium"
    finally:
        server.stop()
