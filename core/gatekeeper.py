"""Tier-3 Untrusted Payload Gatekeeper for VieForge (100% Python stdlib, MIT Core).

Zero-token deterministic 4-layer defense treating every inbound chat/extension payload
as untrusted input before any state or workspace mutation:
  Layer 1: User Plan & Model Capability Gate (`core.capability_gate`)
  Layer 2: Strict Envelope Schema & Physical Domain Bounds Validator
  Layer 3: Commercial-Clean License & Zero OS-Mutation Linter (AST + Regex)
  Layer 4: Dry-Run Syntax / Optional FFmpeg Null-Sink Sandbox + 2-Strike Circuit Breaker
"""

from __future__ import annotations

import ast
import hashlib
import json
import math
import re
import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.capability_gate import check_capability, resolve_user_plan
from core.paths import default_data_dir

REQUIRED_ENVELOPE_KEYS = frozenset(
    {"task_id", "source_model_tier", "payload_type", "target_module", "checksum_sha256", "payload"}
)

PLACEHOLDER_TOKENS = ("todo", "insert_here", "placeholder", "fixme")

PROHIBITED_LICENSE_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("AGPL_LICENSE", re.compile(r"\b(agpl|agpl-3\.0|affero\s+general\s+public)\b", re.I)),
    ("SSPL_OR_BUSL_LICENSE", re.compile(r"\b(sspl|busl|bsl-1\.1|commons\s+clause)\b", re.I)),
    ("NON_COMMERCIAL_LICENSE", re.compile(r"\b(cc-by-nc|cc\s+by-nc|non-commercial\s+only)\b", re.I)),
    ("PROHIBITED_PACKAGE", re.compile(r"\b(pymupdf|fitz|ghostscript|mysql-connector-gpl)\b", re.I)),
)

OS_MUTATION_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("WINDOWS_REGISTRY", re.compile(r"\b(winreg|reg\.exe|reg\s+add|reg\s+delete)\b", re.I)),
    ("NETWORK_MUTATION", re.compile(r"\b(netsh|route\s+add|ipconfig\s+/release)\b", re.I)),
    ("SERVICE_MUTATION", re.compile(r"\b(sc\s+config|sc\s+delete|net\s+stop|systemctl\s+disable)\b", re.I)),
    ("POWERSHELL_BYPASS", re.compile(r"(powershell\s+.*-encodedcommand|set-executionpolicy)", re.I)),
    ("DESTRUCTIVE_FS", re.compile(r"(rm\s+-rf\s+/|format\s+c:|del\s+/f\s+/s\s+/q\s+c:\\)", re.I)),
)

PHYSICAL_BOUNDS: dict[str, tuple[float, float]] = {
    "scale": (0.5, 2.0),
    "duration_frames": (1.0, 720.0),
    "target_lufs": (-30.0, -10.0),
    "vacuum_drop_sec": (0.0, 1.5),
}


@dataclass(frozen=True)
class GatekeeperViolation:
    layer: str
    code: str
    detail: str

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class GatekeeperResult:
    accepted: bool
    status: str  # "ACCEPTED" | "REJECTED" | "CIRCUIT_OPEN"
    task_id: str
    source_model_tier: str
    payload_type: str
    target_module: str
    consecutive_failures: int
    circuit_open: bool
    violations: list[GatekeeperViolation] = field(default_factory=list)
    fallback_action: str | None = None
    staged_path: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "accepted": self.accepted,
            "status": self.status,
            "task_id": self.task_id,
            "source_model_tier": self.source_model_tier,
            "payload_type": self.payload_type,
            "target_module": self.target_module,
            "consecutive_failures": self.consecutive_failures,
            "circuit_open": self.circuit_open,
            "violations": [v.to_dict() for v in self.violations],
            "fallback_action": self.fallback_action,
            "staged_path": self.staged_path,
        }


