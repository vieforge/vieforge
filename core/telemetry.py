"""Telemetry Reset, Immutable Historical Archive & 8 Summary Rollup KPIs (100% Python stdlib, MIT Core).

Provides atomic reset of active telemetry counters back to 0 while guaranteeing that every
non-zero measurement cycle is durably archived into BOTH:
  1. SQLite table `telemetry_archive_logs` (`data/vieforge_metrics.db`)
  2. Tabular CSV log `logs/telemetry_history_log.csv` (directly openable in Excel/Calc)

If archive persistence fails, the active counters are rolled back untouched (atomic safety).
"""

from __future__ import annotations

import csv
import json
import os
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.capability_gate import evaluate_chat_quality_health
from core.paths import default_data_dir

DEFAULT_USD_PER_1K_SAVED_TOKENS = 0.005

CSV_HEADERS: tuple[str, ...] = (
    "archive_id",
    "archived_at_utc",
    "reset_reason",
    "cycle_duration_sec",
    "total_tasks_processed",
    "tier0_calls",
    "tier05_calls",
    "tier1_calls",
    "tier2_calls",
    "tokens_saved_estimated",
    "tokens_consumed_cloud",
    "completed_shots",
    "gatekeeper_blocks",
    "local_offload_rate_pct",
    "net_tokens_saved",
    "estimated_cost_saved_usd",
    "avg_tokens_per_shot",
    "tier3_first_pass_rate_pct",
    "poisoned_payloads_blocked",
    "circuit_breaker_trips",
    "avg_task_latency_sec",
)


@dataclass(frozen=True)
class ActiveTelemetry:
    total_tasks_processed: int = 0
    tier0_calls: int = 0
    tier05_calls: int = 0
    tier1_calls: int = 0
    tier2_calls: int = 0
    tokens_saved_estimated: int = 0
    tokens_consumed_cloud: int = 0
    completed_shots: int = 0
    tier3_valid_first_try: int = 0
    total_tier3_responses: int = 0
    poisoned_payloads_blocked: int = 0
    circuit_breaker_trips: int = 0
    total_execution_time_sec: float = 0.0
    last_reset_timestamp: str = ""

    @property
    def is_all_zero(self) -> bool:
        return (
            self.total_tasks_processed == 0
            and self.tier0_calls == 0
            and self.tier05_calls == 0
            and self.tier1_calls == 0
            and self.tier2_calls == 0
            and self.tokens_saved_estimated == 0
            and self.tokens_consumed_cloud == 0
            and self.poisoned_payloads_blocked == 0
            and self.circuit_breaker_trips == 0
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ArchiveRecord:
    archive_id: str
    archived_at_utc: str
    reset_reason: str
    cycle_duration_sec: float
    total_tasks_processed: int
    tier0_calls: int
    tier05_calls: int
    tier1_calls: int
    tier2_calls: int
    tokens_saved_estimated: int
    tokens_consumed_cloud: int
    completed_shots: int
    gatekeeper_blocks: int
    local_offload_rate_pct: float
    net_tokens_saved: int
    estimated_cost_saved_usd: float
    avg_tokens_per_shot: float
    tier3_first_pass_rate_pct: float
    poisoned_payloads_blocked: int
    circuit_breaker_trips: int
    avg_task_latency_sec: float

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class ResetReport:
    status: str  # "RESET_COMPLETE" | "STATUS_ALREADY_ZERO"
    archive: ArchiveRecord | None
    csv_path: str
    db_path: str
    chat_quality_health: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "archive": self.archive.to_dict() if self.archive else None,
            "csv_path": self.csv_path,
            "db_path": self.db_path,
            "chat_quality_health": self.chat_quality_health,
        }


