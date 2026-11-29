"""Regression tests for Telemetry Reset, Immutable Archive (SQLite + CSV) & 8 Rollup KPIs."""

from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from core.telemetry import CSV_HEADERS, TelemetryStore


class TestTelemetryResetAndArchive(unittest.TestCase):
    def test_archive_and_reset_persists_kpis_to_sqlite_and_csv_then_zeros_live(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_p = Path(tmp) / "metrics.db"
            csv_p = Path(tmp) / "logs" / "telemetry_history_log.csv"
            store = TelemetryStore(db_path=db_p, csv_path=csv_p)

            store.record_metrics(
                tasks=10,
                tier0_calls=6,
                tier05_calls=2,
                tier1_calls=1,
                tier2_calls=1,
                tokens_saved_estimated=25000,
                tokens_consumed_cloud=5000,
                completed_shots=5,
                tier3_valid_first_try=4,
                total_tier3_responses=5,
                poisoned_payloads_blocked=2,
                circuit_breaker_trips=1,
                execution_time_sec=12.5,
            )

            rep = store.archive_and_reset(reason="End of Episode 01 benchmark", declared_plan="pro")
            self.assertEqual(rep.status, "RESET_COMPLETE")
            self.assertIsNotNone(rep.archive)
            arc = rep.archive
            assert arc is not None
            self.assertEqual(arc.local_offload_rate_pct, 80.0)
            self.assertEqual(arc.net_tokens_saved, 20000)
            self.assertAlmostEqual(arc.estimated_cost_saved_usd, 0.1, places=4)
            self.assertEqual(arc.avg_tokens_per_shot, 1000.0)
            self.assertEqual(arc.tier3_first_pass_rate_pct, 80.0)
            self.assertEqual(arc.poisoned_payloads_blocked, 2)
            self.assertEqual(arc.circuit_breaker_trips, 1)
            self.assertAlmostEqual(arc.avg_task_latency_sec, 1.25, places=3)

            # Live counters are zeroed while schema intact
            after = store.get_active()
            self.assertTrue(after.is_all_zero)
            self.assertEqual(after.total_tasks_processed, 0)
            self.assertEqual(after.total_execution_time_sec, 0.0)

            # SQLite archive history has exact record
            history = store.get_archive_history(limit=5)
            self.assertEqual(len(history), 1)
            self.assertEqual(history[0].archive_id, arc.archive_id)

            # CSV file has headers + 1 row matching exact values
            self.assertTrue(csv_p.exists())
            with csv_p.open("r", encoding="utf-8", newline="") as fh:
                rows = list(csv.DictReader(fh))
            self.assertEqual(len(rows), 1)
            self.assertEqual(tuple(rows[0].keys()), CSV_HEADERS)
            self.assertEqual(rows[0]["reset_reason"], "End of Episode 01 benchmark")
            self.assertEqual(float(rows[0]["local_offload_rate_pct"]), 80.0)

            # Consecutive reset when already zero returns STATUS_ALREADY_ZERO and does NOT add empty CSV row
            second = store.archive_and_reset(reason="Duplicate reset")
            self.assertEqual(second.status, "STATUS_ALREADY_ZERO")
            self.assertIsNone(second.archive)
            with csv_p.open("r", encoding="utf-8", newline="") as fh:
                rows_after = list(csv.DictReader(fh))
            self.assertEqual(len(rows_after), 1)

    def test_atomic_rollback_if_archive_csv_write_fails(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_p = Path(tmp) / "metrics.db"
            csv_p = Path(tmp) / "logs" / "telemetry_history_log.csv"
            store = TelemetryStore(db_path=db_p, csv_path=csv_p)
            store.record_metrics(tasks=4, tier0_calls=4, tokens_saved_estimated=4000)

            with (
                mock.patch.object(store, "_append_csv_row", side_effect=OSError("disk full")),
                self.assertRaises(OSError),
            ):
                store.archive_and_reset(reason="Should rollback")

            # Active counters MUST NOT be wiped on archive failure
            still_alive = store.get_active()
            self.assertEqual(still_alive.total_tasks_processed, 4)
            self.assertEqual(still_alive.tokens_saved_estimated, 4000)
            self.assertEqual(store.get_archive_history(limit=10), [])

    def test_csv_formula_injection_is_neutralized(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            db_p = Path(tmp) / "metrics.db"
            csv_p = Path(tmp) / "logs" / "hist.csv"
            store = TelemetryStore(db_path=db_p, csv_path=csv_p)
            store.record_metrics(tasks=1, tier0_calls=1)
            rep = store.archive_and_reset(reason="=CMD|' /C calc'!A0")
            self.assertEqual(rep.status, "RESET_COMPLETE")
            raw_csv = csv_p.read_text(encoding="utf-8")
            self.assertNotIn(",=CMD|", raw_csv)
            self.assertIn("'=CMD|", raw_csv)

    def test_verify_telemetry_integrity_flags_unmeasured_host_ide_and_thinking_illusion(self) -> None:
        from core.telemetry import ActiveTelemetry, verify_telemetry_integrity

        # Case 1: Bridge-only counter without host IDE observation -> HIGH illusion risk
        active = ActiveTelemetry(tokens_saved_estimated=5000, tokens_consumed_cloud=0)
        rep = verify_telemetry_integrity(active)
        self.assertEqual(rep["illusion_risk"], "HIGH")
        self.assertFalse(rep["safe_to_claim_total_machine_usage"])
        self.assertTrue(any("UNMEASURED_HOST_IDE_CONTEXT" in w for w in rep["warnings"]))
        self.assertTrue(any("EXCLUDES_HIDDEN_THINKING_TOKENS" in w for w in rep["warnings"]))

        # Case 2: Host IDE observed usage >> VieForge tracked cloud tokens -> blindspot detected
        active2 = ActiveTelemetry(tokens_saved_estimated=2000, tokens_consumed_cloud=500)
        rep2 = verify_telemetry_integrity(active2, host_ide_tokens_observed=300000)
        self.assertEqual(rep2["illusion_risk"], "HIGH")
        self.assertTrue(any("HOST_IDE_BLINDSPOT_DETECTED" in w for w in rep2["warnings"]))

        # Case 3: Full visibility (both host IDE and thinking tokens accounted for) -> LOW risk
        rep3 = verify_telemetry_integrity(
            active2,
            host_ide_tokens_observed=600,
            includes_hidden_thinking_tokens=True,
        )
        self.assertEqual(rep3["illusion_risk"], "LOW")
        self.assertTrue(rep3["safe_to_claim_total_machine_usage"])
        self.assertEqual(rep3["warnings"], [])


if __name__ == "__main__":
    unittest.main()
