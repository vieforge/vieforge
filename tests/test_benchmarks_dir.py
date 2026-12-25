"""Tests for the 1-command `benchmarks/` suite and Open-Core / Principles docs."""

from __future__ import annotations

import ast
import json
import re
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
STDLIB_MODULES = set(getattr(sys, "stdlib_module_names", set())) | {"__future__"}
PRIVATE_LEAK_RE = re.compile(
    r"[\w.+-]+@gmail\.com|[A-Za-z]:\\|/(?:Users|home)/[^\s'\"`]+",
    re.I,
)
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")


def test_benchmarks_run_single_command_json_and_honesty() -> None:
    proc = subprocess.run(
        [sys.executable, "benchmarks/run_benchmarks.py", "--json"],
        cwd=str(REPO_ROOT),
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=30,
        check=False,
    )
    assert proc.returncode == 0, proc.stderr
    data = json.loads(proc.stdout)
    assert data["license"] == "MIT"
    assert data["core_dependencies"] == 0
    assert data["wall_time_ms"] < 30000

    mb = data["real_stdlib_microbenchmarks"]
    assert mb["trimmer_10k_lines"]["lines"] == 10000
    assert mb["trimmer_10k_lines"]["reduction_pct"] >= 90.0
    assert mb["trimmer_10k_lines"]["failure_preserved"] is True
    assert mb["statedb_1k_resume"]["resumed_count"] == 400
    assert mb["statedb_1k_resume"]["duplicate_runs"] == 0
    assert mb["secret_redaction"]["all_redacted"] is True

    baseline_path = REPO_ROOT / "benchmarks" / "baseline.json"
    assert baseline_path.is_file(), "benchmarks/baseline.json baseline snapshot must exist"
    baseline_raw = baseline_path.read_text(encoding="utf-8")
    assert not PRIVATE_LEAK_RE.search(baseline_raw)
    assert not CJK_RE.search(baseline_raw)
    baseline = json.loads(baseline_raw)
    assert baseline["real_stdlib_microbenchmarks"]["trimmer_10k_lines"]["lines"] == 10000

    sim = data["token_savings_simulation"]
    assert "mocked local LLM" in sim["execution_mode"]
    assert sim["baseline_overhead"]["total_session_overhead_tokens"] <= 1500
    assert sim["combined_net"]["net_multiplier"] >= 15.0


def test_benchmarks_module_is_pure_stdlib() -> None:
    for py_file in sorted((REPO_ROOT / "benchmarks").glob("*.py")):
        tree = ast.parse(py_file.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    top = alias.name.split(".")[0]
                    assert top in STDLIB_MODULES or top in {"core", "scripts", "benchmarks"}, f"Non-stdlib import: {top}"
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                top = node.module.split(".")[0]
                assert top in STDLIB_MODULES or top in {"core", "scripts", "benchmarks"}, f"Non-stdlib import: {top}"


def test_new_docs_and_cockpit_config_contract_are_zero_leak() -> None:
    targets = [
        REPO_ROOT / "benchmarks" / "README.md",
        REPO_ROOT / "benchmarks" / "run_benchmarks.py",
        REPO_ROOT / "docs" / "FIVE_PRINCIPLES.md",
        REPO_ROOT / "docs" / "DEMO_SCRIPT_45S.md",
        REPO_ROOT / "docs" / "OPEN_CORE_COCKPIT_CONTRACT.md",
        REPO_ROOT / "config" / "cockpit.config.example.json",
    ]
    for path in targets:
        assert path.is_file(), f"Missing deliverable: {path}"
        text = path.read_text(encoding="utf-8")
        assert text.strip(), f"Empty deliverable: {path}"
        assert not PRIVATE_LEAK_RE.search(text), f"Leak detected in {path.name}"
        assert not CJK_RE.search(text), f"CJK bleed detected in {path.name}"

    cfg = json.loads((REPO_ROOT / "config" / "cockpit.config.example.json").read_text(encoding="utf-8"))
    assert cfg["supported_locales"] == ["en", "vi"]
    assert cfg["architecture_guardrails"]["max_lines_per_source_file"] == 500
    assert cfg["ux_pillars"]["one_thing_at_a_time"] is True
    assert cfg["one_way_door_brake"]["enabled"] is True