def compute_rollup_kpis(
    active: ActiveTelemetry,
    *,
    usd_per_1k_saved_tokens: float = DEFAULT_USD_PER_1K_SAVED_TOKENS,
) -> dict[str, float | int]:
    """Compute the 8 derived summary rollup KPIs from active counters."""
    local_offload_rate_pct = round(
        ((active.tier0_calls + active.tier05_calls) / max(active.total_tasks_processed, 1)) * 100.0,
        2,
    )
    net_tokens_saved = int(active.tokens_saved_estimated - active.tokens_consumed_cloud)
    estimated_cost_saved_usd = round((max(net_tokens_saved, 0) / 1000.0) * float(usd_per_1k_saved_tokens), 4)
    avg_tokens_per_shot = round(active.tokens_consumed_cloud / max(active.completed_shots, 1), 2)
    tier3_first_pass_rate_pct = (
        round((active.tier3_valid_first_try / active.total_tier3_responses) * 100.0, 2)
        if active.total_tier3_responses > 0
        else 100.0
    )
    avg_task_latency_sec = round(
        active.total_execution_time_sec / max(active.total_tasks_processed, 1),
        3,
    )
    return {
        "local_offload_rate_pct": local_offload_rate_pct,
        "net_tokens_saved": net_tokens_saved,
        "estimated_cost_saved_usd": estimated_cost_saved_usd,
        "avg_tokens_per_shot": avg_tokens_per_shot,
        "tier3_first_pass_rate_pct": tier3_first_pass_rate_pct,
        "poisoned_payloads_blocked": int(active.poisoned_payloads_blocked),
        "circuit_breaker_trips": int(active.circuit_breaker_trips),
        "avg_task_latency_sec": avg_task_latency_sec,
    }


def verify_telemetry_integrity(
    active: ActiveTelemetry,
    *,
    host_ide_tokens_observed: int | None = None,
    includes_hidden_thinking_tokens: bool = False,
) -> dict[str, Any]:
    """Audit telemetry counters to prevent "low-token illusion" when host IDE / thinking tokens are unmeasured.

    Local harnesses can accurately measure payloads routed through VieForge tools/bridges,
    but cannot directly read proprietary host IDE quota or hidden cloud reasoning/thinking tokens.
    """
    warnings: list[str] = []
    illusion_risk = "LOW"

    if not includes_hidden_thinking_tokens:
        warnings.append(
            "EXCLUDES_HIDDEN_THINKING_TOKENS: Cloud high-reasoning/thinking tokens are billed server-side "
            "and are not visible to local telemetry."
        )
        illusion_risk = "MEDIUM"

    if host_ide_tokens_observed is None:
        warnings.append(
            "UNMEASURED_HOST_IDE_CONTEXT: Multi-turn chat replay, system prompts, and direct IDE tool calls "
            "outside VieForge are NOT included in bridge-only counters."
        )
        illusion_risk = "HIGH"
    elif host_ide_tokens_observed > max(active.tokens_consumed_cloud, 1) * 5:
        ratio = round(host_ide_tokens_observed / max(active.tokens_consumed_cloud, 1), 1)
        warnings.append(
            f"HOST_IDE_BLINDSPOT_DETECTED: Observed host IDE context ({host_ide_tokens_observed:,} tokens) "
            f"is {ratio}x higher than VieForge-tracked cloud tokens ({active.tokens_consumed_cloud:,})."
        )
        illusion_risk = "HIGH"

    if active.tokens_saved_estimated > 0 and active.tokens_consumed_cloud == 0 and host_ide_tokens_observed is None:
        warnings.append(
            "ZERO_CLOUD_COUNTER_WITH_SAVINGS: Do not report net machine-wide savings without measuring host IDE usage."
        )
        illusion_risk = "HIGH"

    return {
        "measurement_scope": "vieforge_bridge_and_local_offload_only",
        "safe_to_claim_total_machine_usage": (
            host_ide_tokens_observed is not None and includes_hidden_thinking_tokens and illusion_risk == "LOW"
        ),
        "illusion_risk": illusion_risk,
        "includes_hidden_thinking_tokens": includes_hidden_thinking_tokens,
        "host_ide_tokens_observed": host_ide_tokens_observed,
        "vieforge_tracked_cloud_tokens": int(active.tokens_consumed_cloud),
        "vieforge_estimated_saved_tokens": int(active.tokens_saved_estimated),
        "warnings": warnings,
    }


