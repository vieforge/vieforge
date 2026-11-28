#!/usr/bin/env python3
"""CLI for VieForge VCR Replay cassettes (`vieforge vcr inspect|verify`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.vcr_replay import VCRCassette, verify_cassette_file


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="vieforge vcr",
        description="Inspect or verify offline $0 VCR replay cassettes (100% Python stdlib).",
    )
    sub = parser.add_subparsers(dest="action", required=True)

    p_ins = sub.add_parser("inspect", help="Show cassette statistics and recorded fingerprints")
    p_ins.add_argument("--cassette", required=True, help="Path to cassette JSON file")
    p_ins.add_argument("--json", action="store_true", dest="as_json")

    p_ver = sub.add_parser("verify", help="Verify cassette integrity and zero secret leaks")
    p_ver.add_argument("--cassette", required=True, help="Path to cassette JSON file")

    args = parser.parse_args(argv)
    cpath = Path(args.cassette)

    if args.action == "inspect":
        if not cpath.exists():
            print(json.dumps({"error": f"Cassette not found: {cpath}"}), file=sys.stderr)
            return 1
        cassette = VCRCassette(cpath, mode="replay")
        stats = cassette.stats()
        if args.as_json:
            print(json.dumps(stats, indent=2, ensure_ascii=False))
        else:
            print(f"VCR Cassette: {stats['cassette_path']}")
            print(
                f"  Interactions: {stats['interactions']} | "
                f"Tokens saved/replay: {stats['estimated_tokens_saved_per_replay']}"
            )
        return 0

    if args.action == "verify":
        res = verify_cassette_file(cpath)
        print(json.dumps(res, indent=2, ensure_ascii=False))
        return 0 if res.get("passed") else 1

    return 2


if __name__ == "__main__":
    raise SystemExit(main())
