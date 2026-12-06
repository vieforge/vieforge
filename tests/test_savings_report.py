from __future__ import annotations

import json
from pathlib import Path

from core.qa_logger import emit_genai_span
from core.state_db import StateDB, compute_input_hash
from scripts.savings_report import collect_project_savings, format_terminal_report, main, render_html_report


def test_savings_report_collects_db_audit_and_traces(tmp_path: Path) -> None:
    proj = tmp_path / "demo_proj"
    data_dir = proj / "data"
    data_dir.mkdir(parents=True)

    with StateDB(data_dir / "state.db") as db:
        pairs = [(f"doc_{i}", compute_input_hash(f"body_{i}")) for i in range(12)]
        db.register_items("job_1", pairs)
        for item_id, _ in pairs:
            db.mark_done("job_1", item_id, output={"ok": True}, cost_usd=0.0)

    (data_dir / "step_audit_log.jsonl").write_text('{"step_name":"s1"}\n{"step_name":"s2"}\n', encoding="utf-8")
    emit_genai_span(
        operation="chat",
        provider="ollama",
        model="qwen2.5:7b",
        input_tokens=100,
        output_tokens=20,
        cost_usd=0.0,
        cache_hit=True,
        trace_path=data_dir / "genai_traces.jsonl",
    )

    rep = collect_project_savings([proj])
    assert rep["totals"]["checkpoint_done_items"] == 12
    assert rep["totals"]["tier0_qa_runs"] == 2
    assert rep["totals"]["llm_cache_hits"] == 1
    assert rep["totals"]["reduction_pct"] > 80.0
    assert rep["usage_tier"]["id"] == "L1_SOLO_DEV"

    txt = format_terminal_report(rep)
    assert "VieForge Real-World Project Savings Report" in txt
    assert "L1 — Solo Dev / Interactive Coding" in txt

    html_out = tmp_path / "out.html"
    rc = main(["--projects", str(proj), "--html", str(html_out), "--json"])
    assert rc == 0
    assert html_out.is_file()
    html_text = render_html_report(rep)
    assert "VieForge Real-World Savings Report" in html_text
    assert json.loads(json.dumps(rep))["projects_scanned"] == 1


def test_browser_bridge_offload_logged_privately_and_counted_in_savings(tmp_path: Path) -> None:
    from core.extension_bridge import ExtensionBridgeState

    proj = tmp_path / "bridge_proj"
    data_dir = proj / "data"
    data_dir.mkdir(parents=True)
    log_path = data_dir / "bridge_offload_log.jsonl"

    state = ExtensionBridgeState(offload_log_path=log_path)
    secret_prompt = "TOP_SECRET_BLUEPRINT_PROMPT " * 200  # ~5600 chars -> 1400 tokens
    secret_reply = "CONFIDENTIAL_GEMINI_OUTPUT " * 400    # ~10800 chars -> 2700 tokens
    job = state.enqueue_job("gemini", secret_prompt)
    assert state.complete_job(job.job_id, ok=True, response_text=secret_reply) is True

    # Privacy guarantee: log must store ONLY counts & service name, never raw prompt/reply text
    raw_log = log_path.read_text(encoding="utf-8")
    assert "TOP_SECRET_BLUEPRINT_PROMPT" not in raw_log
    assert "CONFIDENTIAL_GEMINI_OUTPUT" not in raw_log

    rep = collect_project_savings([proj])
    tot = rep["totals"]
    assert tot["bridge_offload_jobs"] == 1
    assert tot["bridge_offload_tokens"] == (len(secret_prompt) + 3) // 4 + (len(secret_reply) + 3) // 4
    assert tot["bridge_services"] == {"gemini": 1}
    assert tot["bridge_saved_tokens"] > 3500
    assert tot["saved_tokens"] > 0
    txt = format_terminal_report(rep)
    assert "Browser Bridge (Gemini/Web)" in txt


def test_savings_report_skips_failed_qa_runs_and_accounts_for_qa_handoff_overhead(tmp_path: Path) -> None:
    from scripts.savings_report import AVG_VIEFORGE_TOKENS_PER_QA_AUDIT

    proj = tmp_path / "qa_proj"
    data_dir = proj / "data"
    data_dir.mkdir(parents=True)
    rows = [
        json.dumps({"step_name": f"pass_{i}", "passed": True})
        for i in range(6)
    ] + [
        json.dumps({"step_name": f"fail_{i}", "passed": False})
        for i in range(4)
    ]
    (data_dir / "step_audit_log.jsonl").write_text("\n".join(rows) + "\n", encoding="utf-8")

    rep = collect_project_savings([proj])
    tot = rep["totals"]
    assert tot["tier0_qa_runs"] == 6
    assert tot["vieforge_tokens"] >= 6 * AVG_VIEFORGE_TOKENS_PER_QA_AUDIT
    # Realistic upper bound: QA handoff overhead prevents 300x+ inflated claims
    assert 1.0 < tot["multiplier"] < 40.0
    assert tot["reduction_pct"] < 98.0