class TelemetryStore:
    """Atomic active metrics tracker + immutable SQLite/CSV reset archive."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        csv_path: Path | str | None = None,
        usd_per_1k_saved_tokens: float = DEFAULT_USD_PER_1K_SAVED_TOKENS,
    ) -> None:
        base = default_data_dir()
        self.db_path = Path(db_path) if db_path else (base / "vieforge_metrics.db")
        self.csv_path = Path(csv_path) if csv_path else (base.parent / "logs" / "telemetry_history_log.csv")
        self.usd_per_1k_saved_tokens = float(usd_per_1k_saved_tokens)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0, isolation_level=None)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            yield conn
        finally:
            conn.close()

    def _init_db(self) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS active_telemetry (
                    singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                    total_tasks_processed INTEGER NOT NULL DEFAULT 0,
                    tier0_calls INTEGER NOT NULL DEFAULT 0,
                    tier05_calls INTEGER NOT NULL DEFAULT 0,
                    tier1_calls INTEGER NOT NULL DEFAULT 0,
                    tier2_calls INTEGER NOT NULL DEFAULT 0,
                    tokens_saved_estimated INTEGER NOT NULL DEFAULT 0,
                    tokens_consumed_cloud INTEGER NOT NULL DEFAULT 0,
                    completed_shots INTEGER NOT NULL DEFAULT 0,
                    tier3_valid_first_try INTEGER NOT NULL DEFAULT 0,
                    total_tier3_responses INTEGER NOT NULL DEFAULT 0,
                    poisoned_payloads_blocked INTEGER NOT NULL DEFAULT 0,
                    circuit_breaker_trips INTEGER NOT NULL DEFAULT 0,
                    total_execution_time_sec REAL NOT NULL DEFAULT 0.0,
                    last_reset_timestamp TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS telemetry_archive_logs (
                    archive_id TEXT PRIMARY KEY,
                    archived_at_utc TEXT NOT NULL,
                    reset_reason TEXT NOT NULL,
                    cycle_duration_sec REAL NOT NULL,
                    total_tasks_processed INTEGER NOT NULL,
                    tier0_calls INTEGER NOT NULL,
                    tier05_calls INTEGER NOT NULL,
                    tier1_calls INTEGER NOT NULL,
                    tier2_calls INTEGER NOT NULL,
                    tokens_saved_estimated INTEGER NOT NULL,
                    tokens_consumed_cloud INTEGER NOT NULL,
                    completed_shots INTEGER NOT NULL,
                    gatekeeper_blocks INTEGER NOT NULL,
                    local_offload_rate_pct REAL NOT NULL,
                    net_tokens_saved INTEGER NOT NULL,
                    estimated_cost_saved_usd REAL NOT NULL,
                    avg_tokens_per_shot REAL NOT NULL,
                    tier3_first_pass_rate_pct REAL NOT NULL,
                    poisoned_payloads_blocked INTEGER NOT NULL,
                    circuit_breaker_trips INTEGER NOT NULL,
                    avg_task_latency_sec REAL NOT NULL,
                    raw_snapshot_json TEXT NOT NULL
                );
                """
            )
            conn.execute(
                """
                INSERT OR IGNORE INTO active_telemetry (singleton_id, last_reset_timestamp)
                VALUES (1, ?)
                """,
                (now,),
            )

    def get_active(self) -> ActiveTelemetry:
        with self._connect() as conn:
            row = conn.execute("SELECT * FROM active_telemetry WHERE singleton_id = 1").fetchone()
            assert row is not None
            return ActiveTelemetry(
                total_tasks_processed=int(row["total_tasks_processed"]),
                tier0_calls=int(row["tier0_calls"]),
                tier05_calls=int(row["tier05_calls"]),
                tier1_calls=int(row["tier1_calls"]),
                tier2_calls=int(row["tier2_calls"]),
                tokens_saved_estimated=int(row["tokens_saved_estimated"]),
                tokens_consumed_cloud=int(row["tokens_consumed_cloud"]),
                completed_shots=int(row["completed_shots"]),
                tier3_valid_first_try=int(row["tier3_valid_first_try"]),
                total_tier3_responses=int(row["total_tier3_responses"]),
                poisoned_payloads_blocked=int(row["poisoned_payloads_blocked"]),
                circuit_breaker_trips=int(row["circuit_breaker_trips"]),
                total_execution_time_sec=float(row["total_execution_time_sec"]),
                last_reset_timestamp=str(row["last_reset_timestamp"]),
            )

    def record_metrics(
        self,
        *,
        tasks: int = 1,
        tier0_calls: int = 0,
        tier05_calls: int = 0,
        tier1_calls: int = 0,
        tier2_calls: int = 0,
        tokens_saved_estimated: int = 0,
        tokens_consumed_cloud: int = 0,
        completed_shots: int = 0,
        tier3_valid_first_try: int = 0,
        total_tier3_responses: int = 0,
        poisoned_payloads_blocked: int = 0,
        circuit_breaker_trips: int = 0,
        execution_time_sec: float = 0.0,
    ) -> ActiveTelemetry:
        with self._connect() as conn:
            conn.execute("BEGIN IMMEDIATE")
            try:
                conn.execute(
                    """
                    UPDATE active_telemetry SET
                        total_tasks_processed = total_tasks_processed + ?,
                        tier0_calls = tier0_calls + ?,
                        tier05_calls = tier05_calls + ?,
                        tier1_calls = tier1_calls + ?,
                        tier2_calls = tier2_calls + ?,
                        tokens_saved_estimated = tokens_saved_estimated + ?,
                        tokens_consumed_cloud = tokens_consumed_cloud + ?,
                        completed_shots = completed_shots + ?,
                        tier3_valid_first_try = tier3_valid_first_try + ?,
                        total_tier3_responses = total_tier3_responses + ?,
                        poisoned_payloads_blocked = poisoned_payloads_blocked + ?,
                        circuit_breaker_trips = circuit_breaker_trips + ?,
                        total_execution_time_sec = total_execution_time_sec + ?
                    WHERE singleton_id = 1
                    """,
                    (
                        int(tasks),
                        int(tier0_calls),
                        int(tier05_calls),
                        int(tier1_calls),
                        int(tier2_calls),
                        int(tokens_saved_estimated),
                        int(tokens_consumed_cloud),
                        int(completed_shots),
                        int(tier3_valid_first_try),
                        int(total_tier3_responses),
                        int(poisoned_payloads_blocked),
                        int(circuit_breaker_trips),
                        float(execution_time_sec),
                    ),
                )
                conn.execute("COMMIT")
            except Exception:
                conn.execute("ROLLBACK")
                raise
        return self.get_active()

    @staticmethod
    def _csv_safe_value(val: Any) -> Any:
        """Neutralize Excel/Calc CSV formula injection (=, +, -, @, tab, CR) on string cells."""
        if isinstance(val, str) and val and val[0] in ("=", "+", "-", "@", "\t", "\r"):
            return f"'{val}"
        return val

    def _append_csv_row(self, rec: ArchiveRecord) -> None:
        self.csv_path.parent.mkdir(parents=True, exist_ok=True)
        need_header = not self.csv_path.exists() or self.csv_path.stat().st_size == 0
        safe_row = {k: self._csv_safe_value(v) for k, v in rec.to_dict().items()}
        with self.csv_path.open("a", encoding="utf-8", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=list(CSV_HEADERS))
            if need_header:
                writer.writeheader()
            writer.writerow(safe_row)
            fh.flush()
            os.fsync(fh.fileno())

    def archive_and_reset(
        self,
        reason: str = "manual_reset",
        *,
        declared_plan: str = "pro",
    ) -> ResetReport:
        """Snapshot non-zero active metrics to SQLite + CSV, then atomically zero live counters."""
        now_dt = datetime.now(timezone.utc)
        now_iso = now_dt.isoformat()
        with self._connect() as conn:
            try:
                conn.execute("BEGIN IMMEDIATE")
                row = conn.execute("SELECT * FROM active_telemetry WHERE singleton_id = 1").fetchone()
                assert row is not None
                active = ActiveTelemetry(
                    total_tasks_processed=int(row["total_tasks_processed"]),
                    tier0_calls=int(row["tier0_calls"]),
                    tier05_calls=int(row["tier05_calls"]),
                    tier1_calls=int(row["tier1_calls"]),
                    tier2_calls=int(row["tier2_calls"]),
                    tokens_saved_estimated=int(row["tokens_saved_estimated"]),
                    tokens_consumed_cloud=int(row["tokens_consumed_cloud"]),
                    completed_shots=int(row["completed_shots"]),
                    tier3_valid_first_try=int(row["tier3_valid_first_try"]),
                    total_tier3_responses=int(row["total_tier3_responses"]),
                    poisoned_payloads_blocked=int(row["poisoned_payloads_blocked"]),
                    circuit_breaker_trips=int(row["circuit_breaker_trips"]),
                    total_execution_time_sec=float(row["total_execution_time_sec"]),
                    last_reset_timestamp=str(row["last_reset_timestamp"]),
                )

                if active.is_all_zero:
                    conn.execute("COMMIT")
                    return ResetReport(
                        status="STATUS_ALREADY_ZERO",
                        archive=None,
                        csv_path=str(self.csv_path),
                        db_path=str(self.db_path),
                    )

                try:
                    prev_dt = datetime.fromisoformat(active.last_reset_timestamp)
                    cycle_dur = round(max(0.0, (now_dt - prev_dt).total_seconds()), 2)
                except Exception:
                    cycle_dur = 0.0

                kpis = compute_rollup_kpis(active, usd_per_1k_saved_tokens=self.usd_per_1k_saved_tokens)
                archive_id = f"ARC_{now_dt.strftime('%Y%m%d_%H%M%S_%f')}"
                rec = ArchiveRecord(
                    archive_id=archive_id,
                    archived_at_utc=now_iso,
                    reset_reason=str(reason or "manual_reset"),
                    cycle_duration_sec=cycle_dur,
                    total_tasks_processed=active.total_tasks_processed,
                    tier0_calls=active.tier0_calls,
                    tier05_calls=active.tier05_calls,
                    tier1_calls=active.tier1_calls,
                    tier2_calls=active.tier2_calls,
                    tokens_saved_estimated=active.tokens_saved_estimated,
                    tokens_consumed_cloud=active.tokens_consumed_cloud,
                    completed_shots=active.completed_shots,
                    gatekeeper_blocks=active.poisoned_payloads_blocked,
                    local_offload_rate_pct=float(kpis["local_offload_rate_pct"]),
                    net_tokens_saved=int(kpis["net_tokens_saved"]),
                    estimated_cost_saved_usd=float(kpis["estimated_cost_saved_usd"]),
                    avg_tokens_per_shot=float(kpis["avg_tokens_per_shot"]),
                    tier3_first_pass_rate_pct=float(kpis["tier3_first_pass_rate_pct"]),
                    poisoned_payloads_blocked=int(kpis["poisoned_payloads_blocked"]),
                    circuit_breaker_trips=int(kpis["circuit_breaker_trips"]),
                    avg_task_latency_sec=float(kpis["avg_task_latency_sec"]),
                )

                # 1. Insert immutable archive record in SQLite
                conn.execute(
                    """
                    INSERT INTO telemetry_archive_logs (
                        archive_id, archived_at_utc, reset_reason, cycle_duration_sec,
                        total_tasks_processed, tier0_calls, tier05_calls, tier1_calls, tier2_calls,
                        tokens_saved_estimated, tokens_consumed_cloud, completed_shots, gatekeeper_blocks,
                        local_offload_rate_pct, net_tokens_saved, estimated_cost_saved_usd, avg_tokens_per_shot,
                        tier3_first_pass_rate_pct, poisoned_payloads_blocked, circuit_breaker_trips,
                        avg_task_latency_sec, raw_snapshot_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        rec.archive_id,
                        rec.archived_at_utc,
                        rec.reset_reason,
                        rec.cycle_duration_sec,
                        rec.total_tasks_processed,
                        rec.tier0_calls,
                        rec.tier05_calls,
                        rec.tier1_calls,
                        rec.tier2_calls,
                        rec.tokens_saved_estimated,
                        rec.tokens_consumed_cloud,
                        rec.completed_shots,
                        rec.gatekeeper_blocks,
                        rec.local_offload_rate_pct,
                        rec.net_tokens_saved,
                        rec.estimated_cost_saved_usd,
                        rec.avg_tokens_per_shot,
                        rec.tier3_first_pass_rate_pct,
                        rec.poisoned_payloads_blocked,
                        rec.circuit_breaker_trips,
                        rec.avg_task_latency_sec,
                        json.dumps(active.to_dict(), ensure_ascii=False),
                    ),
                )

                # 2. Write durable CSV row BEFORE zeroing live counters (if I/O fails -> ROLLBACK!)
                self._append_csv_row(rec)

                # 3. Reset numeric counters to 0 while keeping schema & headers intact
                conn.execute(
                    """
                    UPDATE active_telemetry SET
                        total_tasks_processed = 0,
                        tier0_calls = 0,
                        tier05_calls = 0,
                        tier1_calls = 0,
                        tier2_calls = 0,
                        tokens_saved_estimated = 0,
                        tokens_consumed_cloud = 0,
                        completed_shots = 0,
                        tier3_valid_first_try = 0,
                        total_tier3_responses = 0,
                        poisoned_payloads_blocked = 0,
                        circuit_breaker_trips = 0,
                        total_execution_time_sec = 0.0,
                        last_reset_timestamp = ?
                    WHERE singleton_id = 1
                    """,
                    (now_iso,),
                )
                conn.execute("COMMIT")

                health = evaluate_chat_quality_health(rec.tier3_first_pass_rate_pct, declared_plan)
                return ResetReport(
                    status="RESET_COMPLETE",
                    archive=rec,
                    csv_path=str(self.csv_path),
                    db_path=str(self.db_path),
                    chat_quality_health=health,
                )
            except Exception:
                conn.execute("ROLLBACK")
                raise

    def get_archive_history(self, limit: int = 20) -> list[ArchiveRecord]:
        with self._connect() as conn:
            rows = conn.execute(
                """
                SELECT archive_id, archived_at_utc, reset_reason, cycle_duration_sec,
                       total_tasks_processed, tier0_calls, tier05_calls, tier1_calls, tier2_calls,
                       tokens_saved_estimated, tokens_consumed_cloud, completed_shots, gatekeeper_blocks,
                       local_offload_rate_pct, net_tokens_saved, estimated_cost_saved_usd, avg_tokens_per_shot,
                       tier3_first_pass_rate_pct, poisoned_payloads_blocked, circuit_breaker_trips,
                       avg_task_latency_sec
                FROM telemetry_archive_logs
                ORDER BY archived_at_utc DESC
                LIMIT ?
                """,
                (max(1, int(limit)),),
            ).fetchall()
            return [ArchiveRecord(**dict(r)) for r in rows]


def archive_and_reset(
    reason: str = "manual_reset",
    *,
    db_path: Path | str | None = None,
    csv_path: Path | str | None = None,
    declared_plan: str = "pro",
) -> ResetReport:
    store = TelemetryStore(db_path=db_path, csv_path=csv_path)
    return store.archive_and_reset(reason=reason, declared_plan=declared_plan)


def get_archive_history(
    limit: int = 20,
    *,
    db_path: Path | str | None = None,
    csv_path: Path | str | None = None,
) -> list[ArchiveRecord]:
    store = TelemetryStore(db_path=db_path, csv_path=csv_path)
    return store.get_archive_history(limit=limit)
