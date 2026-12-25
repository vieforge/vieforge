"""Fitness tests locking clean-room MIT factory contracts, slim AGENTS.md,
anti-xfail test hygiene, and step auditor pytest output parsing.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from core.step_auditor import _parse_pytest_counts
from scripts.pre_push_check import check_test_hygiene

REPO_ROOT = Path(__file__).resolve().parent.parent
CJK_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]")
WINDOWS_DRIVE_PATH_RE = re.compile(r"(?:^|[\s'\"`])[A-Za-z]:\\")
UNIX_HOME_PATH_RE = re.compile(r"(?:^|[\s'\"`])/(?:Users|home)/[^\s'\"`]+")
DONE_STATUSES = frozenset({"passing", "pass", "done", "completed"})


def _norm_tokens(text: str) -> set[str]:
    cleaned = re.sub(r"[^\w\s]", " ", text.lower(), flags=re.UNICODE)
    return {tok for tok in cleaned.split() if len(tok) >= 3}


def test_agents_md_stays_ultra_slim_and_clean() -> None:
    agents_path = REPO_ROOT / "AGENTS.md"
    assert agents_path.is_file(), "AGENTS.md must exist at repository root"
    text = agents_path.read_text(encoding="utf-8")
    lines = text.splitlines()
    assert len(lines) <= 60, f"AGENTS.md exceeded ultra-slim 60-line cap ({len(lines)} lines)"
    assert not CJK_RE.search(text), "AGENTS.md must contain zero CJK characters"


def test_clean_room_factory_pack_contracts_and_firewall() -> None:
    spec_path = REPO_ROOT / "factory" / "SPEC_1_PAGE.md"
    feature_path = REPO_ROOT / "factory" / "feature_list.json"
    check_path = REPO_ROOT / "factory" / "check.md"
    proof_path = REPO_ROOT / "factory" / "PROOF_30S_LATEST.md"

    for path in (spec_path, feature_path, check_path, proof_path):
        assert path.is_file(), f"Missing clean-room factory contract: {path.relative_to(REPO_ROOT)}"
        raw = path.read_text(encoding="utf-8")
        assert raw.strip(), f"Factory contract must not be empty: {path.name}"
        assert not CJK_RE.search(raw), f"CJK bleed detected in {path.name}"
        assert not WINDOWS_DRIVE_PATH_RE.search(raw), f"Private Windows path leaked into {path.name}"
        assert not UNIX_HOME_PATH_RE.search(raw), f"Private Unix home path leaked into {path.name}"

    proof_raw = proof_path.read_text(encoding="utf-8")
    assert "PASS" in proof_raw, "PROOF_30S_LATEST.md must record an explicit PASS verdict"
    assert "100% MIT" in proof_raw, "PROOF_30S_LATEST.md must assert clean-room MIT posture"

    # Verify check.md first non-empty line starts with 'pass' or 'fail:'
    first_line = next((ln.strip() for ln in check_path.read_text(encoding="utf-8").splitlines() if ln.strip()), "")
    low = first_line.lower()
    assert low == "pass" or low.startswith("pass ") or low.startswith("pass:") or low.startswith("fail:"), (
        f"factory/check.md first line must start with 'pass' or 'fail:', got: {first_line!r}"
    )

    # Verify feature_list.json rolling-wave schema v2.0 & forbidden_early_scope isolation
    data = json.loads(feature_path.read_text(encoding="utf-8"))
    assert data.get("schema_version") == "2.0"
    active_batch = data.get("active_batch")
    assert isinstance(active_batch, dict)
    max_pending = int(active_batch.get("max_active_pending", 6))
    assert 1 <= max_pending <= 6

    features = data.get("features")
    assert isinstance(features, list) and len(features) > 0
    pending = [f for f in features if str(f.get("status", "")).lower() not in DONE_STATUSES]
    assert len(pending) <= max_pending, f"Pending features ({len(pending)}) exceed rolling-wave cap ({max_pending})"

    forbidden = [str(item).strip() for item in data.get("forbidden_early_scope", []) if str(item).strip()]
    assert len(forbidden) > 0, "forbidden_early_scope must explicitly guard out-of-scope work"

    for feat in pending:
        combined = f"{feat.get('title', '')} {feat.get('notes', '')}"
        combined_low = combined.lower()
        combined_tokens = _norm_tokens(combined)
        for forb in forbidden:
            assert forb.lower() not in combined_low, f"Pending feature {feat.get('id')} collides with forbidden scope: {forb}"
            forb_tokens = _norm_tokens(forb)
            if len(forb_tokens) >= 2:
                overlap = len(forb_tokens & combined_tokens)
                assert overlap < max(2, len(forb_tokens) - 1), (
                    f"Pending feature {feat.get('id')} overlaps forbidden scope '{forb}' ({overlap} tokens)"
                )


def test_pre_push_hygiene_blocks_theater_and_xfail(tmp_path: Path) -> None:
    tests_dir = tmp_path / "tests"
    tests_dir.mkdir()

    # 1. Clean test passes with 0 findings
    (tests_dir / "test_clean.py").write_text(
        "def test_ok() -> None:\n    result = 2 + 2\n    assert result == 4\n",
        encoding="utf-8",
    )
    assert check_test_hygiene(tests_dir) == []

    # 2. Theater patterns (assert True, time.sleep, silent except, xfail decorator & call) must all be caught
    (tests_dir / "test_bad_patterns.py").write_text(
        "import time\n"
        "import pytest\n\n"
        "@pytest.mark.xfail(reason='hide failure')\n"
        "def test_decorated_xfail() -> None:\n"
        "    assert 1 == 2\n\n"
        "@pytest.mark.xfail\n"
        "def test_bare_xfail() -> None:\n"
        "    assert 1 == 2\n\n"
        "def test_runtime_xfail() -> None:\n"
        "    pytest.xfail('skip')\n"
        "    assert 1 == 1\n\n"
        "def test_theater() -> None:\n"
        "    time.sleep(0.01)\n"
        "    try:\n"
        "        x = 1\n"
        "    except Exception:\n"
        "        pass\n"
        "    assert True\n",
        encoding="utf-8",
    )
    findings = check_test_hygiene(tests_dir)
    joined = "\n".join(findings)
    assert "ASSERTIONLESS_TEST" in joined
    assert "HARDCODED_SLEEP" in joined
    assert "SILENT_EXCEPT_PASS" in joined
    assert joined.count("UNAPPROVED_XFAIL") == 3


def test_parse_pytest_counts_fail_closed() -> None:
    assert _parse_pytest_counts("42 passed in 1.23s", 0) == (42, 42)
    assert _parse_pytest_counts("10 passed, 2 failed in 0.8s", 1) == (10, 12)
    assert _parse_pytest_counts("5 passed, 1 error in 0.5s", 2) == (5, 6)
    # Non-zero exit code with unparseable output must fail closed (0 passed, 1 total)
    assert _parse_pytest_counts("INTERNALERROR> collection crashed", 3) == (0, 1)


def test_feature_list_evidence_paths_and_doc_sync() -> None:
    data = json.loads((REPO_ROOT / "factory" / "feature_list.json").read_text(encoding="utf-8"))
    for feat in data.get("features", []):
        ev = str(feat.get("evidence_path", "")).strip()
        assert ev, f"Feature {feat.get('id')} missing evidence_path"
        assert (REPO_ROOT / ev).exists(), f"Feature {feat.get('id')} broken evidence_path: {ev}"

    demo_script = (REPO_ROOT / "docs" / "DEMO_SCRIPT_45S.md").read_text(encoding="utf-8")
    assert "< 1 s" not in demo_script, "DEMO_SCRIPT_45S.md must state honest '< 2 s' runtime"
    assert "< 2 s" in demo_script

    gitignore = (REPO_ROOT / ".gitignore").read_text(encoding="utf-8").splitlines()
    assert "reports/" in {ln.strip() for ln in gitignore}, ".gitignore must ignore reports/"

    readme_ja = (REPO_ROOT / "README.ja.md").read_text(encoding="utf-8")
    assert "Operating Kit" in readme_ja and "$79" in readme_ja and "$199" in readme_ja

    website_html = (REPO_ROOT / "website" / "index.html").read_text(encoding="utf-8")
    assert "Operating Kit" in website_html and "$79" in website_html and "$199" in website_html
