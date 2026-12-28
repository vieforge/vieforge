"""Cross-platform asset and writable runtime-directory resolver (100% Python stdlib).

Supports both:
  1. Editable / git clone checkouts (`REPO_ROOT/config/...`, `REPO_ROOT/skills/...`, `REPO_ROOT/data/...`)
  2. Clean wheel installs (`pip install vieforge`) where bundled assets live under
     `core/_bundled_assets/...` and runtime state defaults to `TIERFORGE_DATA_DIR` or
     `<cwd>/.vieforge` instead of writing inside read-only `site-packages`.
"""

from __future__ import annotations

import contextlib
import gzip
import os
import shutil
import sqlite3
import ssl
import sys
import tempfile
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

PACKAGE_DIR = Path(__file__).resolve().parent
REPO_ROOT = PACKAGE_DIR.parent
BUNDLED_ASSETS_DIR = PACKAGE_DIR / "_bundled_assets"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ORIG_URLOPEN = urllib.request.urlopen


def ensure_utf8_stdio() -> None:
    """Safely switch stdin/stdout/stderr to UTF-8 with replacement on legacy Windows consoles (cp1252)."""
    for stream in (sys.stdin, sys.stdout, sys.stderr):
        reconf = getattr(stream, "reconfigure", None)
        if callable(reconf):
            with contextlib.suppress(OSError, ValueError, AttributeError):
                reconf(encoding="utf-8", errors="replace")


def is_loopback_url(url: str) -> bool:
    """Return True if `url` targets localhost (`127.0.0.1`, `localhost`, or `[::1]`)."""
    try:
        host = (urlparse(str(url or "").strip()).hostname or "").lower()
    except ValueError:
        return False
    return host in _LOOPBACK_HOSTS


def urlopen_loopback_safe(req_or_url: Any, *, timeout: float = 10.0) -> Any:
    """Open an HTTP/HTTPS URL while bypassing corporate HTTP_PROXY for localhost endpoints.

    - Respects `monkeypatch.setattr(urllib.request, "urlopen", ...)` in unit tests automatically.
    - For loopback endpoints (`127.0.0.1`, `localhost`, `::1`), uses `ProxyHandler({})` so enterprise
      `HTTP_PROXY` / Windows system proxy policies never break local Ollama, CDP, or Extension Bridge calls.
    - For external HTTPS endpoints, honors optional `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` corporate CAs.
    """
    if urllib.request.urlopen is not _ORIG_URLOPEN:
        return urllib.request.urlopen(req_or_url, timeout=timeout)

    raw_url = req_or_url.full_url if isinstance(req_or_url, urllib.request.Request) else str(req_or_url)
    if is_loopback_url(raw_url):
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        return opener.open(req_or_url, timeout=timeout)

    ca_bundle = (os.getenv("SSL_CERT_FILE") or os.getenv("REQUESTS_CA_BUNDLE") or "").strip()
    if ca_bundle and Path(ca_bundle).is_file() and raw_url.lower().startswith("https://"):
        ctx = ssl.create_default_context(cafile=ca_bundle)
        return _ORIG_URLOPEN(req_or_url, timeout=timeout, context=ctx)
    return _ORIG_URLOPEN(req_or_url, timeout=timeout)


def _is_dir_writable(path: Path) -> bool:
    try:
        path.mkdir(parents=True, exist_ok=True)
        probe = path / ".vf_write_probe"
        probe.write_text("ok", encoding="utf-8")
        probe.unlink(missing_ok=True)
        return True
    except OSError:
        return False


def is_source_checkout() -> bool:
    """Return True when running directly from a source repository checkout."""
    return (REPO_ROOT / "pyproject.toml").is_file() and (REPO_ROOT / "config").is_dir()


def resolve_asset(rel_path: str) -> Path:
    """Resolve a read-only project asset from source checkout or bundled wheel data."""
    normalized = rel_path.replace("\\", "/").lstrip("/")
    source_candidate = REPO_ROOT / normalized
    if source_candidate.exists():
        return source_candidate
    bundled_candidate = BUNDLED_ASSETS_DIR / normalized
    if bundled_candidate.exists():
        return bundled_candidate
    return source_candidate


