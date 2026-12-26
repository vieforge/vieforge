#!/usr/bin/env python3
"""Cross-platform, read-only pre-flight environment check for TierForge.

Checks:
  1. Python runtime (>= 3.10)
  2. SQLite3 runtime + WAL mode capability (in an ephemeral temp directory)
  3. Local LLM / Ollama reachability (read-only HTTP GET to /api/tags)
  4. GPU / VRAM hardware profile (nvidia-smi / Apple Silicon / CPU-only fallback)
  5. Optional clean-room companion tools on PATH (rtk-oss, token-saver, uv, pytest, git)
  6. Repository JSON configuration validity

Zero OS mutations: this script never modifies system settings, services, Registry,
network stacks, or persistent files.
"""

from __future__ import annotations

import argparse
import json
import os
import platform
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from core.paths import ensure_utf8_stdio, maintain_runtime_storage, urlopen_loopback_safe

MIN_PYTHON = (3, 10)


def check_python() -> dict[str, Any]:
    ver = sys.version_info[:3]
    ok = ver >= MIN_PYTHON
    return {
        "status": "OK" if ok else "FAIL",
        "version": f"{ver[0]}.{ver[1]}.{ver[2]}",
        "executable": sys.executable,
        "platform": f"{platform.system()} {platform.release()} ({platform.machine()})",
        "required": f">={MIN_PYTHON[0]}.{MIN_PYTHON[1]}",
    }


def check_sqlite() -> dict[str, Any]:
    version = sqlite3.sqlite_version
    wal_ok = False
    error = None
    try:
        with tempfile.TemporaryDirectory(prefix="tierforge_preflight_") as tmpdir:
            db_path = Path(tmpdir) / "check.db"
            conn = sqlite3.connect(db_path, timeout=5.0)
            try:
                mode = conn.execute("PRAGMA journal_mode=WAL;").fetchone()
                wal_ok = bool(mode and str(mode[0]).lower() == "wal")
                conn.execute("CREATE TABLE t (id INTEGER PRIMARY KEY, v TEXT)")
                conn.execute("INSERT INTO t (v) VALUES ('ok')")
                conn.commit()
            finally:
                conn.close()
    except Exception as exc:  # pragma: no cover - defensive
        error = str(exc)

    return {
        "status": "OK" if wal_ok and error is None else "FAIL",
        "version": version,
        "wal_mode": wal_ok,
        "error": error,
    }


def _normalize_ollama_root(raw_url: str) -> str:
    url = raw_url.strip().rstrip("/")
    if url.endswith("/v1"):
        url = url[:-3].rstrip("/")
    return url or "http://127.0.0.1:11434"


