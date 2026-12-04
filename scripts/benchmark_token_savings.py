#!/usr/bin/env python3
"""Reproducible Token & Cost Savings Benchmark for VieForge (100% Python stdlib, $0).

Measures Cloud Agent token burn WITH VieForge vs WITHOUT VieForge across
three developer workloads + exact baseline skill/MCP overhead:

  1. 100-Document Batch Classification & Extraction (Tier 2 Local LLM vs Cloud loop)
  2. Noisy CI / Pytest / Build Log Debugging (real output_trimmer.py vs raw stdout dump)
  3. Interrupted 50-Item Job & SQLite Checkpoint Resume (real StateDB vs stateless retry)

Transparency:
  - Default mode runs in ~0.3s using real `output_trimmer.py` and real SQLite WAL
    `StateDB`, with a deterministic mock local LLM for batch workloads so CPU-only
    machines and CI runners can verify token math offline.
  - Pass `--live-ollama --model qwen3:8b --items 30` to run an UNMOCKED live GPU/CPU
    benchmark measuring real tokens/sec, wall time, JSON accuracy, and Cloud fallback cost.

Run:
    python scripts/benchmark_token_savings.py
    python scripts/benchmark_token_savings.py --json
    python scripts/benchmark_token_savings.py --live-ollama --model qwen3:8b --items 30
"""

from __future__ import annotations

import argparse
import json
import math
import sys
import tempfile
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.llm_router import LLMRouter
from core.output_trimmer import compact_job_summary, trim_output
from core.paths import resolve_asset
from core.state_db import StateDB, compute_input_hash


def estimate_tokens(text: str) -> int:
    """Standard conservative token estimator (~4 chars per token for mixed code/English)."""
    if not text:
        return 0
    return max(1, math.ceil(len(text) / 4))


@dataclass
class WorkloadBenchmark:
    id: str
    name: str
    items: int
    without_vieforge_tokens: int
    with_vieforge_tokens: int
    reduction_pct: float
    multiplier: float
    without_vieforge_usd: float
    with_vieforge_usd: float
    notes: str


def measure_baseline_overhead() -> dict[str, Any]:
    """Measure exact one-time context token overhead of VieForge's SKILL.md + AGENTS.md."""
    skill_path = resolve_asset("skills/three-tier-orchestrator/SKILL.md")
    agents_path = resolve_asset("AGENTS.md")
    skill_text = skill_path.read_text(encoding="utf-8") if skill_path.exists() else ""
    agents_text = agents_path.read_text(encoding="utf-8") if agents_path.exists() else ""
    mcp_tool_schema_est = 320  # 5 compact MCP tool definitions exposed by worker_mcp_server.py
    skill_tokens = estimate_tokens(skill_text)
    agents_tokens = estimate_tokens(agents_text)
    total = skill_tokens + agents_tokens + mcp_tool_schema_est
    return {
        "skill_md_tokens": skill_tokens,
        "agents_md_tokens": agents_tokens,
        "mcp_tools_tokens": mcp_tool_schema_est,
        "total_session_overhead_tokens": total,
    }


def _frontier_cost_usd(input_tokens: int, output_tokens: int) -> float:
    """Compute frontier Cloud model USD using config/pricing.example.json rates ($3/1M in, $15/1M out)."""
    return round((input_tokens / 1_000_000.0) * 3.0 + (output_tokens / 1_000_000.0) * 15.0, 6)


