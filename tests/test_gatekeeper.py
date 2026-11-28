"""Regression tests for Tier-3 Untrusted Payload Gatekeeper & User Plan Capability Gate."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from core.capability_gate import (
    check_capability,
    evaluate_chat_quality_health,
    recommend_model_for_task,
    resolve_user_plan,
)
from core.gatekeeper import Tier3Gatekeeper, compute_payload_sha256


def _envelope(
    *,
    task_id: str = "task_20261128_01",
    tier: str = "standard_mid",
    ptype: str = "REGISTRY_UPSERT",
    target: str = "edit_compiler",
    payload: dict | None = None,
) -> dict:
    body = payload if payload is not None else {"scale": 1.2, "duration_frames": 24, "target_lufs": -14.0}
    return {
        "task_id": task_id,
        "source_model_tier": tier,
        "payload_type": ptype,
        "target_module": target,
        "checksum_sha256": compute_payload_sha256(body),
        "payload": body,
    }


class TestTier3Gatekeeper(unittest.TestCase):
    def test_user_plan_profiles_free_pro_ultra_recommendations(self) -> None:
        free_p = resolve_user_plan("free")
        pro_p = resolve_user_plan("pro")
        ultra_p = resolve_user_plan("ultra")
        self.assertEqual(free_p.mode_name, "SAFE_SLOT_FILL")
        self.assertEqual(pro_p.mode_name, "BALANCED_BUILDER")
        self.assertEqual(ultra_p.mode_name, "ARCHITECT_MAX")

        # Free user blocked from ARCHITECT_PATCH, guided to upgrade or use SLOT_FILL
        rec_free = recommend_model_for_task("free", "ARCHITECT_PATCH")
        self.assertEqual(rec_free["recommended_tier"], "blocked_upgrade_or_slot_fill")
        rec_pro = recommend_model_for_task("pro", "ARCHITECT_PATCH")
        self.assertIn("gemini-pro", rec_pro["recommended_models"])
        rec_ultra = recommend_model_for_task("ultra", "ARCHITECT_PATCH")
        self.assertIn("gemini-ultra-thinking", rec_ultra["recommended_models"])

        # Quality health warning when first-pass rate drops below 60% on Pro
        warn = evaluate_chat_quality_health(48.0, "pro")
        self.assertFalse(warn["healthy"])
        self.assertEqual(warn["status"], "LOW_QUALITY_WARNING")

    def test_rejects_architect_patch_from_free_low(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gk = Tier3Gatekeeper(db_path=Path(tmp) / "gk.sqlite", staging_dir=Path(tmp) / "staged")
            env = _envelope(
                tier="free_low",
                ptype="ARCHITECT_PATCH",
                payload={"python_code": "def ok():\n    return 1\n"},
            )
            res = gk.validate_and_stage(env)
            self.assertFalse(res.accepted)
            self.assertTrue(any(v.code == "403_CAPABILITY_DENIED" for v in res.violations))

            # Free tier CAN safely perform SLOT_FILL
            cap_slot = check_capability("free_low", "SLOT_FILL")
            self.assertTrue(cap_slot.allowed)

    def test_rejects_poisoned_physical_bounds_and_placeholders(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gk = Tier3Gatekeeper(db_path=Path(tmp) / "gk.sqlite", staging_dir=Path(tmp) / "staged")
            env = _envelope(
                tier="standard_mid",
                ptype="REGISTRY_UPSERT",
                payload={"scale": 5.0, "target_lufs": 0.0, "note": "TODO"},
            )
            res = gk.validate_and_stage(env)
            self.assertFalse(res.accepted)
            codes = {v.code for v in res.violations}
            self.assertIn("PHYSICAL_BOUNDS_VIOLATION", codes)
            self.assertIn("PLACEHOLDER_VALUE", codes)

    def test_rejects_agpl_dependency_and_os_mutation(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            ws = Path(tmp) / "ws"
            ws.mkdir()
            gk = Tier3Gatekeeper(
                db_path=Path(tmp) / "gk.sqlite",
                staging_dir=Path(tmp) / "staged",
                workspace_root=ws,
            )
            env_agpl = _envelope(
                task_id="task_agpl",
                tier="architect_pro",
                ptype="ARCHITECT_PATCH",
                payload={"requirements": "PyMuPDF==1.24.0 # AGPL-3.0"},
            )
            r1 = gk.validate_and_stage(env_agpl)
            self.assertFalse(r1.accepted)
            self.assertTrue(any(v.layer == "layer3_policy_linter" for v in r1.violations))

            env_os = _envelope(
                task_id="task_os",
                tier="architect_pro",
                ptype="ARCHITECT_PATCH",
                payload={"cmd": "netsh interface ip set address", "python_code": "import winreg\n"},
            )
            r2 = gk.validate_and_stage(env_os)
            self.assertFalse(r2.accepted)
            codes = {v.code for v in r2.violations}
            self.assertIn("NETWORK_MUTATION", codes)
            self.assertIn("WINDOWS_REGISTRY", codes)

            # Blocks eval/exec/__import__/os.system and Pro > 5 files cap
            env_rce = _envelope(
                task_id="task_rce",
                tier="architect_pro",
                ptype="ARCHITECT_PATCH",
                payload={"python_code": "import os\neval('1+1')\nos.system('whoami')\n"},
            )
            r3 = gk.validate_and_stage(env_rce)
            self.assertFalse(r3.accepted)
            codes3 = {v.code for v in r3.violations}
            self.assertIn("AST_DANGEROUS_CALL", codes3)
            self.assertIn("AST_DANGEROUS_OS_CALL", codes3)

            env_too_many = _envelope(
                task_id="task_many_files",
                tier="standard_mid",
                ptype="ARCHITECT_PATCH",
                payload={"files": {f"f{i}.py": f"x = {i}\n" for i in range(6)}},
            )
            r4 = gk.validate_and_stage(env_too_many)
            self.assertFalse(r4.accepted)
            self.assertTrue(any(v.code == "MAX_FILES_PER_PATCH_EXCEEDED" for v in r4.violations))

            # Blocks aliased imports, from-imports, files-key path traversal, and bool-as-scale
            r5 = gk.validate_and_stage(
                _envelope(
                    task_id="task_alias",
                    tier="architect_pro",
                    ptype="ARCHITECT_PATCH",
                    payload={"python_code": "import os as _o\nfrom os import system\n_o.system('id')\nsystem('id')\n"},
                )
            )
            self.assertFalse(r5.accepted)
            r6 = gk.validate_and_stage(
                _envelope(
                    task_id="task_ftrav",
                    tier="architect_pro",
                    ptype="ARCHITECT_PATCH",
                    payload={"files": {"../../evil.py": "x = 1\n"}},
                )
            )
            self.assertFalse(r6.accepted)
            r7 = gk.validate_and_stage(
                _envelope(task_id="task_bool", tier="standard_mid", ptype="REGISTRY_UPSERT", payload={"scale": True})
            )
            self.assertFalse(r7.accepted)

    def test_circuit_breaker_trips_after_two_consecutive_failures(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            gk = Tier3Gatekeeper(db_path=Path(tmp) / "gk.sqlite", staging_dir=Path(tmp) / "staged")
            bad = _envelope(task_id="task_loop_01", tier="standard_mid", payload={"scale": 9.9})

            first = gk.validate_and_stage(bad)
            self.assertEqual(first.status, "REJECTED")
            self.assertFalse(first.circuit_open)
            self.assertEqual(first.consecutive_failures, 1)

            second = gk.validate_and_stage(bad)
            self.assertEqual(second.status, "CIRCUIT_OPEN")
            self.assertTrue(second.circuit_open)
            self.assertEqual(second.consecutive_failures, 2)
            self.assertIsNotNone(second.fallback_action)

            # Even a valid payload on the same tripped task is blocked until reset
            good = _envelope(task_id="task_loop_01", tier="standard_mid", payload={"scale": 1.1})
            third = gk.validate_and_stage(good)
            self.assertEqual(third.status, "CIRCUIT_OPEN")

            gk.reset_circuit("task_loop_01")
            fourth = gk.validate_and_stage(good)
            self.assertTrue(fourth.accepted)
            self.assertEqual(fourth.status, "ACCEPTED")
            self.assertTrue(Path(fourth.staged_path or "").exists())


if __name__ == "__main__":
    unittest.main()