def default_data_dir() -> Path:
    """Return the default writable directory for SQLite state, logs, and generated configs."""
    env_dir = os.getenv("TIERFORGE_DATA_DIR", "").strip()
    if env_dir:
        return Path(env_dir).expanduser().resolve()
    if is_source_checkout():
        return REPO_ROOT / "data"
    local_candidate = Path.cwd() / ".vieforge"
    if _is_dir_writable(local_candidate):
        return local_candidate
    home_candidate = Path.home() / ".vieforge"
    if _is_dir_writable(home_candidate):
        return home_candidate
    return Path(tempfile.gettempdir()) / "vieforge"


def maintain_runtime_storage(
    data_dir: Path | None = None,
    *,
    max_log_bytes: int = 10 * 1024 * 1024,
    max_backups: int = 3,
    dry_run: bool = False,
) -> dict[str, Any]:
    """Day-30 local hygiene: checkpoint SQLite WAL files and rotate oversized JSONL logs (100% stdlib)."""
    root = (data_dir or default_data_dir()).expanduser().resolve()
    report: dict[str, Any] = {
        "data_dir": str(root),
        "writable": _is_dir_writable(root) if not dry_run else root.exists(),
        "dry_run": dry_run,
        "sqlite_checkpointed": [],
        "logs_rotated": [],
        "errors": [],
    }
    if not root.is_dir():
        return report

    for db_file in sorted(root.glob("*.db")):
        if dry_run:
            report["sqlite_checkpointed"].append(db_file.name)
            continue
        try:
            with sqlite3.connect(db_file, timeout=3.0) as conn:
                conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                conn.execute("PRAGMA optimize")
            report["sqlite_checkpointed"].append(db_file.name)
        except sqlite3.Error as exc:
            report["errors"].append(f"sqlite:{db_file.name}: {exc}")

    for log_file in sorted(root.glob("*.jsonl")):
        try:
            size = log_file.stat().st_size
        except OSError:
            continue
        if size <= max_log_bytes:
            continue
        report["logs_rotated"].append({"file": log_file.name, "size_bytes": size})
        if dry_run:
            continue
        rotating_path: Path | None = None
        tmp_gz_path: Path | None = None
        try:
            # Atomically move the live log aside before compressing so concurrent writers never lose lines.
            rot_fd, rot_name = tempfile.mkstemp(prefix=f".{log_file.name}.", suffix=".rotating", dir=str(root))
            os.close(rot_fd)
            rotating_path = Path(rot_name)
            os.replace(log_file, rotating_path)
            # Recreate an empty live log without truncating any line appended concurrently.
            with contextlib.suppress(OSError):
                log_file.open("a", encoding="utf-8").close()

            gz_fd, gz_name = tempfile.mkstemp(prefix=f".{log_file.name}.", suffix=".tmp.gz", dir=str(root))
            os.close(gz_fd)
            tmp_gz_path = Path(gz_name)
            with rotating_path.open("rb") as src, gzip.open(tmp_gz_path, "wb") as dst:
                shutil.copyfileobj(src, dst)

            for idx in range(max_backups, 1, -1):
                older = log_file.with_name(f"{log_file.name}.{idx - 1}.gz")
                target = log_file.with_name(f"{log_file.name}.{idx}.gz")
                if older.is_file():
                    os.replace(older, target)
            gz_path = log_file.with_name(f"{log_file.name}.1.gz")
            os.replace(tmp_gz_path, gz_path)
            tmp_gz_path = None
            rotating_path.unlink(missing_ok=True)
            rotating_path = None
        except FileNotFoundError:
            if tmp_gz_path is not None:
                tmp_gz_path.unlink(missing_ok=True)
            if rotating_path is not None:
                rotating_path.unlink(missing_ok=True)
        except OSError as exc:
            if tmp_gz_path is not None:
                tmp_gz_path.unlink(missing_ok=True)
            report["errors"].append(f"rotate:{log_file.name}: {exc}")

    return report
