#!/usr/bin/env python3
"""CLI for VieForge Tier-3 Untrusted Payload Gatekeeper & User Plan Advisor (100% stdlib)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.capability_gate import USER_PLAN_PRESETS, recommend_model_for_task, resolve_user_plan
from core.gatekeeper import Tier3Gatekeeper


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge gatekeeper",
        description="Tier-3 Untrusted Payload Gatekeeper & User Plan Model Advisor (0-token, stdlib).",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_check = sub.add_parser("check", help="Validate and stage an inbound Tier-3 envelope JSON file")
    p_check.add_argument("--file", required=True, help="Path to envelope JSON file")
    p_check.add_argument("--db", default=None, help="Optional circuit-breaker SQLite DB path")
    p_check.add_argument("--staging-dir", default=None, help="Optional staging directory")
    p_check.add_argument("--workspace-root", default=None, help="Optional workspace root boundary")
    p_check.add_argument("--ffmpeg-probe", action="store_true", help="Run 1s FFmpeg null-sink filter probe")

    p_plan = sub.add_parser("plan", help="Inspect recommended model tiers & permissions for free/pro/ultra plans")
    p_plan.add_argument("--tier", default="all", help="free | pro | ultra | all")
    p_plan.add_argument("--task", default=None, help="Optional payload type (SLOT_FILL|REGISTRY_UPSERT|ARCHITECT_PATCH)")
    p_plan.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output")

    args = parser.parse_args(argv)

    if args.action == "check":
        gk = Tier3Gatekeeper(
            db_path=args.db,
            staging_dir=args.staging_dir,
            workspace_root=args.workspace_root,
            run_ffmpeg_probe=args.ffmpeg_probe,
        )
        res = gk.validate_and_stage(Path(args.file))
        print(json.dumps(res.to_dict(), indent=2, ensure_ascii=False))
        return 0 if res.accepted else 1

    if args.action == "plan":
        if args.tier == "all":
            payload = {k: v.to_dict() for k, v in USER_PLAN_PRESETS.items()}
        elif args.task:
            payload = recommend_model_for_task(args.tier, args.task)
        else:
            payload = resolve_user_plan(args.tier).to_dict()
        if args.as_json:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        else:
            print(json.dumps(payload, indent=2, ensure_ascii=False))
        return 0

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
