#!/usr/bin/env python3
"""Zero-Dependency CycloneDX 1.6 SBOM CLI (`vieforge sbom`)."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core import __version__
from core.paths import ensure_utf8_stdio
from core.sbom_exporter import generate_cyclonedx_sbom, write_cyclonedx_sbom


def main(argv: list[str] | None = None) -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        prog="vieforge sbom",
        description="Generate a zero-dependency CycloneDX 1.6 JSON SBOM with license compliance attestation.",
    )
    parser.add_argument("--project", default=".", help="Project root directory (default: current directory).")
    parser.add_argument(
        "--out",
        "--output",
        dest="out",
        default="",
        help="Optional output file path (alias: --output; prints JSON to stdout if omitted).",
    )
    parser.add_argument(
        "--include-installed",
        action="store_true",
        help="Include installed Python environment distributions in `components`.",
    )
    ns = parser.parse_args(argv)

    root = Path(ns.project).expanduser().resolve()
    if ns.out:
        sbom = write_cyclonedx_sbom(
            root,
            Path(ns.out).expanduser().resolve(),
            include_installed_packages=ns.include_installed,
            tool_version=__version__,
        )
        props = {p["name"]: p["value"] for p in sbom["metadata"].get("properties", [])}
        print(
            json.dumps(
                {
                    "ok": True,
                    "output": str(Path(ns.out).expanduser().resolve()),
                    "specVersion": sbom["specVersion"],
                    "components": len(sbom["components"]),
                    "license_audit_passed": props.get("vieforge:license_audit_passed") == "true",
                },
                indent=2,
            )
        )
        return 0

    sbom = generate_cyclonedx_sbom(
        root,
        include_installed_packages=ns.include_installed,
        tool_version=__version__,
    )
    print(json.dumps(sbom, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
