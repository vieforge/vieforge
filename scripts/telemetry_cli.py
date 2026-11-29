#!/usr/bin/env python3
"""CLI for VieForge Telemetry Reset, Immutable Archive & 8 Rollup KPIs (100% stdlib)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.telemetry import TelemetryStore, compute_rollup_kpis, verify_telemetry_integrity


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge telemetry",
        description="View active metrics, archive & reset counters to 0, or inspect history.",
    )
    parser.add_argument("--db", default=None, help="Optional SQLite DB path")
    parser.add_argument("--csv", default=None, help="Optional CSV history path")
    sub = parser.add_subparsers(dest="action", required=True)

    p_st = sub.add_parser("status", help="Show active counters and live 8 rollup KPIs")
    p_st.add_argument("--json", action="store_true", dest="as_json")

    p_rs = sub.add_parser("reset", help="Archive current cycle to SQLite + CSV, then atomically reset to 0")
    p_rs.add_argument("--reason", default="manual_reset", help="Audit reason tag for this reset")
    p_rs.add_argument("--plan", default="pro", help="Declared user plan (free|pro|ultra) for quality health check")
    p_rs.add_argument("--json", action="store_true", dest="as_json")

    p_hi = sub.add_parser("history", help="Show immutable archived reset cycles")
    p_hi.add_argument("--limit", type=int, default=10)
    p_hi.add_argument("--json", action="store_true", dest="as_json")

    args = parser.parse_args(argv)
    store = TelemetryStore(db_path=args.db, csv_path=args.csv)

    if args.action == "status":
        active = store.get_active()
        kpis = compute_rollup_kpis(active)
        integrity = verify_telemetry_integrity(active)
        out = {
            "active": active.to_dict(),
            "rollup_kpis": kpis,
            "integrity_audit": integrity,
        }
        print(json.dumps(out, indent=2, ensure_ascii=False))
        return 0

    if args.action == "reset":
        rep = store.archive_and_reset(reason=args.reason, declared_plan=args.plan)
        if args.as_json:
            print(json.dumps(rep.to_dict(), indent=2, ensure_ascii=False))
        elif rep.status == "STATUS_ALREADY_ZERO":
            print("[TELEMETRY RESET] STATUS_ALREADY_ZERO — Bảng đo đang bằng 0, không tạo bản ghi rỗng.")
        else:
            a = rep.archive
            assert a is not None
            print(f"=== VIEFORGE TELEMETRY RESET COMPLETE ({a.archive_id}) ===")
            print(f"Lý do             : {a.reset_reason}")
            print(f"Gánh tải tại máy  : {a.local_offload_rate_pct:.1f}% | Thực tiết kiệm: {a.net_tokens_saved:,} tokens (~${a.estimated_cost_saved_usd:.4f})")
            print(f"Đạt chuẩn lần đầu : {a.tier3_first_pass_rate_pct:.1f}% | Gatekeeper chặn: {a.poisoned_payloads_blocked} | Cầu dao ngắt: {a.circuit_breaker_trips}")
            print(f"Độ trễ TB/tác vụ  : {a.avg_task_latency_sec:.3f}s | Token/cảnh: {a.avg_tokens_per_shot:.1f}")
            print(f"Sổ lưu bất biến   : {rep.csv_path}")
            if rep.chat_quality_health and not rep.chat_quality_health.get("healthy", True):
                print(f"[CẢNH BÁO] {rep.chat_quality_health['advice_vi']}")
        return 0

    if args.action == "history":
        rows = store.get_archive_history(limit=args.limit)
        if args.as_json:
            print(json.dumps([r.to_dict() for r in rows], indent=2, ensure_ascii=False))
        else:
            if not rows:
                print("(Chưa có lịch sử reset nào)")
            for r in rows:
                print(
                    f"- {r.archive_id} | {r.archived_at_utc[:19]} | {r.reset_reason} | "
                    f"offload={r.local_offload_rate_pct:.1f}% | saved=${r.estimated_cost_saved_usd:.4f} | "
                    f"pass1st={r.tier3_first_pass_rate_pct:.1f}% | blocks={r.poisoned_payloads_blocked}"
                )
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
