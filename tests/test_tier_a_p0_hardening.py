"""Regression & security tests locking Tier-A P0 hardening fixes:
1. MCP `tool_run_trimmed_command` PolicyGuard + sandbox_root enforcement.
2. ExtensionBridge `/setup/launch-browser` auth/CSRF nonce, 413 payload cap & bounded `_jobs`.
3. CostTracker atomic DAILY_USD_CAP lock (anti-TOCTOU) + `require_dry_run_for_paid` & `abort_on_consecutive_failures`.
4. Dockerfile vs. pyproject.toml force-include fitness function.
"""

from __future__ import annotations

import json
import re
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from core.cost_tracker import BudgetExceededError, CostTracker
from core.extension_bridge import MAX_BODY_BYTES, ExtensionBridgeServer, ExtensionBridgeState
from scripts.mcp_server import tool_run_trimmed_command

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_mcp_run_trimmed_command_enforces_policy_guard_and_sandbox(tmp_path: Path) -> None:
    box = tmp_path / "sandbox"
    box.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()

    # 1. Dangerous root-wipe command blocked by PolicyGuard
    denied = json.loads(tool_run_trimmed_command("rm -rf /", cwd=str(box)))
    assert denied.get("error") == "policy_denied"
    assert denied.get("returncode") == 126

    # 1b. Non-root subpath deletion passes PolicyGuard but is still caught by sandbox_root outside box
    subpath_escape = json.loads(tool_run_trimmed_command("rm -rf /tmp/fake", cwd=str(box)))
    assert subpath_escape.get("error") == "sandbox_violation"
    assert subpath_escape.get("returncode") == 126

    # 2. Unauthorized role ('viewer') blocked by PolicyGuard
    viewer_denied = json.loads(
        tool_run_trimmed_command(f'"{sys.executable}" -c "print(1)"', cwd=str(box), role="viewer")
    )
    assert viewer_denied.get("error") == "policy_denied"
    assert viewer_denied.get("returncode") == 126

    # 3. CWD escaping explicit sandbox_root blocked
    escaped = json.loads(
        tool_run_trimmed_command(
            f'"{sys.executable}" -c "print(1)"',
            cwd=str(outside),
            sandbox_root=str(box),
        )
    )
    assert escaped.get("error") == "sandbox_violation"
    assert escaped.get("returncode") == 126

    # 4. Safe command inside sandbox succeeds
    ok = json.loads(
        tool_run_trimmed_command(
            f'"{sys.executable}" -c "print(42)"',
            cwd=str(box),
            sandbox_root=str(box),
        )
    )
    assert ok.get("returncode") == 0
    assert "42" in ok.get("stdout_trimmed", "")