def compute_payload_sha256(payload: Any) -> str:
    canonical = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _walk_values(obj: Any, path: str = "") -> list[tuple[str, Any]]:
    items: list[tuple[str, Any]] = []
    if isinstance(obj, dict):
        for k, v in obj.items():
            sub = f"{path}.{k}" if path else str(k)
            items.append((sub, v))
            items.extend(_walk_values(v, sub))
    elif isinstance(obj, list):
        for idx, v in enumerate(obj):
            sub = f"{path}[{idx}]"
            items.append((sub, v))
            items.extend(_walk_values(v, sub))
    return items


def validate_physical_bounds_and_placeholders(payload: dict[str, Any]) -> list[GatekeeperViolation]:
    violations: list[GatekeeperViolation] = []
    for full_key, val in _walk_values(payload):
        leaf = full_key.split(".")[-1].split("[")[0]
        if isinstance(val, str):
            stripped = val.strip()
            low = stripped.lower()
            if stripped == "..." or low in PLACEHOLDER_TOKENS:
                violations.append(
                    GatekeeperViolation(
                        layer="layer2_schema_bounds",
                        code="PLACEHOLDER_VALUE",
                        detail=f"Placeholder string '{val}' rejected at '{full_key}'.",
                    )
                )
        if leaf in PHYSICAL_BOUNDS:
            if isinstance(val, bool) or not isinstance(val, (int, float)):
                violations.append(
                    GatekeeperViolation(
                        layer="layer2_schema_bounds",
                        code="INVALID_PHYSICAL_TYPE",
                        detail=f"Field '{full_key}' must be a finite number, got {type(val).__name__}.",
                    )
                )
            else:
                fval = float(val)
                lo, hi = PHYSICAL_BOUNDS[leaf]
                if not math.isfinite(fval) or not (lo <= fval <= hi):
                    violations.append(
                        GatekeeperViolation(
                            layer="layer2_schema_bounds",
                            code="PHYSICAL_BOUNDS_VIOLATION",
                            detail=f"Field '{full_key}'={val} outside allowed finite range [{lo}, {hi}].",
                        )
                    )
    return violations


def lint_license_and_os_safety(
    payload: dict[str, Any],
    *,
    workspace_root: Path | None = None,
) -> list[GatekeeperViolation]:
    violations: list[GatekeeperViolation] = []
    serialized = json.dumps(payload, ensure_ascii=False)

    for code, pat in PROHIBITED_LICENSE_PATTERNS:
        m = pat.search(serialized)
        if m:
            violations.append(
                GatekeeperViolation(
                    layer="layer3_policy_linter",
                    code=code,
                    detail=f"Prohibited license or dependency token matched: '{m.group(0)}'.",
                )
            )

    for code, pat in OS_MUTATION_PATTERNS:
        m = pat.search(serialized)
        if m:
            violations.append(
                GatekeeperViolation(
                    layer="layer3_policy_linter",
                    code=code,
                    detail=f"Zero OS-Mutation violation matched: '{m.group(0)}'.",
                )
            )

    # Check declared target file paths AND keys inside `payload["files"]` against workspace boundary
    path_candidates: list[tuple[str, str]] = []
    for full_key, val in _walk_values(payload):
        leaf = full_key.split(".")[-1].split("[")[0].lower()
        if leaf in {"file_path", "target_path", "path", "output_path"} and isinstance(val, str) and val.strip():
            path_candidates.append((full_key, val.strip()))
    if isinstance(payload.get("files"), dict):
        for fname in payload["files"].keys():
            if isinstance(fname, str) and fname.strip():
                path_candidates.append((f"files[{fname}]", fname.strip()))

    ws_resolved = workspace_root.resolve() if workspace_root is not None else None
    for full_key, val in path_candidates:
        norm_slashes = val.replace("\\", "/")
        if val.startswith("\\\\") or val.startswith("//"):
            violations.append(
                GatekeeperViolation(
                    layer="layer3_policy_linter",
                    code="UNC_PATH_BLOCKED",
                    detail=f"UNC network path blocked at '{full_key}': {val}",
                )
            )
            continue
        cand = Path(val)
        if ".." in cand.parts or "../" in norm_slashes or "/.." in norm_slashes:
            violations.append(
                GatekeeperViolation(
                    layer="layer3_policy_linter",
                    code="PATH_TRAVERSAL_BLOCKED",
                    detail=f"Path traversal blocked at '{full_key}': {val}",
                )
            )
        elif cand.is_absolute():
            if ws_resolved is None:
                violations.append(
                    GatekeeperViolation(
                        layer="layer3_policy_linter",
                        code="ABSOLUTE_PATH_BLOCKED",
                        detail=f"Absolute path blocked without workspace boundary at '{full_key}': {val}",
                    )
                )
            else:
                try:
                    cand.resolve().relative_to(ws_resolved)
                except ValueError:
                    violations.append(
                        GatekeeperViolation(
                            layer="layer3_policy_linter",
                            code="OUTSIDE_WORKSPACE_WRITE",
                            detail=f"Absolute path outside workspace blocked at '{full_key}': {val}",
                        )
                    )
    return violations