def _probe_openai_models(base_url: str, timeout: float = 2.5, provider: str = "openai") -> dict[str, Any]:
    """Probe an OpenAI-compatible local/remote server (`GET .../models`)."""
    from core.llm_router import _normalize_openai_base

    root = _normalize_openai_base(base_url.strip().rstrip("/"))
    models_url = f"{root}/models"
    headers: dict[str, str] = {}
    api_key = os.getenv("TIERFORGE_LLM_API_KEY", "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    req = urllib.request.Request(models_url, headers=headers, method="GET")
    with urlopen_loopback_safe(req, timeout=timeout) as resp:
        payload = json.loads(resp.read().decode("utf-8", errors="replace"))
    raw_list = payload.get("data", []) if isinstance(payload, dict) else []
    models = [str(m.get("id", "")) for m in raw_list if isinstance(m, dict) and m.get("id")]
    return {
        "status": "OK",
        "provider": provider,
        "api_style": "openai",
        "endpoint": root,
        "models_count": len(models),
        "models_sample": models[:8],
        "note": f"OpenAI-compatible server ({provider}) ready for Tier 2 local/hybrid inference.",
    }


def check_ollama(base_url: str, timeout: float = 2.5) -> dict[str, Any]:
    """Check Tier 2 LLM reachability (Ollama, LM Studio, llama.cpp, vLLM, Jan, or cloud preset)."""
    from core.llm_router import _resolve_api_style, discover_local_llm, resolve_provider_preset

    env_provider = os.getenv("TIERFORGE_LLM_PROVIDER", "").strip().lower()
    req_style = os.getenv("TIERFORGE_LLM_API_STYLE", "auto")
    effective_url = base_url
    provider_label = ""

    if env_provider and env_provider != "auto" and base_url == "http://127.0.0.1:11434":
        try:
            preset = resolve_provider_preset(env_provider)
            effective_url = preset.base_url
            req_style = preset.api_style
            provider_label = preset.name
        except ValueError:
            pass

    try:
        style, resolved_base = _resolve_api_style(effective_url, req_style)
    except ValueError:
        style, resolved_base = "ollama", _normalize_ollama_root(effective_url)

    if style == "anthropic":
        has_key = bool(os.getenv("TIERFORGE_LLM_API_KEY") or os.getenv("ANTHROPIC_API_KEY"))
        return {
            "status": "OK" if has_key else "WARN",
            "provider": provider_label or "anthropic",
            "api_style": "anthropic",
            "endpoint": resolved_base,
            "models_count": 1 if has_key else 0,
            "models_sample": [os.getenv("TIERFORGE_LLM_MODEL", "claude-3-5-haiku-latest")] if has_key else [],
            "note": (
                "Anthropic Claude Messages API configured."
                if has_key
                else "Set ANTHROPIC_API_KEY or TIERFORGE_LLM_API_KEY to enable Anthropic Claude."
            ),
        }

    if style == "openai":
        try:
            return _probe_openai_models(resolved_base, timeout=timeout, provider=provider_label or "openai")
        except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
            return {
                "status": "WARN",
                "provider": provider_label or "openai",
                "api_style": "openai",
                "endpoint": resolved_base,
                "models_count": 0,
                "models_sample": [],
                "note": f"OpenAI-compatible server not reachable ({exc}). Start LM Studio/llama.cpp/vLLM or switch to Ollama.",
            }

    root = _normalize_ollama_root(resolved_base)
    tags_url = f"{root}/api/tags"
    req = urllib.request.Request(tags_url, method="GET")
    try:
        with urlopen_loopback_safe(req, timeout=timeout) as resp:
            payload = json.loads(resp.read().decode("utf-8", errors="replace"))
        models = [m.get("name", "") for m in payload.get("models", []) if m.get("name")]
        return {
            "status": "OK",
            "provider": "ollama",
            "api_style": "ollama",
            "endpoint": root,
            "models_count": len(models),
            "models_sample": models[:8],
            "note": "Ready for Tier 2 ($0) local inference (keep_alive=0 recommended).",
        }
    except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError) as exc:
        # Fallback 1: non-Ollama servers without `/v1` suffix might still expose `/v1/models`
        if ":11434" not in root:
            try:
                return _probe_openai_models(root, timeout=timeout, provider=provider_label or "openai")
            except (urllib.error.URLError, TimeoutError, OSError, json.JSONDecodeError):
                pass
        else:
            # Fallback 2: auto-discover other running local servers (LM Studio, llama.cpp, vLLM, Jan)
            discovered = discover_local_llm(
                timeout=min(timeout, 0.8),
                candidates=("lmstudio", "llamacpp", "vllm", "jan"),
            )
            if discovered is not None:
                d_models = list(discovered.get("models") or [])
                return {
                    "status": "OK",
                    "provider": discovered["provider"],
                    "api_style": discovered["api_style"],
                    "endpoint": discovered["base_url"],
                    "models_count": len(d_models),
                    "models_sample": d_models[:8],
                    "note": (
                        f"Auto-detected {discovered['provider']} at {discovered['base_url']} — "
                        "ready for Tier 2 ($0) local inference."
                    ),
                }
        return {
            "status": "WARN",
            "provider": "ollama",
            "api_style": "ollama",
            "endpoint": root,
            "models_count": 0,
            "models_sample": [],
            "note": (
                f"No local LLM detected ({exc}). Start Ollama, LM Studio, llama.cpp, vLLM, or Jan "
                "(or set TIERFORGE_LLM_PROVIDER=gemini|anthropic|openai|deepseek|groq|openrouter)."
            ),
        }


def _classify_vram_profile(total_mb: int) -> str:
    if total_mb >= 22000:
        return "24GB+ VRAM"
    if total_mb >= 11000:
        return "12-16GB VRAM"
    if total_mb >= 7000:
        return "8GB VRAM"
    return "<8GB VRAM"