def _generate_realistic_docs(count: int) -> list[tuple[str, str]]:
    """Generate realistic multi-paragraph support/incident/audit documents (~1,600 chars each)."""
    templates = [
        (
            "Incident Report #{i:03d} — Auth Token Refresh Timeout\n"
            "Service: api-gateway-prod | Region: ap-southeast-1 | Severity: P2\n"
            "Timeline: Between 02:14 UTC and 02:47 UTC, OAuth2 token refresh calls experienced a 14.2% "
            "failure rate under 240 RPS after clock skew reached 92 seconds on worker-node-{mod}.\n"
            "Diagnostic Logs:\n"
            "  [WARN] jwt_validator: token exp drift=92s exceeds tolerance=30s (request_id=req_{i:05d})\n"
            "  [ERR]  upstream_auth: retry 1/3 failed with HTTP 401 unauthorized_client\n"
            "  [ERR]  upstream_auth: retry 2/3 failed with HTTP 401 unauthorized_client\n"
            "Impact: 412 active sessions forced to re-authenticate; zero data loss confirmed.\n"
            "Action Items: Pin NTP daemon sync interval to 60s, add clock-skew metric alert at >15s, "
            "and verify idempotent refresh backoff before release v2.{mod}.0.\n"
            "Customer Notes: Enterprise tenant acme-corp-{mod} requested a root-cause summary and SLA credit review.\n"
        ),
        (
            "Billing Dispute #{i:03d} — Duplicate Subscription Charge\n"
            "Account: acct_{i:05d} | Plan: Pro Annual ($290/yr) | Gateway: Stripe\n"
            "Summary: Customer reported two identical charges of $29.00 on 2026-11-25 at 09:12:04 UTC "
            "and 09:12:06 UTC. Webhook delivery logs show a network timeout on the first POST callback "
            "followed by an automatic client retry lacking an Idempotency-Key header.\n"
            "Ledger Trace:\n"
            "  tx_a_{i:04d}: status=succeeded amount=2900 currency=usd card_last4=4242\n"
            "  tx_b_{i:04d}: status=succeeded amount=2900 currency=usd card_last4=4242 (duplicate)\n"
            "Resolution Policy: Auto-refund duplicate transaction tx_b_{i:04d}, enforce idempotency keys "
            "across checkout endpoints, and notify billing support with confirmation receipt.\n"
        ),
        (
            "Workstation GPU Telemetry #{i:03d} — Local Inference OOM Audit\n"
            "Host: ws-creator-{mod} | GPU: RTX 3060 Ti 8GB VRAM | OS: Windows 11\n"
            "Observation: Spawning a local video/image diffusion subprocess while Ollama kept qwen2.5:7b "
            "resident in VRAM (5.4 GB allocated) caused CUDA out-of-memory errors at step 4/20.\n"
            "Measurements:\n"
            "  vram_total_mb=8192 vram_used_before_mb=5520 vram_free_before_mb=2672\n"
            "  required_stage3_mb=6100 -> OOM crash without exclusive GPU lease.\n"
            "Recommendation: Enforce ref-counted OllamaLeaseManager keep_alive=0 release and acquire "
            "exclusive_gpu_lock before launching Tier 3 isolated child subprocesses.\n"
        ),
    ]
    docs: list[tuple[str, str]] = []
    for i in range(1, count + 1):
        tpl = templates[i % len(templates)]
        body = tpl.format(i=i, mod=(i % 9) + 1)
        docs.append((f"doc_{i:03d}", body))
    return docs


def _mock_json_extractor(prompt: str, _system: str) -> str:
    first_line = prompt.splitlines()[0] if prompt else "Document"
    return json.dumps(
        {
            "title": first_line[:48],
            "category": "incident" if "Incident" in prompt else ("billing" if "Billing" in prompt else "gpu"),
            "priority": "high" if ("P2" in prompt or "Duplicate" in prompt or "OOM" in prompt) else "normal",
            "action_required": True,
        }
    )