def run_dry_run_sandbox(
    payload: dict[str, Any],
    *,
    run_ffmpeg_probe: bool = False,
) -> list[GatekeeperViolation]:
    violations: list[GatekeeperViolation] = []
    # 1. Python AST syntax validation for any `code` / `python_code` / `files` mapping
    code_snippets: list[tuple[str, str]] = []
    if isinstance(payload.get("python_code"), str):
        code_snippets.append(("python_code", payload["python_code"]))
    if isinstance(payload.get("code"), str):
        code_snippets.append(("code", payload["code"]))
    if isinstance(payload.get("files"), dict):
        for fname, content in payload["files"].items():
            if str(fname).endswith(".py") and isinstance(content, str):
                code_snippets.append((str(fname), content))

    for label, src in code_snippets:
        try:
            tree = ast.parse(src)
        except SyntaxError as exc:
            violations.append(
                GatekeeperViolation(
                    layer="layer4_sandbox",
                    code="PYTHON_SYNTAX_ERROR",
                    detail=f"Syntax error in '{label}' line {exc.lineno}: {exc.msg}",
                )
            )
            continue
        # AST-level security check: resolve module/function aliases first to defeat aliasing bypasses
        module_aliases: dict[str, str] = {}
        direct_imports: dict[str, str] = {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_mod = alias.name.lower().split(".")[0]
                    bound = (alias.asname or alias.name).split(".")[0]
                    module_aliases[bound] = root_mod
                    if root_mod in {"winreg", "fitz", "pymupdf"}:
                        violations.append(
                            GatekeeperViolation(
                                layer="layer3_policy_linter",
                                code="AST_FORBIDDEN_IMPORT",
                                detail=f"Forbidden import '{alias.name}' in '{label}'.",
                            )
                        )
            elif isinstance(node, ast.ImportFrom):
                root_mod = (node.module or "").lower().split(".")[0]
                if root_mod in {"winreg", "fitz", "pymupdf"}:
                    violations.append(
                        GatekeeperViolation(
                            layer="layer3_policy_linter",
                            code="AST_FORBIDDEN_IMPORT",
                            detail=f"Forbidden import from '{node.module}' in '{label}'.",
                        )
                    )
                for alias in node.names:
                    bound = alias.asname or alias.name
                    direct_imports[bound] = f"{root_mod}.{alias.name}"

        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                if isinstance(node.func, ast.Name):
                    fname = node.func.id
                    if fname in {"eval", "exec", "__import__", "compile"}:
                        violations.append(
                            GatekeeperViolation(
                                layer="layer3_policy_linter",
                                code="AST_DANGEROUS_CALL",
                                detail=f"Dangerous builtin call '{fname}()' blocked in '{label}'.",
                            )
                        )
                    resolved_fn = direct_imports.get(fname, "")
                    if resolved_fn in {"os.system", "os.popen", "os.spawnl", "os.spawnv"}:
                        violations.append(
                            GatekeeperViolation(
                                layer="layer3_policy_linter",
                                code="AST_DANGEROUS_OS_CALL",
                                detail=f"Imported shell call '{resolved_fn}()' blocked in '{label}'.",
                            )
                        )
                    elif resolved_fn.startswith("subprocess."):
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                violations.append(
                                    GatekeeperViolation(
                                        layer="layer3_policy_linter",
                                        code="AST_SUBPROCESS_SHELL_TRUE",
                                        detail=f"{resolved_fn}(..., shell=True) blocked in '{label}'.",
                                    )
                                )
                elif isinstance(node.func, ast.Attribute):
                    attr = node.func.attr
                    raw_owner = node.func.value.id if isinstance(node.func.value, ast.Name) else ""
                    owner = module_aliases.get(raw_owner, raw_owner)
                    if owner == "os" and attr in {"system", "popen", "spawnl", "spawnv"}:
                        violations.append(
                            GatekeeperViolation(
                                layer="layer3_policy_linter",
                                code="AST_DANGEROUS_OS_CALL",
                                detail=f"Shell call 'os.{attr}()' blocked in '{label}'.",
                            )
                        )
                    elif owner == "importlib" and attr == "import_module":
                        if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
                            target_mod = node.args[0].value.lower().split(".")[0]
                            if target_mod in {"winreg", "fitz", "pymupdf"}:
                                violations.append(
                                    GatekeeperViolation(
                                        layer="layer3_policy_linter",
                                        code="AST_FORBIDDEN_IMPORT",
                                        detail=f"Dynamic import of '{target_mod}' blocked in '{label}'.",
                                    )
                                )
                    elif owner == "subprocess":
                        for kw in node.keywords:
                            if kw.arg == "shell" and isinstance(kw.value, ast.Constant) and kw.value.value is True:
                                violations.append(
                                    GatekeeperViolation(
                                        layer="layer3_policy_linter",
                                        code="AST_SUBPROCESS_SHELL_TRUE",
                                        detail=f"subprocess.{attr}(..., shell=True) blocked in '{label}'.",
                                    )
                                )

    # 2. Optional 1-second FFmpeg null-sink filter probe
    ffmpeg_filter = payload.get("ffmpeg_filter") or payload.get("ffmpeg_filter_template")
    if run_ffmpeg_probe and isinstance(ffmpeg_filter, str) and ffmpeg_filter.strip():
        try:
            proc = subprocess.run(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    "-f",
                    "lavfi",
                    "-i",
                    "nullsrc=s=1280x720:d=1",
                    "-vf",
                    ffmpeg_filter,
                    "-f",
                    "null",
                    "-",
                ],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                violations.append(
                    GatekeeperViolation(
                        layer="layer4_sandbox",
                        code="FFMPEG_FILTER_INVALID",
                        detail=f"FFmpeg dry-run failed: {(proc.stderr or '')[:220]}",
                    )
                )
        except FileNotFoundError:
            pass
    return violations


class Tier3Gatekeeper:
    """Stateful 4-layer Gatekeeper with SQLite WAL 2-strike circuit breaker."""

    def __init__(
        self,
        *,
        db_path: Path | str | None = None,
        staging_dir: Path | str | None = None,
        workspace_root: Path | str | None = None,
        max_consecutive_failures: int = 2,
        run_ffmpeg_probe: bool = False,
    ) -> None:
        base_data = default_data_dir()
        self.db_path = Path(db_path) if db_path else (base_data / "gatekeeper_state.sqlite")
        self.staging_dir = Path(staging_dir) if staging_dir else (base_data / "staged_payloads")
        self.workspace_root = Path(workspace_root) if workspace_root else None
        self.max_consecutive_failures = max(1, int(max_consecutive_failures))
        self.run_ffmpeg_probe = run_ffmpeg_probe
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            conn.execute("PRAGMA journal_mode=WAL;")
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def _init_db(self) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS gatekeeper_circuit_state (
                    task_id TEXT PRIMARY KEY,
                    consecutive_failures INTEGER NOT NULL DEFAULT 0,
                    circuit_open INTEGER NOT NULL DEFAULT 0,
                    last_reason TEXT,
                    updated_at TEXT NOT NULL
                )
                """
            )

    def _get_circuit_state(self, task_id: str) -> tuple[int, bool]:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT consecutive_failures, circuit_open FROM gatekeeper_circuit_state WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            if row is None:
                return 0, False
            return int(row["consecutive_failures"]), bool(row["circuit_open"])

    def _record_outcome(self, task_id: str, passed: bool, reason: str) -> tuple[int, bool]:
        now = datetime.now(timezone.utc).isoformat()
        with self._connect() as conn:
            if passed:
                conn.execute(
                    """
                    INSERT INTO gatekeeper_circuit_state (task_id, consecutive_failures, circuit_open, last_reason, updated_at)
                    VALUES (?, 0, 0, ?, ?)
                    ON CONFLICT(task_id) DO UPDATE SET
                        consecutive_failures = 0,
                        circuit_open = 0,
                        last_reason = excluded.last_reason,
                        updated_at = excluded.updated_at
                    """,
                    (task_id, reason, now),
                )
                return 0, False
            row = conn.execute(
                "SELECT consecutive_failures FROM gatekeeper_circuit_state WHERE task_id = ?",
                (task_id,),
            ).fetchone()
            new_fail = (int(row["consecutive_failures"]) if row else 0) + 1
            tripped = new_fail >= self.max_consecutive_failures
            conn.execute(
                """
                INSERT INTO gatekeeper_circuit_state (task_id, consecutive_failures, circuit_open, last_reason, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    consecutive_failures = excluded.consecutive_failures,
                    circuit_open = excluded.circuit_open,
                    last_reason = excluded.last_reason,
                    updated_at = excluded.updated_at
                """,
                (task_id, new_fail, 1 if tripped else 0, reason[:300], now),
            )
            return new_fail, tripped

    def reset_circuit(self, task_id: str) -> None:
        self._record_outcome(task_id, passed=True, reason="manual_reset")

    def validate_and_stage(self, envelope_or_path: dict[str, Any] | Path | str) -> GatekeeperResult:
        """Validate an inbound Tier-3 envelope through all 4 layers and stage safely if accepted."""
        if isinstance(envelope_or_path, (Path, str)):
            raw = json.loads(Path(envelope_or_path).read_text(encoding="utf-8-sig"))
        else:
            raw = envelope_or_path

        if not isinstance(raw, dict):
            return GatekeeperResult(
                accepted=False,
                status="REJECTED",
                task_id="unknown",
                source_model_tier="unknown",
                payload_type="unknown",
                target_module="unknown",
                consecutive_failures=1,
                circuit_open=False,
                violations=[
                    GatekeeperViolation("layer2_schema_bounds", "INVALID_ENVELOPE", "Envelope must be a JSON object.")
                ],
            )

        task_id = str(raw.get("task_id") or "unknown").strip() or "unknown"
        tier = str(raw.get("source_model_tier") or "").strip()
        ptype = str(raw.get("payload_type") or "").strip()
        target_mod = str(raw.get("target_module") or "").strip()

        prev_fails, is_open = self._get_circuit_state(task_id)
        if is_open:
            return GatekeeperResult(
                accepted=False,
                status="CIRCUIT_OPEN",
                task_id=task_id,
                source_model_tier=tier,
                payload_type=ptype,
                target_module=target_mod,
                consecutive_failures=prev_fails,
                circuit_open=True,
                violations=[
                    GatekeeperViolation(
                        "layer4_sandbox",
                        "CIRCUIT_OPEN",
                        f"Circuit breaker already open for task '{task_id}' after {prev_fails} consecutive failures.",
                    )
                ],
                fallback_action="Downgrade to Tier 0.5 Ollama (qwen2.5:7b) slot-filling or request manual architect review.",
            )

        violations: list[GatekeeperViolation] = []

        # Strict envelope keys (extra="forbid")
        keys = set(raw.keys())
        missing = sorted(REQUIRED_ENVELOPE_KEYS - keys)
        extra = sorted(keys - REQUIRED_ENVELOPE_KEYS)
        if missing:
            violations.append(
                GatekeeperViolation("layer2_schema_bounds", "MISSING_FIELDS", f"Missing fields: {', '.join(missing)}")
            )
        if extra:
            violations.append(
                GatekeeperViolation("layer2_schema_bounds", "EXTRA_FIELDS_FORBIDDEN", f"Unexpected fields: {', '.join(extra)}")
            )

        payload = raw.get("payload")
        if not isinstance(payload, dict):
            violations.append(
                GatekeeperViolation("layer2_schema_bounds", "INVALID_PAYLOAD", "Field 'payload' must be a JSON object.")
            )
            payload = {}

        # Mandatory checksum verification (strict sha256 hex or explicit 'auto' token)
        declared_sha = str(raw.get("checksum_sha256") or "").strip().lower()
        if not declared_sha:
            violations.append(
                GatekeeperViolation(
                    layer="layer2_schema_bounds",
                    code="MISSING_CHECKSUM",
                    detail="Field 'checksum_sha256' must be a valid SHA-256 hex digest (or explicit 'auto').",
                )
            )
        elif declared_sha != "auto":
            actual_sha = compute_payload_sha256(payload)
            if declared_sha != actual_sha:
                violations.append(
                    GatekeeperViolation(
                        "layer2_schema_bounds",
                        "CHECKSUM_MISMATCH",
                        f"Expected checksum {actual_sha}, got {declared_sha}.",
                    )
                )

        # Layer 1: Model Capability Gate + per-plan max_files_per_patch cap
        cap = check_capability(tier, ptype)
        if not cap.allowed:
            violations.append(GatekeeperViolation("layer1_capability_gate", cap.code, cap.reason))
        elif ptype == "ARCHITECT_PATCH" and isinstance(payload.get("files"), dict):
            profile = resolve_user_plan(tier)
            if len(payload["files"]) > profile.max_files_per_patch:
                violations.append(
                    GatekeeperViolation(
                        layer="layer1_capability_gate",
                        code="MAX_FILES_PER_PATCH_EXCEEDED",
                        detail=(
                            f"Plan '{profile.plan_id}' allows at most {profile.max_files_per_patch} files per patch; "
                            f"received {len(payload['files'])}."
                        ),
                    )
                )

        # Layer 2: Physical bounds & placeholder checks
        violations.extend(validate_physical_bounds_and_placeholders(payload))

        # Layer 3: License & Zero OS-Mutation linter
        violations.extend(lint_license_and_os_safety(payload, workspace_root=self.workspace_root))

        # Layer 4: Dry-run syntax & optional FFmpeg sandbox
        violations.extend(run_dry_run_sandbox(payload, run_ffmpeg_probe=self.run_ffmpeg_probe))

        if violations:
            fail_count, tripped = self._record_outcome(task_id, passed=False, reason=violations[0].code)
            return GatekeeperResult(
                accepted=False,
                status="CIRCUIT_OPEN" if tripped else "REJECTED",
                task_id=task_id,
                source_model_tier=tier,
                payload_type=ptype,
                target_module=target_mod,
                consecutive_failures=fail_count,
                circuit_open=tripped,
                violations=violations,
                fallback_action=(
                    "Circuit tripped after consecutive failures: downgrade to Tier 0.5 Ollama slot-filling or manual review."
                    if tripped
                    else None
                ),
            )

        self._record_outcome(task_id, passed=True, reason="ACCEPTED")
        self.staging_dir.mkdir(parents=True, exist_ok=True)
        staged = self.staging_dir / f"{re.sub(r'[^A-Za-z0-9_.-]+', '_', task_id)}.json"
        staged.write_text(json.dumps(raw, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")

        return GatekeeperResult(
            accepted=True,
            status="ACCEPTED",
            task_id=task_id,
            source_model_tier=tier,
            payload_type=ptype,
            target_module=target_mod,
            consecutive_failures=0,
            circuit_open=False,
            violations=[],
            staged_path=str(staged),
        )