def test_extension_bridge_launch_auth_413_and_bounded_jobs() -> None:
    token = "tf_p0_hardening_tok"
    server = ExtensionBridgeServer(port=0, token=token)
    server.start_background()
    try:
        # 1. /setup embeds runtime CSRF nonce
        with urllib.request.urlopen(f"{server.base_url}/setup", timeout=5.0) as resp:
            html = resp.read().decode("utf-8")
            assert "__TIERFORGE_SETUP_NONCE__" not in html
            assert server.state.setup_nonce in html

        # 2. Unauthenticated POST /setup/launch-browser without token/nonce -> 401
        req_unauth = urllib.request.Request(
            f"{server.base_url}/setup/launch-browser",
            data=json.dumps({"service": "gemini"}).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_unauth:
            urllib.request.urlopen(req_unauth, timeout=5.0)
        assert exc_unauth.value.code == 401

        # 3. Non-localhost Origin -> 403
        req_evil = urllib.request.Request(
            f"{server.base_url}/setup/launch-browser",
            data=json.dumps({"service": "gemini"}).encode("utf-8"),
            headers={"Content-Type": "application/json", "Origin": "https://evil.example"},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_evil:
            urllib.request.urlopen(req_evil, timeout=5.0)
        assert exc_evil.value.code == 403

        # 4. Oversized payload (> MAX_BODY_BYTES) -> 413 Payload Too Large
        big_body = b"x" * (MAX_BODY_BYTES + 128)
        req_big = urllib.request.Request(
            f"{server.base_url}/extension/heartbeat",
            data=big_body,
            headers={"Content-Type": "application/json", "X-TierForge-Token": token},
            method="POST",
        )
        with pytest.raises(urllib.error.HTTPError) as exc_big:
            urllib.request.urlopen(req_big, timeout=5.0)
        assert exc_big.value.code == 413
    finally:
        server.stop()

    # 5. Bounded job dictionary prevents unbounded memory growth
    st = ExtensionBridgeState(token="t", max_jobs=5, offload_log_path=None)
    st.offload_log_path = None
    for idx in range(15):
        j = st.enqueue_job("gemini", f"prompt {idx}")
        if idx < 12:
            st.complete_job(j.job_id, ok=True, response_text="ok")
    assert len(st._jobs) <= 5


def test_cost_tracker_atomic_daily_cap_and_budget_limit_gates(tmp_path: Path) -> None:
    daily_file = tmp_path / "daily_atomic.json"

    # 1. Concurrent spend race: 8 threads each trying $0.40 against $1.00 daily cap -> at most 2 succeed
    barrier = threading.Barrier(8)
    successes: list[int] = []
    blocked: list[int] = []
    lock = threading.Lock()

    def _worker(idx: int) -> None:
        tr = CostTracker(job_id=f"j_{idx}", max_job_usd=5.0, daily_usd_cap=1.0, daily_spend_path=daily_file)
        barrier.wait()
        try:
            tr.record("stage", "external/media-render-unit", 0.40, item_id=idx)
            with lock:
                successes.append(idx)
        except BudgetExceededError:
            with lock:
                blocked.append(idx)

    threads = [threading.Thread(target=_worker, args=(i,)) for i in range(8)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(timeout=10.0)

    assert len(successes) == 2
    assert len(blocked) == 6
    check_tr = CostTracker(job_id="check", daily_usd_cap=1.0, daily_spend_path=daily_file)
    assert check_tr.get_today_spend_usd() <= 1.0

    # 2. `require_dry_run_for_paid` gate when enforce_dry_run_gate=True
    gated = CostTracker(
        job_id="gated",
        max_job_usd=5.0,
        daily_usd_cap=10.0,
        daily_spend_path=tmp_path / "daily_gated.json",
        enforce_dry_run_gate=True,
    )
    with pytest.raises(BudgetExceededError, match="DRY_RUN_REQUIRED"):
        gated.record("stage", "external/media-render-unit", 0.10, item_id=1)
    gated.estimate_dry_run(provider="external/media-render-unit", item_count=1)
    gated.record("stage", "external/media-render-unit", 0.10, item_id=1)
    assert gated.total_usd == 0.1

    # 3. `abort_on_consecutive_failures` loaded from config/budget_limits.json (5)
    assert gated.abort_on_consecutive_failures == 5
    for _ in range(4):
        gated.record_failure("transient_err")
    with pytest.raises(BudgetExceededError, match="CONSECUTIVE_FAILURES"):
        gated.record_failure("5th_err")
    gated.reset_failures()
    assert gated.consecutive_failures == 0


def test_dockerfile_copies_all_pyproject_force_included_assets() -> None:
    """Architectural fitness function: Dockerfile must copy every top-level asset listed in pyproject.toml."""
    pyproject_text = (REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8")
    docker_text = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")

    section = pyproject_text.split("[tool.hatch.build.targets.wheel.force-include]", 1)[1]
    section = section.split("\n[", 1)[0]
    sources = re.findall(r'^"([^"]+)"\s*=', section, re.MULTILINE)
    assert sources, "Expected force-include entries in pyproject.toml"

    for src in sources:
        top = src.split("/", 1)[0]
        if (REPO_ROOT / top).is_dir():
            assert f"COPY {top}/" in docker_text, f"Dockerfile missing `COPY {top}/` required by wheel build"
        else:
            assert top in docker_text, f"Dockerfile missing `{top}` required by wheel build"