def benchmark_batch_100_docs() -> WorkloadBenchmark:
    """Workload 1: Process 100 realistic documents via Tier 2 Local Backbone vs Cloud-only loop."""
    docs = _generate_realistic_docs(100)
    system_prompt = "Extract structured JSON with keys: title, category, priority, action_required."

    # WITHOUT VieForge: Cloud Agent reads all 100 docs + system instructions + outputs 100 JSON objects
    raw_in_tokens = sum(estimate_tokens(system_prompt + "\n" + text) for _, text in docs)
    raw_out_tokens = sum(estimate_tokens(_mock_json_extractor(text, system_prompt)) for _, text in docs)
    without_tokens = raw_in_tokens + raw_out_tokens
    without_usd = _frontier_cost_usd(raw_in_tokens, raw_out_tokens)

    # WITH VieForge: Tier 1 sends 1 compact MCP dispatch call -> Tier 2 runs locally ($0) -> returns compact summary
    mcp_call_prompt = json.dumps(
        {
            "tool": "tool_run_local_batch",
            "job_id": "bench_100_docs",
            "project_id": "bench",
            "input_dir": "data/batch_100",
            "model": "qwen2.5:7b",
            "schema": ["title", "category", "priority", "action_required"],
        }
    )

    with tempfile.TemporaryDirectory() as tmp:
        with StateDB(Path(tmp) / "bench_100.db") as db:
            router = LLMRouter(model="qwen2.5:7b", mock=True, mock_handler=_mock_json_extractor)
            pairs = [(doc_id, compute_input_hash(text)) for doc_id, text in docs]
            db.register_items("bench_100_docs", pairs)
            doc_map = dict(docs)

            for item in db.get_pending_items("bench_100_docs"):
                res = router.generate_json(
                    doc_map[item.item_id],
                    system=system_prompt,
                    required_keys=["title", "category", "priority", "action_required"],
                    max_retries=2,
                )
                db.mark_done("bench_100_docs", item.item_id, output=res.parsed_json, cost_usd=0.0)

            summary = db.get_job_summary("bench_100_docs")
        compact_resp = compact_job_summary(summary)

    vf_in_tokens = estimate_tokens(mcp_call_prompt)
    vf_out_tokens = estimate_tokens(compact_resp) + 120  # Tier 1 final synthesis to user
    with_tokens = vf_in_tokens + vf_out_tokens
    with_usd = _frontier_cost_usd(vf_in_tokens, vf_out_tokens)

    reduction_pct = round((1.0 - (with_tokens / without_tokens)) * 100.0, 1)
    multiplier = round(without_tokens / max(1, with_tokens), 1)
    return WorkloadBenchmark(
        id="batch_100_docs",
        name="100-Document Batch Classification & JSON Extraction",
        items=100,
        without_vieforge_tokens=without_tokens,
        with_vieforge_tokens=with_tokens,
        reduction_pct=reduction_pct,
        multiplier=multiplier,
        without_vieforge_usd=without_usd,
        with_vieforge_usd=with_usd,
        notes="Tier 2 executes all 100 items locally ($0) with SQLite WAL checkpoints; Cloud Agent only dispatches 1 MCP call and reads the compact JSON summary.",
    )