def check_gpu() -> dict[str, Any]:
    nvidia_smi = shutil.which("nvidia-smi")
    if nvidia_smi:
        try:
            proc = subprocess.run(
                [
                    nvidia_smi,
                    "--query-gpu=name,memory.total,memory.free",
                    "--format=csv,noheader,nounits",
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=3.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                gpus: list[dict[str, Any]] = []
                for line in proc.stdout.strip().splitlines():
                    parts = [p.strip() for p in line.split(",")]
                    if len(parts) >= 3:
                        total_mb = int(float(parts[1]))
                        free_mb = int(float(parts[2]))
                        gpus.append(
                            {
                                "name": parts[0],
                                "total_vram_mb": total_mb,
                                "free_vram_mb": free_mb,
                            }
                        )
                if gpus:
                    max_total = max(int(g["total_vram_mb"]) for g in gpus)
                    return {
                        "status": "OK",
                        "backend": "nvidia-smi",
                        "profile": _classify_vram_profile(max_total),
                        "gpus": gpus,
                    }
        except (OSError, subprocess.SubprocessError, ValueError):
            pass

    # Apple Silicon read-only detection
    if sys.platform == "darwin" and platform.machine().lower() in ("arm64", "aarch64"):
        unified_gb = None
        try:
            proc = subprocess.run(
                ["sysctl", "-n", "hw.memsize"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=2.0,
                check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip().isdigit():
                unified_gb = round(int(proc.stdout.strip()) / (1024**3))
        except (OSError, subprocess.SubprocessError):
            pass
        return {
            "status": "OK",
            "backend": "apple-silicon",
            "profile": f"Apple Silicon ({unified_gb}GB Unified)" if unified_gb else "Apple Silicon",
            "gpus": [],
        }

    return {
        "status": "INFO",
        "backend": "cpu-only",
        "profile": "CPU-Only",
        "gpus": [],
        "note": "No NVIDIA GPU or Apple Silicon detected; Tier 2 CPU / external capped Tier 3 mode.",
    }


def check_companions() -> dict[str, Any]:
    tools = {
        "rtk-oss": shutil.which("rtk-oss"),
        "rtk": shutil.which("rtk"),
        "token-saver": shutil.which("token-saver"),
        "uv": shutil.which("uv"),
        "pytest": shutil.which("pytest"),
        "git": shutil.which("git"),
    }
    found = {k: v for k, v in tools.items() if v}
    notes = []
    if found.get("rtk") and not found.get("rtk-oss"):
        notes.append(
            "Detected 'rtk' on PATH: for commercial clean-room compliance, verify it is "
            "Apache-2.0 'rtk-oss' rather than BUSL-1.1 standard 'rtk'."
        )
    return {
        "status": "OK",
        "detected": {k: bool(v) for k, v in tools.items()},
        "paths": found,
        "notes": notes,
    }


def check_configs() -> dict[str, Any]:
    from core.paths import resolve_asset

    required_files = [
        "config/pricing.example.json",
        "config/budget_limits.json",
        "config/qa_error_codes.json",
        "skills/three-tier-orchestrator/SKILL.md",
    ]
    results: dict[str, str] = {}
    all_ok = True
    for rel in required_files:
        path = resolve_asset(rel)
        if not path.is_file():
            results[rel] = "MISSING"
            all_ok = False
            continue
        if path.suffix == ".json":
            try:
                json.loads(path.read_text(encoding="utf-8"))
                results[rel] = "OK"
            except json.JSONDecodeError as exc:
                results[rel] = f"INVALID_JSON ({exc.msg})"
                all_ok = False
        else:
            results[rel] = "OK"
    return {
        "status": "OK" if all_ok else "FAIL",
        "files": results,
    }


def _check_ollama_context_length(gpu_info: dict[str, Any]) -> dict[str, Any]:
    """Check if OLLAMA_CONTEXT_LENGTH is still at Ollama's cramped 4K default."""
    raw = os.getenv("OLLAMA_CONTEXT_LENGTH", "").strip()
    configured = int(raw) if raw.isdigit() and int(raw) > 0 else 0
    raw_gpus = gpu_info.get("gpus")
    gpus: list[dict[str, Any]] = raw_gpus if isinstance(raw_gpus, list) else []
    max_mb = max((int(g.get("total_vram_mb", 0) or 0) for g in gpus), default=0)
    recommended = 65536 if max_mb >= 14000 else (32768 if max_mb >= 7000 else 16384)
    effective = configured if configured > 0 else 4096
    is_low = effective < 16384
    return {
        "configured": configured,
        "effective_est": effective,
        "recommended": recommended,
        "status": "WARN" if is_low else "OK",
        "hint": (
            f"Ollama defaults to 4K context; set OLLAMA_CONTEXT_LENGTH={recommended} to prevent coding-agent context truncation."
            if is_low
            else f"OLLAMA_CONTEXT_LENGTH={configured} configured."
        ),
    }


def run_preflight(ollama_url: str) -> dict[str, Any]:
    py = check_python()
    sq = check_sqlite()
    ol = check_ollama(ollama_url)
    gpu = check_gpu()
    if ol.get("status") == "OK" and ol.get("provider") == "ollama":
        ol["context_length"] = _check_ollama_context_length(gpu)
    comp = check_companions()
    cfg = check_configs()

    critical_ok = all(x["status"] == "OK" for x in (py, sq, cfg))
    return {
        "overall": "PASS" if critical_ok else "FAIL",
        "checks": {
            "python": py,
            "sqlite": sq,
            "ollama": ol,
            "gpu": gpu,
            "companions": comp,
            "configs": cfg,
        },
    }


def print_human_report(report: dict[str, Any]) -> None:
    checks = report["checks"]
    py = checks["python"]
    sq = checks["sqlite"]
    ol = checks["ollama"]
    gpu = checks["gpu"]
    comp = checks["companions"]
    cfg = checks["configs"]

    print("=== TierForge Pre-Flight Check ===")
    print(f"[ {py['status']:4s} ] Python     : {py['version']} ({py['platform']})")
    print(f"[ {sq['status']:4s} ] SQLite3    : {sq['version']} (WAL={sq['wal_mode']})")

    if ol["status"] == "OK":
        sample = ", ".join(ol["models_sample"]) if ol["models_sample"] else "none pulled yet"
        print(
            f"[ {ol['status']:4s} ] Ollama     : {ol['endpoint']} "
            f"({ol['models_count']} models: {sample})"
        )
    else:
        print(f"[ {ol['status']:4s} ] Ollama     : {ol['endpoint']} — {ol['note']}")

    if gpu["gpus"]:
        gpu_desc = "; ".join(
            f"{g['name']} ({g['free_vram_mb']}/{g['total_vram_mb']} MB free)"
            for g in gpu["gpus"]
        )
        print(f"[ {gpu['status']:4s} ] GPU/VRAM   : {gpu['profile']} — {gpu_desc}")
    else:
        print(f"[ {gpu['status']:4s} ] GPU/VRAM   : {gpu['profile']} ({gpu['backend']})")

    detected_list = [k for k, v in comp["detected"].items() if v]
    comp_str = ", ".join(detected_list) if detected_list else "none"
    print(f"[ {comp['status']:4s} ] Companions : {comp_str}")
    for note in comp["notes"]:
        print(f"         NOTE       : {note}")

    bad_cfgs = [k for k, v in cfg["files"].items() if v != "OK"]
    cfg_str = "all valid" if not bad_cfgs else f"issues: {', '.join(bad_cfgs)}"
    print(f"[ {cfg['status']:4s} ] Configs    : {cfg_str}")
    print(f"Overall: {report['overall']}")


def run_doctor_maintenance(*, dry_run: bool = False) -> dict[str, Any]:
    """Day-30 safe local self-healing: WAL checkpoint, >10 MiB JSONL rotation, and stale browser lock sweep."""
    from core.cdp_bridge import cleanup_stale_singleton_lock, get_default_profile_dir

    storage_res = maintain_runtime_storage(dry_run=dry_run)
    stale_locks = [] if dry_run else cleanup_stale_singleton_lock(get_default_profile_dir())
    on_path = shutil.which("vieforge") is not None
    return {
        "storage": storage_res,
        "stale_browser_locks_removed": stale_locks,
        "vieforge_on_path": on_path,
        "path_hint": "" if on_path else "Tip: if `vieforge` is not on PATH, invoke via `python -m core <command>`.",
    }


def main() -> int:
    ensure_utf8_stdio()
    parser = argparse.ArgumentParser(
        description="TierForge cross-platform pre-flight check & optional Day-30 local maintenance (--fix)."
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit compact JSON output for Tier 1 Cloud Agents.",
    )
    parser.add_argument(
        "--ollama-url",
        default=os.environ.get("TIERFORGE_LLM_BASE_URL", "http://127.0.0.1:11434"),
        help="Ollama base URL (default: $TIERFORGE_LLM_BASE_URL or http://127.0.0.1:11434).",
    )
    parser.add_argument(
        "--strict",
        action="store_true",
        help="Return non-zero exit code if Ollama is unreachable.",
    )
    parser.add_argument(
        "--fix",
        action="store_true",
        help="Run safe local Day-30 maintenance (SQLite WAL truncate checkpoint, >10 MiB log rotation, stale lock sweep).",
    )
    args = parser.parse_args()

    report = run_preflight(args.ollama_url)
    if args.fix:
        report["maintenance"] = run_doctor_maintenance(dry_run=False)
    if args.json:
        print(json.dumps(report, indent=2))
    else:
        print_human_report(report)
        if args.fix:
            maint = report["maintenance"]
            st = maint["storage"]
            print(
                f"[ FIX  ] Maintenance: WAL checkpointed={len(st['sqlite_checkpointed'])} DB(s), "
                f"logs rotated={len(st['logs_rotated'])}, stale browser locks={len(maint['stale_browser_locks_removed'])}"
            )
            if maint["path_hint"]:
                print(f"         {maint['path_hint']}")

    if report["overall"] != "PASS":
        return 1
    if args.strict and report["checks"]["ollama"]["status"] != "OK":
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
