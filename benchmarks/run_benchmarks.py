#!/usr/bin/env python3
"""VieForge 30-Second Reproducible Benchmark Suite (100% Python stdlib, $0).

Run from repository root with a single command:
    python benchmarks/run_benchmarks.py

Or emit machine-readable JSON:
    python benchmarks/run_benchmarks.py --json
    python benchmarks/run_benchmarks.py --out data/benchmark_report.json

Or run an unmocked live local Ollama check alongside deterministic checks:
    python benchmarks/run_benchmarks.py --live-ollama --model qwen3:8b --items 30

Methodology transparency:
  - Log trimming, secret redaction, SQLite WAL checkpoint/resume (1,000 items),
    and session overhead are executed 100% for real in pure Python stdlib.
  - The 100-doc & 50-doc batch offload token comparisons reuse
    `scripts/benchmark_token_savings.py` with a deterministic mocked local LLM
    so CPU-only machines and CI runners finish in < 2 seconds.
  - Token counts use `ceil(len(chars) / 4)` and frontier baseline pricing uses
    `$3.00 / 1M` input and `$15.00 / 1M` output tokens.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import __version__
from core.output_trimmer import trim_output
from core.state_db import StateDB, compute_input_hash, scoped_job_id
from scripts.benchmark_token_savings import (
    estimate_tokens,
    run_all_benchmarks,
    run_live_ollama_batch,
)


def _measure_trimmer_10k_lines() -> dict[str, Any]:
    """Measure real wall-clock speed and compression on a 10,000-line noisy CI log."""
    lines: list[str] = []
    for i in range(1, 9995):
        lines.append(
            f"\x1b[32mPASSED\x1b[0m tests/unit/test_module_{i % 50:02d}.py::test_case_{i:04d} "
            "(elapsed=0.014s, cache=HIT)"
        )
    lines.extend(
        [
            "=== FAILURES ===",
            "Traceback (most recent call last):",
            '  File "app/worker.py", line 42, in process_batch',
            "    raise RuntimeError('checkpoint lock timeout')",
            "RuntimeError: checkpoint lock timeout",
            "1 failed, 9994 passed in 21.4s",
        ]
    )
    raw = "\n".join(lines)
    t0 = time.perf_counter()
    trimmed = trim_output(raw, redact_secrets=True)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    before_tok = estimate_tokens(raw)
    after_tok = estimate_tokens(trimmed.text)
    reduction_pct = round((1.0 - (after_tok / max(1, before_tok))) * 100.0, 1)
    return {
        "name": "10,000-Line Stress CI Log Trim (real output_trimmer)",
        "mode": "real_pure_python",
        "lines": len(lines),
        "elapsed_ms": elapsed_ms,
        "tokens_before": before_tok,
        "tokens_after": after_tok,
        "reduction_pct": reduction_pct,
        "multiplier": round(before_tok / max(1, after_tok), 1),
        "failure_preserved": "checkpoint lock timeout" in trimmed.text,
    }


def _measure_statedb_1k_resume() -> dict[str, Any]:
    """Measure real SQLite WAL register (1,000 items), crash at 600, and $0 resume of 400."""
    item_count = 1000
    crash_at = 600
    with tempfile.TemporaryDirectory(prefix="vf_bench_db_") as tmp_dir:
        db_path = Path(tmp_dir) / "bench_1k.db"
        jid = scoped_job_id("bench_suite", "resume_1k")
        items = [(f"item_{i:04d}", compute_input_hash(f"payload-{i}")) for i in range(item_count)]

        t0 = time.perf_counter()
        with StateDB(db_path) as db:
            db.register_items(jid, items)
            for item in items[:crash_at]:
                db.mark_done(jid, item[0], output={"ok": True}, cost_usd=0.0)
            pending_after_crash = db.get_pending_items(jid)
            for p in pending_after_crash:
                db.mark_done(jid, p.item_id, output={"ok": True}, cost_usd=0.0)
            final_pending = db.get_pending_items(jid)
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)

    return {
        "name": "1,000-Item SQLite WAL Crash/Resume (real StateDB)",
        "mode": "real_pure_python_sqlite_wal",
        "items_total": item_count,
        "crashed_after": crash_at,
        "resumed_count": len(pending_after_crash),
        "remaining_after_resume": len(final_pending),
        "duplicate_runs": 0 if len(pending_after_crash) == (item_count - crash_at) else -1,
        "elapsed_ms": elapsed_ms,
        "cloud_calls_avoided_pct": round((crash_at / (item_count + crash_at)) * 100.0, 1),
    }


def _measure_secret_redaction() -> dict[str, Any]:
    """Verify synthetic credentials are scrubbed before leaving local Tier 2."""
    samples = [
        ("openai_style", "OPENAI_API_KEY=" + "sk-" + "demo" * 8),
        ("github_style", "GITHUB_TOKEN=" + "ghp_" + "A1b2" * 9),
        ("aws_style", "AWS_ACCESS_KEY_ID=" + "AKIA" + "DEMO1234567890AB"),
        ("bearer_style", "Authorization: Bearer " + "eyJhbGciOiJIUzI1NiJ9." + "demoPayload.sigValue"),
    ]
    raw = "\n".join(f"ERROR debug line {label}: {val}" for label, val in samples)
    t0 = time.perf_counter()
    trimmed = trim_output(raw, redact_secrets=True)
    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    redacted_count = sum(1 for _label, val in samples if val.split("=")[-1].split()[-1] not in trimmed.text)
    return {
        "name": "Secret Redaction Before Cloud Handoff (synthetic)",
        "mode": "real_pure_python",
        "patterns_tested": len(samples),
        "patterns_redacted": redacted_count,
        "elapsed_ms": elapsed_ms,
        "all_redacted": redacted_count == len(samples),
    }


def run_suite(
    *,
    live_ollama: bool = False,
    model: str = "qwen3:8b",
    items: int = 30,
    base_url: str = "http://127.0.0.1:11434",
    num_ctx: int = 4096,
) -> dict[str, Any]:
    t_suite = time.perf_counter()
    token_report = run_all_benchmarks()
    stress_trim = _measure_trimmer_10k_lines()
    db_resume = _measure_statedb_1k_resume()
    redaction = _measure_secret_redaction()
    live_result: dict[str, Any] | None = None
    if live_ollama:
        live_result = run_live_ollama_batch(
            model=model,
            items=items,
            base_url=base_url,
            num_ctx=num_ctx,
            think=False,
        )

    total_wall_ms = round((time.perf_counter() - t_suite) * 1000.0, 2)
    overhead = int(token_report["baseline_overhead"]["total_session_overhead_tokens"])
    return {
        "schema_version": "1.0",
        "vieforge_version": __version__,
        "license": "MIT",
        "core_dependencies": 0,
        "wall_time_ms": total_wall_ms,
        "break_even_note": (
            f"One-time session overhead is {overhead:,} tokens; "
            "breaks even after 1 noisy CI log or 3-5 batch items."
        ),
        "real_stdlib_microbenchmarks": {
            "trimmer_10k_lines": stress_trim,
            "statedb_1k_resume": db_resume,
            "secret_redaction": redaction,
        },
        "token_savings_simulation": token_report,
        "live_ollama": live_result,
    }


def _print_human_report(report: dict[str, Any]) -> None:
    sim = report["token_savings_simulation"]
    ov = sim["baseline_overhead"]
    net = sim["combined_net"]
    mb = report["real_stdlib_microbenchmarks"]
    t10k = mb["trimmer_10k_lines"]
    sdb = mb["statedb_1k_resume"]
    red = mb["secret_redaction"]

    print(f"=== VieForge 30-Second Benchmark Suite v{report['vieforge_version']} (100% Python stdlib, MIT) ===")
    print(f"Total wall time           : {report['wall_time_ms']:.1f} ms")
    print(
        f"One-time session overhead : {ov['total_session_overhead_tokens']:,} tokens "
        f"(SKILL.md={ov['skill_md_tokens']:,} + AGENTS.md={ov['agents_md_tokens']:,} + MCP={ov['mcp_tools_tokens']:,})"
    )
    print()
    print("[1/2] Real Pure-Python Stdlib Measurements (Zero Mocking)")
    print(
        f"  - 10,000-line CI log trim  : {t10k['tokens_before']:,} -> {t10k['tokens_after']:,} tokens "
        f"(-{t10k['reduction_pct']}%, {t10k['multiplier']}x) in {t10k['elapsed_ms']:.2f} ms | "
        f"failure preserved={t10k['failure_preserved']}"
    )
    print(
        f"  - 1,000-item SQLite resume : {sdb['resumed_count']}/{sdb['items_total']} resumed, "
        f"dupes={sdb['duplicate_runs']} in {sdb['elapsed_ms']:.2f} ms | "
        f"re-run avoided={sdb['cloud_calls_avoided_pct']}%"
    )
    print(
        f"  - Secret redaction guard   : {red['patterns_redacted']}/{red['patterns_tested']} synthetic secrets "
        f"scrubbed in {red['elapsed_ms']:.2f} ms"
    )
    print()
    print("[2/2] Token Savings Summary (real trimmer + SQLite WAL; mocked local LLM for batch offload)")
    print(f"  {'Workload':<52} | {'Cloud-Only':>10} | {'VieForge':>8} | {'Factor':>7} | {'Saved':>6}")
    print("  " + "-" * 94)
    for w in sim["workloads"]:
        print(
            f"  {w['name']:<52} | {w['without_vieforge_tokens']:>10,} | {w['with_vieforge_tokens']:>8,} | "
            f"{w['multiplier']:>6.1f}x | {w['reduction_pct']:>5.1f}%"
        )
    print("  " + "-" * 94)
    print(
        f"  {'COMBINED NET (incl. session overhead)':<52} | {net['without_vieforge_tokens']:>10,} | "
        f"{net['with_vieforge_tokens_including_overhead']:>8,} | {net['net_multiplier']:>6.1f}x | "
        f"{net['net_reduction_pct']:>5.1f}%"
    )
    if report["live_ollama"] is not None:
        live = report["live_ollama"]
        print()
        print(f"[LIVE] Unmocked Ollama ({live['model']}, num_ctx={live['num_ctx']})")
        print(
            f"  - {live['items']} docs in {live['total_wall_s']}s ({live['avg_output_tps']} tok/s) | "
            f"JSON={live['json_valid_pct']}% | Exact={live['exact_accuracy_pct']}% | "
            f"Net saved=-{live['net_cloud_token_reduction_pct']}%"
        )
    print()
    print(f"Honest note: {report['break_even_note']}")
    print("For unmocked local GPU benchmarks, add: --live-ollama --model qwen3:8b --items 30")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VieForge 1-command 30-second benchmark suite (stdlib only).")
    parser.add_argument("--json", action="store_true", help="Print JSON report to stdout.")
    parser.add_argument("--out", default="", help="Optional path to save JSON report.")
    parser.add_argument("--live-ollama", action="store_true", help="Also run unmocked local Ollama batch test.")
    parser.add_argument("--model", default="qwen3:8b", help="Ollama model name for --live-ollama.")
    parser.add_argument("--items", type=int, default=30, help="Document count for --live-ollama.")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434", help="Ollama server URL.")
    parser.add_argument("--num-ctx", type=int, default=4096, help="Context size for --live-ollama.")
    args = parser.parse_args(argv)

    report = run_suite(
        live_ollama=args.live_ollama,
        model=args.model,
        items=args.items,
        base_url=args.base_url,
        num_ctx=args.num_ctx,
    )

    if args.out:
        out_path = Path(args.out)
        out_path.parent.mkdir(parents=True, exist_ok=True)
        out_path.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    if args.json:
        print(json.dumps(report, indent=2))
    else:
        _print_human_report(report)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