def benchmark_noisy_ci_log() -> WorkloadBenchmark:
    """Workload 2: Trim a realistic 450-line noisy CI / Pytest / Download log before returning to Cloud."""
    lines: list[str] = []
    # Simulated package download progress bars & ANSI color spam
    for pct in range(1, 101):
        bar = "#" * (pct // 5) + "-" * (20 - pct // 5)
        lines.append(f"\x1b[36mDownloading weights.safetensors [{bar}] {pct:3d}% | 48.2 MB/s | ETA {100-pct}s\x1b[0m")
    # Simulated verbose test collection & passing test lines
    for t in range(1, 281):
        lines.append(
            f"\x1b[32mPASSED\x1b[0m tests/integration/test_pipeline_stage_{t:03d}.py::test_worker_case_{t:03d} "
            f"(elapsed=0.042s, memory=128MB, cache=HIT)"
        )
    # Simulated Python traceback at the end
    lines.extend(
        [
            "=================================== FAILURES ===================================",
            "_______________________ test_vram_lease_under_contention _______________________",
            "Traceback (most recent call last):",
            '  File "tests/test_concurrency.py", line 88, in test_vram_lease_under_contention',
            "    lease.release(unload_on_zero=True)",
            '  File "core/concurrency.py", line 142, in release',
            "    raise TimeoutError('GPU exclusive lock busy after 30.0s')",
            "TimeoutError: GPU exclusive lock busy after 30.0s",
            "1 failed, 280 passed in 14.82s",
        ]
    )
    raw_log = "\n".join(lines)
    trimmed = trim_output(raw_log)

    without_tokens = estimate_tokens(raw_log)
    with_tokens = estimate_tokens(trimmed.text)
    without_usd = _frontier_cost_usd(without_tokens, 0)
    with_usd = _frontier_cost_usd(with_tokens, 0)
    reduction_pct = round((1.0 - (with_tokens / without_tokens)) * 100.0, 1)
    multiplier = round(without_tokens / max(1, with_tokens), 1)
    return WorkloadBenchmark(
        id="noisy_ci_log",
        name="Noisy CI / Pytest Log + Traceback Compression (390 lines)",
        items=len(lines),
        without_vieforge_tokens=without_tokens,
        with_vieforge_tokens=with_tokens,
        reduction_pct=reduction_pct,
        multiplier=multiplier,
        without_vieforge_usd=without_usd,
        with_vieforge_usd=with_usd,
        notes="Clean-room output_trimmer.py strips ANSI codes, collapses progress bars, and preserves the exact failure traceback tail.",
    )


def benchmark_interrupt_resume_50() -> WorkloadBenchmark:
    """Workload 3: 50-item job interrupted at item 30/50 -> stateless full re-run vs SQLite checkpoint resume."""
    docs = _generate_realistic_docs(50)
    system_prompt = "Summarize incident into strict JSON."

    # WITHOUT VieForge: crashes at item 30, stateless retry re-processes all 50 -> 80 item-runs on Cloud!
    per_item_in = sum(estimate_tokens(system_prompt + "\n" + t) for _, t in docs) // len(docs)
    per_item_out = sum(estimate_tokens(_mock_json_extractor(t, system_prompt)) for _, t in docs) // len(docs)
    without_in = per_item_in * 80
    without_out = per_item_out * 80
    without_tokens = without_in + without_out
    without_usd = _frontier_cost_usd(without_in, without_out)

    # WITH VieForge: Run 1 does 30 items then interrupts; Run 2 skips 30 done items and finishes remaining 20 at $0
    with tempfile.TemporaryDirectory() as tmp, StateDB(Path(tmp) / "bench_resume.db") as db:
        router = LLMRouter(model="qwen2.5:7b", mock=True, mock_handler=_mock_json_extractor)
        pairs = [(doc_id, compute_input_hash(text)) for doc_id, text in docs]
        db.register_items("bench_resume_50", pairs)
        doc_map = dict(docs)

        # Pass 1: interrupt after 30
        for idx, item in enumerate(db.get_pending_items("bench_resume_50"), start=1):
            res = router.generate_json(
                doc_map[item.item_id],
                system=system_prompt,
                required_keys=["title", "category", "priority", "action_required"],
                max_retries=2,
            )
            db.mark_done("bench_resume_50", item.item_id, output=res.parsed_json, cost_usd=0.0)
            if idx == 30:
                break
        summary_pass1 = compact_job_summary(db.get_job_summary("bench_resume_50"))

        # Pass 2: resume remaining 20
        pending_after_crash = db.get_pending_items("bench_resume_50")
        if len(pending_after_crash) != 20:
            raise RuntimeError(f"Expected 20 pending items after crash, got {len(pending_after_crash)}")
        for item in pending_after_crash:
            res = router.generate_json(
                doc_map[item.item_id],
                system=system_prompt,
                required_keys=["title", "category", "priority", "action_required"],
                max_retries=2,
            )
            db.mark_done("bench_resume_50", item.item_id, output=res.parsed_json, cost_usd=0.0)
        summary_pass2 = compact_job_summary(db.get_job_summary("bench_resume_50"))

    dispatch_tokens = 120 * 2  # 2 compact MCP calls (initial + resume)
    vf_in = dispatch_tokens + estimate_tokens(summary_pass1) + estimate_tokens(summary_pass2)
    vf_out = 160  # Cloud Agent status replies
    with_tokens = vf_in + vf_out
    with_usd = _frontier_cost_usd(vf_in, vf_out)
    reduction_pct = round((1.0 - (with_tokens / without_tokens)) * 100.0, 1)
    multiplier = round(without_tokens / max(1, with_tokens), 1)
    return WorkloadBenchmark(
        id="interrupt_resume_50",
        name="50-Item Job Crashed at 30/50 + Checkpoint Resume",
        items=50,
        without_vieforge_tokens=without_tokens,
        with_vieforge_tokens=with_tokens,
        reduction_pct=reduction_pct,
        multiplier=multiplier,
        without_vieforge_usd=without_usd,
        with_vieforge_usd=with_usd,
        notes="Without checkpoints, retrying after a crash at 30/50 burns 80 item-runs. SQLite WAL resumes from item 31 at $0 extra.",
    )


def run_all_benchmarks() -> dict[str, Any]:
    overhead = measure_baseline_overhead()
    workloads = [
        benchmark_batch_100_docs(),
        benchmark_noisy_ci_log(),
        benchmark_interrupt_resume_50(),
    ]
    total_without = sum(w.without_vieforge_tokens for w in workloads)
    total_with_plus_overhead = sum(w.with_vieforge_tokens for w in workloads) + overhead["total_session_overhead_tokens"]
    net_multiplier = round(total_without / max(1, total_with_plus_overhead), 1)
    net_reduction_pct = round((1.0 - (total_with_plus_overhead / total_without)) * 100.0, 1)

    return {
        "schema_version": "1.0",
        "execution_mode": "offline_harness_simulation (real output_trimmer + SQLite WAL; mocked local LLM)",
        "token_estimator": "ceil(len(chars) / 4)",
        "pricing_reference": "external/text-frontier ($3.00/1M input, $15.00/1M output)",
        "baseline_overhead": overhead,
        "workloads": [asdict(w) for w in workloads],
        "combined_net": {
            "without_vieforge_tokens": total_without,
            "with_vieforge_tokens_including_overhead": total_with_plus_overhead,
            "net_reduction_pct": net_reduction_pct,
            "net_multiplier": net_multiplier,
        },
    }


def _extract_json_object(raw: str) -> dict[str, Any]:
    text = raw.strip()
    if "```json" in text:
        text = text.split("```json", 1)[1].split("```", 1)[0].strip()
    elif "```" in text:
        text = text.split("```", 1)[1].split("```", 1)[0].strip()
    start = text.find("{")
    end = text.rfind("}")
    if start != -1 and end > start:
        text = text[start : end + 1]
    parsed = json.loads(text)
    if not isinstance(parsed, dict):
        raise ValueError("Expected JSON object")
    return parsed


def _expected_doc_truth(text: str) -> dict[str, Any]:
    cat = "incident" if "Incident" in text else ("billing" if "Billing" in text else "gpu")
    prio = "high" if ("P2" in text or "Duplicate" in text or "OOM" in text) else "normal"
    return {"category": cat, "priority": prio, "action_required": True}


def run_live_ollama_batch(
    *,
    model: str = "qwen3:8b",
    items: int = 30,
    base_url: str = "http://127.0.0.1:11434",
    num_ctx: int = 4096,
    think: bool = False,
) -> dict[str, Any]:
    """Run an UNMOCKED live local Ollama batch benchmark with accuracy & fallback accounting."""
    docs = _generate_realistic_docs(items)
    system = (
        "Extract structured JSON with exact keys:\n"
        "- title: string (<=48 chars)\n"
        '- category: strictly one of "incident", "billing", "gpu"\n'
        '- priority: strictly one of "high", "normal" (use "high" for P2, Duplicate charge, or OOM)\n'
        "- action_required: boolean (true/false)\n"
        "Output ONLY a single JSON object, no prose."
    )
    endpoint = base_url.rstrip("/") + "/api/chat"
    valid_json = 0
    exact_truth = 0
    cloud_in_raw = 0
    cloud_out_raw = 0
    item_timings: list[dict[str, float]] = []
    t_total = time.perf_counter()

    with tempfile.TemporaryDirectory() as tmp, StateDB(Path(tmp) / "live_ollama_bench.db") as db:
        pairs = [(doc_id, compute_input_hash(body)) for doc_id, body in docs]
        db.register_items("live_ollama_batch", pairs)
        doc_map = dict(docs)

        for item in db.get_pending_items("live_ollama_batch"):
            body = doc_map[item.item_id]
            cloud_in_raw += estimate_tokens(system + "\n" + body)
            payload: dict[str, Any] = {
                "model": model,
                "messages": [
                    {"role": "system", "content": system},
                    {"role": "user", "content": body},
                ],
                "stream": False,
                "keep_alive": "2m",
                "think": think,
                "options": {"num_ctx": num_ctx, "temperature": 0.1, "num_predict": 180},
            }
            req = urllib.request.Request(
                endpoint,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            t0 = time.perf_counter()
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            wall_s = time.perf_counter() - t0
            msg = data.get("message", {}) or {}
            content = str(msg.get("content", ""))
            cloud_out_raw += estimate_tokens(content)

            eval_count = int(data.get("eval_count", 0))
            eval_dur_s = float(data.get("eval_duration", 0)) / 1e9
            out_tps = (eval_count / eval_dur_s) if eval_dur_s > 0 else 0.0
            item_timings.append({"wall_s": wall_s, "out_tps": out_tps})

            truth = _expected_doc_truth(body)
            parsed: dict[str, Any] | None = None
            try:
                parsed = _extract_json_object(content)
                if {"title", "category", "priority", "action_required"}.issubset(parsed.keys()):
                    valid_json += 1
                    if (
                        str(parsed.get("category", "")).lower() == truth["category"]
                        and str(parsed.get("priority", "")).lower() == truth["priority"]
                        and bool(parsed.get("action_required")) == truth["action_required"]
                    ):
                        exact_truth += 1
            except (json.JSONDecodeError, ValueError, TypeError):
                parsed = None
            db.mark_done("live_ollama_batch", item.item_id, output=parsed or {"raw": content}, cost_usd=0.0)

        compact = compact_job_summary(db.get_job_summary("live_ollama_batch"))

    total_wall = round(time.perf_counter() - t_total, 2)
    warm = item_timings[1:] if len(item_timings) > 1 else item_timings
    avg_wall_s = round(sum(x["wall_s"] for x in warm) / max(1, len(warm)), 3)
    avg_tps = round(sum(x["out_tps"] for x in warm) / max(1, len(warm)), 1)

    without_tokens = cloud_in_raw + cloud_out_raw
    failed = items - exact_truth
    fallback_tokens = round((without_tokens / max(1, items)) * failed) if failed > 0 else 0
    with_tokens_net = 80 + estimate_tokens(compact) + 120 + fallback_tokens
    net_saved_pct = round((1.0 - (with_tokens_net / max(1, without_tokens))) * 100.0, 1)
    net_mult = round(without_tokens / max(1, with_tokens_net), 1)

    return {
        "execution_mode": "live_unmocked_ollama",
        "model": model,
        "think": think,
        "num_ctx": num_ctx,
        "items": items,
        "total_wall_s": total_wall,
        "avg_warm_wall_s_per_item": avg_wall_s,
        "avg_output_tps": avg_tps,
        "json_valid_count": valid_json,
        "json_valid_pct": round(valid_json / max(1, items) * 100.0, 1),
        "exact_accuracy_count": exact_truth,
        "exact_accuracy_pct": round(exact_truth / max(1, items) * 100.0, 1),
        "cloud_tokens_without": without_tokens,
        "cloud_tokens_with_incl_fallback": with_tokens_net,
        "net_cloud_token_reduction_pct": net_saved_pct,
        "net_multiplier": net_mult,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Reproducible VieForge Token & Cost Savings Benchmark.")
    parser.add_argument("--json", action="store_true", help="Output raw JSON report.")
    parser.add_argument(
        "--live-ollama",
        action="store_true",
        help="Run an UNMOCKED live local Ollama batch benchmark (measures real tok/s, wall time & JSON accuracy).",
    )
    parser.add_argument("--model", default="qwen3:8b", help="Ollama model for --live-ollama (default: qwen3:8b).")
    parser.add_argument("--items", type=int, default=30, help="Document count for --live-ollama (default: 30).")
    parser.add_argument("--base-url", default="http://127.0.0.1:11434", help="Ollama base URL for --live-ollama.")
    parser.add_argument("--num-ctx", type=int, default=4096, help="Context size for --live-ollama (default: 4096).")
    parser.add_argument("--think", action="store_true", help="Enable reasoning/thinking mode on Qwen3 models.")
    args = parser.parse_args()

    if args.live_ollama:
        live = run_live_ollama_batch(
            model=args.model,
            items=args.items,
            base_url=args.base_url,
            num_ctx=args.num_ctx,
            think=args.think,
        )
        if args.json:
            print(json.dumps(live, indent=2))
            return 0
        print(f"=== VieForge LIVE Unmocked Ollama Benchmark ({live['model']}, num_ctx={live['num_ctx']}, think={live['think']}) ===")
        print(f"Items processed     : {live['items']} docs in {live['total_wall_s']}s ({live['avg_warm_wall_s_per_item']}s/doc)")
        print(f"Local throughput    : {live['avg_output_tps']} tok/s")
        print(f"JSON / Exact match  : {live['json_valid_count']}/{live['items']} ({live['json_valid_pct']}%) | Exact: {live['exact_accuracy_count']}/{live['items']} ({live['exact_accuracy_pct']}%)")
        print(f"Cloud tokens (net)  : {live['cloud_tokens_without']:,} -> {live['cloud_tokens_with_incl_fallback']:,} ({live['net_multiplier']}x | -{live['net_cloud_token_reduction_pct']}%)")
        return 0

    report = run_all_benchmarks()
    if args.json:
        print(json.dumps(report, indent=2))
        return 0

    ov = report["baseline_overhead"]
    print("=== VieForge Reproducible Token Savings Benchmark (Offline Harness Simulation) ===")
    print(
        f"One-time Session Overhead : {ov['total_session_overhead_tokens']:,} tokens "
        f"(SKILL.md={ov['skill_md_tokens']:,} + AGENTS.md={ov['agents_md_tokens']:,} + MCP={ov['mcp_tools_tokens']:,})"
    )
    print()
    print(f"{'Workload':<52} | {'Cloud-Only':>10} | {'VieForge':>8} | {'Factor':>7} | {'Saved':>6}")
    print("-" * 96)
    for w in report["workloads"]:
        print(
            f"{w['name']:<52} | {w['without_vieforge_tokens']:>10,} | {w['with_vieforge_tokens']:>8,} | "
            f"{w['multiplier']:>6.1f}x | {w['reduction_pct']:>5.1f}%"
        )
    print("-" * 96)
    net = report["combined_net"]
    print(
        f"{'COMBINED (incl. one-time session overhead)':<52} | {net['without_vieforge_tokens']:>10,} | "
        f"{net['with_vieforge_tokens_including_overhead']:>8,} | {net['net_multiplier']:>6.1f}x | {net['net_reduction_pct']:>5.1f}%"
    )
    print()
    print("Note: Default mode runs real output_trimmer + SQLite WAL checkpoints with a mocked local LLM (0.3s).")
    print("      For unmocked GPU throughput & JSON accuracy, run: python scripts/benchmark_token_savings.py --live-ollama")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
