"""OS-Isolated Subprocess Runner for Tier 3 GPU Workers & Trimmed Shell Execution.

Runs heavy or verbose commands inside a child process so the OS kernel reclaims 100% of
RAM/VRAM cleanly on exit, while automatically trimming stdout/stderr for Tier 1 context.
Zero OS mutations; 100% Python stdlib.
"""

from __future__ import annotations

import contextlib
import ctypes
import os
import re
import shutil
import signal
import subprocess
import sys
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Mapping, Sequence

from core.concurrency import exclusive_gpu_lock
from core.output_trimmer import trim_output
from core.vram_manager import (
    VRAMPhaseRecord,
    unload_ollama_model,
    vram_phase_profiler,
    wait_for_free_vram,
)

_SECRET_ENV_KEY_RE = re.compile(
    r"(?:API_KEY|SECRET_KEY|ACCESS_TOKEN|AUTH_TOKEN|PRIVATE_KEY|PASSWORD|AWS_SECRET|"
    r"GITHUB_TOKEN|OPENAI_API_KEY|ANTHROPIC_API_KEY|GEMINI_API_KEY|SLACK_TOKEN)$",
    re.IGNORECASE,
)


def sanitize_child_env(
    base_env: Mapping[str, str],
    explicit_overrides: Mapping[str, str] | None = None,
    *,
    strip_secrets: bool = True,
) -> dict[str, str]:
    """Build a child process env, stripping inherited secret variables unless explicitly passed."""
    cleaned = (
        {k: v for k, v in base_env.items() if not _SECRET_ENV_KEY_RE.search(k)}
        if strip_secrets
        else dict(base_env)
    )
    cleaned.setdefault("PYTHONUTF8", "1")
    cleaned.setdefault("PYTHONIOENCODING", "utf-8")
    if explicit_overrides:
        cleaned.update(explicit_overrides)
    return cleaned


_ENV_VAR_PATH_RE = re.compile(r"(?:%[A-Za-z_][A-Za-z0-9_]*%|\$\{?[A-Za-z_][A-Za-z0-9_]*\}?)")
_KV_KEY_RE = re.compile(r"^[A-Za-z0-9_.\-]+$")


def _strip_quotes_and_at(raw: str) -> str:
    """Strip surrounding quotes/whitespace and repeated leading `@` response-file prefixes."""
    val = raw.strip()
    while val:
        updated = val.strip().strip('"').strip("'").lstrip("@").strip()
        if updated == val:
            break
        val = updated
    return val


def _looks_like_path_token(val: str) -> bool:
    return bool(
        val
        and (
            val.lower().startswith("file://")
            or ".." in val
            or val.startswith(("/", "\\", "~"))
            or (len(val) >= 2 and val[1] == ":")
            or (_ENV_VAR_PATH_RE.search(val) is not None and ("/" in val or "\\" in val))
        )
    )


def _extract_path_candidate(arg: str) -> str | None:
    """Extract a filesystem path candidate from a CLI argument (including flags, `@`, `key=val`, `~`, env vars, and `file://`)."""
    if not arg:
        return None
    val = arg
    if val.startswith("@") and len(val) > 1:
        # Handle repeated response-file syntax like `@../escape.txt` or `@@../escape.txt`
        val = _strip_quotes_and_at(val)
        if not val:
            return None
    if val.startswith("-"):
        if "=" in val:
            _, rhs = val.split("=", 1)
            val = _strip_quotes_and_at(rhs)
            if not val:
                return None
        elif len(val) > 2 and not val.startswith("--"):
            # Handle attached short flags like `-o../outside.txt`, `-o@../escape.txt`, or `-I/etc/passwd`
            attached = _strip_quotes_and_at(val[2:])
            if _looks_like_path_token(attached):
                val = attached
            else:
                return None
        else:
            return None
    elif "=" in val:
        lhs, rhs = val.split("=", 1)
        if _KV_KEY_RE.match(lhs):
            rhs_clean = _strip_quotes_and_at(rhs)
            if _looks_like_path_token(rhs_clean):
                val = rhs_clean

    low = val.lower()
    if low.startswith("file://"):
        parsed_path = val[7:]
        if parsed_path.lower().startswith("localhost/"):
            parsed_path = parsed_path[9:]
        elif parsed_path and not parsed_path.startswith("/"):
            # Remote host in file://host/share -> treat as UNC path so sandbox rejects it
            return "//" + parsed_path
        # Handle Windows `file:///C:/...` -> `C:/...`
        if len(parsed_path) >= 3 and parsed_path[0] == "/" and parsed_path[2] == ":":
            parsed_path = parsed_path[1:]
        return parsed_path or "/"
    if "://" in val:
        return None
    if _looks_like_path_token(val):
        return val
    return None


def _enforce_sandbox_root(
    cmd_list: list[str],
    cwd: Path | str | None,
    sandbox_root: Path | str,
) -> None:
    """Ensure child working directory and any explicit path arguments stay inside `sandbox_root`."""
    root = Path(sandbox_root).resolve()
    effective_cwd = Path(cwd).resolve() if cwd else Path.cwd().resolve()
    try:
        effective_cwd.relative_to(root)
    except ValueError as exc:
        raise PermissionError(
            f"Sandbox violation: cwd '{effective_cwd}' escapes sandbox_root '{root}'."
        ) from exc

    for arg in cmd_list[1:]:
        candidate_str = _extract_path_candidate(arg)
        if candidate_str is None:
            continue
        if _ENV_VAR_PATH_RE.search(candidate_str):
            expanded = os.path.expandvars(candidate_str)
            if _ENV_VAR_PATH_RE.search(expanded):
                raise PermissionError(
                    f"Sandbox violation: argument '{arg}' contains unexpanded env-var path outside sandbox_root '{root}'."
                )
            candidate_str = expanded
        if candidate_str.startswith(("\\\\", "//")):
            raise PermissionError(
                f"Sandbox violation: argument '{arg}' uses UNC/network path outside sandbox_root '{root}'."
            )
        if os.name != "nt" and len(candidate_str) >= 2 and candidate_str[1] == ":":
            raise PermissionError(
                f"Sandbox violation: argument '{arg}' uses drive-qualified path outside sandbox_root '{root}'."
            )
        forms = (
            (candidate_str, candidate_str.replace("\\", "/"))
            if "\\" in candidate_str
            else (candidate_str,)
        )
        for form in forms:
            candidate = Path(form).expanduser()
            resolved = candidate.resolve() if candidate.is_absolute() else (effective_cwd / candidate).resolve()
            try:
                resolved.relative_to(root)
            except ValueError as exc:
                raise PermissionError(
                    f"Sandbox violation: argument '{arg}' resolves outside sandbox_root '{root}'."
                ) from exc


class VRAMInsufficientError(RuntimeError):
    """Raised when pre-flight free VRAM is below the required threshold."""


_JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS = 9
_JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE = 0x00002000


class _JobObjectBasicLimitInfo(ctypes.Structure):
    _fields_ = [
        ("PerProcessUserTimeLimit", ctypes.c_int64),
        ("PerJobUserTimeLimit", ctypes.c_int64),
        ("LimitFlags", ctypes.c_uint32),
        ("MinimumWorkingSetSize", ctypes.c_size_t),
        ("MaximumWorkingSetSize", ctypes.c_size_t),
        ("ActiveProcessLimit", ctypes.c_uint32),
        ("Affinity", ctypes.c_size_t),
        ("PriorityClass", ctypes.c_uint32),
        ("SchedulingClass", ctypes.c_uint32),
    ]


class _IOCounters(ctypes.Structure):
    _fields_ = [
        ("ReadOperationCount", ctypes.c_uint64),
        ("WriteOperationCount", ctypes.c_uint64),
        ("OtherOperationCount", ctypes.c_uint64),
        ("ReadTransferCount", ctypes.c_uint64),
        ("WriteTransferCount", ctypes.c_uint64),
        ("OtherTransferCount", ctypes.c_uint64),
    ]


class _JobObjectExtendedLimitInfo(ctypes.Structure):
    _fields_ = [
        ("BasicLimitInformation", _JobObjectBasicLimitInfo),
        ("IoInfo", _IOCounters),
        ("ProcessMemoryLimit", ctypes.c_size_t),
        ("JobMemoryLimit", ctypes.c_size_t),
        ("PeakProcessMemoryUsed", ctypes.c_size_t),
        ("PeakJobMemoryUsed", ctypes.c_size_t),
    ]


def _create_win32_kill_on_close_job() -> int | None:
    """Create a Win32 Job Object configured with KILL_ON_JOB_CLOSE (returns handle or None)."""
    if os.name != "nt":
        return None
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return None
    kernel32 = windll.kernel32
    kernel32.CreateJobObjectW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p]
    kernel32.CreateJobObjectW.restype = ctypes.c_void_p
    kernel32.SetInformationJobObject.argtypes = [
        ctypes.c_void_p,
        ctypes.c_int,
        ctypes.c_void_p,
        ctypes.c_uint32,
    ]
    kernel32.SetInformationJobObject.restype = ctypes.c_int
    kernel32.CloseHandle.argtypes = [ctypes.c_void_p]
    kernel32.CloseHandle.restype = ctypes.c_int

    job_handle = kernel32.CreateJobObjectW(None, None)
    if not job_handle:
        return None
    info = _JobObjectExtendedLimitInfo()
    info.BasicLimitInformation.LimitFlags = _JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
    ok = kernel32.SetInformationJobObject(
        job_handle,
        _JOB_OBJECT_EXTENDED_LIMIT_INFORMATION_CLASS,
        ctypes.byref(info),
        ctypes.sizeof(info),
    )
    if not ok:
        kernel32.CloseHandle(job_handle)
        return None
    return int(job_handle)


def _assign_proc_to_win32_job(job_handle: int | None, proc: subprocess.Popen[str]) -> bool:
    """Attach a running Windows Popen child to a Job Object for process-tree cleanup."""
    if not job_handle or os.name != "nt":
        return False
    windll = getattr(ctypes, "windll", None)
    proc_handle = getattr(proc, "_handle", None)
    if windll is None or not proc_handle:
        return False
    kernel32 = windll.kernel32
    kernel32.AssignProcessToJobObject.argtypes = [ctypes.c_void_p, ctypes.c_void_p]
    kernel32.AssignProcessToJobObject.restype = ctypes.c_int
    return bool(kernel32.AssignProcessToJobObject(ctypes.c_void_p(job_handle), ctypes.c_void_p(int(proc_handle))))


def _close_win32_handle(handle: int | None) -> None:
    if not handle or os.name != "nt":
        return
    windll = getattr(ctypes, "windll", None)
    if windll is None:
        return
    with contextlib.suppress(OSError):
        windll.kernel32.CloseHandle(ctypes.c_void_p(handle))


def detect_os_sandbox_backend() -> str:
    """Detect the strongest available OS-level isolation backend on the current host."""
    if os.name == "nt":
        return "windows-job-object"
    if sys.platform.startswith("linux") and shutil.which("bwrap"):
        return "bwrap"
    if sys.platform == "darwin" and shutil.which("sandbox-exec"):
        return "sandbox-exec"
    return "posix-pgid"


def build_os_sandbox_command(
    cmd_list: list[str],
    *,
    sandbox_root: Path | str | None,
    cwd: Path | str | None = None,
    backend: str | None = None,
) -> tuple[list[str], str]:
    """Optionally wrap a command with Linux `bwrap` or macOS `sandbox-exec` when requested."""
    active = backend or detect_os_sandbox_backend()
    if sandbox_root is None:
        return list(cmd_list), active
    root = Path(sandbox_root).resolve()
    effective_cwd = Path(cwd).resolve() if cwd else root

    if active == "bwrap" and shutil.which("bwrap"):
        wrapped = [
            "bwrap",
            "--ro-bind",
            "/",
            "/",
            "--dev",
            "/dev",
            "--proc",
            "/proc",
            "--bind",
            str(root),
            str(root),
            "--chdir",
            str(effective_cwd),
            "--die-with-parent",
            "--",
            *cmd_list,
        ]
        return wrapped, "bwrap"

    if active == "sandbox-exec" and shutil.which("sandbox-exec"):
        escaped_root = str(root).replace("\\", "\\\\").replace('"', '\\"')
        profile = (
            "(version 1)"
            "(allow default)"
            "(deny file-write*)"
            f'(allow file-write* (subpath "{escaped_root}") (subpath "/tmp") (subpath "/private/tmp") (literal "/dev/null"))'
        )
        return ["sandbox-exec", "-p", profile, *cmd_list], "sandbox-exec"

    return list(cmd_list), active


@dataclass
class SubprocessResult:
    command: list[str]
    returncode: int
    stdout_trimmed: str
    stderr_trimmed: str
    raw_chars: int
    trimmed_chars: int
    saved_pct: float
    duration_s: float
    timed_out: bool = False
    vram_record: dict[str, Any] | None = None
    isolation_backend: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def run_isolated(
    command: Sequence[str],
    *,
    cwd: Path | str | None = None,
    env: dict[str, str] | None = None,
    timeout_sec: float = 300.0,
    check_vram: bool = False,
    min_free_vram_mb: int | None = None,
    unload_ollama_before: bool = False,
    profile_vram: bool = False,
    exclusive_gpu: bool = False,
    stage_name: str = "subprocess",
    job_id: str = "",
    max_output_lines: int = 60,
    max_output_chars: int = 4000,
    strip_secret_env: bool = True,
    sandbox_root: Path | str | None = None,
    os_sandbox: bool = False,
    kill_process_tree: bool = True,
) -> SubprocessResult:
    """Execute a command in an isolated child process with optional VRAM guard, OS sandbox & log trimming."""
    cmd_list = [str(c) for c in command]
    if sandbox_root is not None:
        _enforce_sandbox_root(cmd_list, cwd=cwd, sandbox_root=sandbox_root)

    exec_cmd = list(cmd_list)
    isolation_backend = detect_os_sandbox_backend()
    if os_sandbox and sandbox_root is not None:
        exec_cmd, isolation_backend = build_os_sandbox_command(
            cmd_list,
            sandbox_root=sandbox_root,
            cwd=cwd,
            backend=isolation_backend,
        )

    def _run_body() -> SubprocessResult:
        if unload_ollama_before:
            unload_ollama_model(timeout=5.0, settle_sec=0.5)

        if check_vram:
            ok, status = wait_for_free_vram(
                min_free_mb=min_free_vram_mb,
                timeout_sec=10.0,
                allow_cpu_fallback=True,
            )
            if not ok:
                free_info = f"{status.free_mb}/{status.total_mb} MB" if status else "unknown"
                raise VRAMInsufficientError(
                    f"VRAM_INSUFFICIENT: free VRAM ({free_info}) below threshold."
                )

        merged_env = sanitize_child_env(
            os.environ,
            explicit_overrides=env,
            strip_secrets=strip_secret_env,
        )

        t0 = time.perf_counter()
        timed_out = False
        raw_stdout = ""
        raw_stderr = ""
        returncode = -1
        vram_rec: VRAMPhaseRecord | None = None

        def _exec() -> None:
            nonlocal timed_out, raw_stdout, raw_stderr, returncode
            job_handle = _create_win32_kill_on_close_job() if (kill_process_tree and os.name == "nt") else None
            popen_kwargs: dict[str, Any] = {
                "cwd": str(cwd) if cwd else None,
                "env": merged_env,
                "stdout": subprocess.PIPE,
                "stderr": subprocess.PIPE,
                "text": True,
                "encoding": "utf-8",
                "errors": "replace",
            }
            if kill_process_tree and os.name != "nt":
                popen_kwargs["start_new_session"] = True

            proc: subprocess.Popen[str] | None = None
            try:
                proc = subprocess.Popen(exec_cmd, **popen_kwargs)
                if job_handle is not None:
                    _assign_proc_to_win32_job(job_handle, proc)
                stdout_str, stderr_str = proc.communicate(timeout=timeout_sec)
                returncode = int(proc.returncode if proc.returncode is not None else -1)
                raw_stdout = stdout_str or ""
                raw_stderr = stderr_str or ""
            except subprocess.TimeoutExpired as exc:
                timed_out = True
                returncode = 124
                # Terminate full process tree immediately before draining remaining pipe buffers
                if job_handle is not None:
                    _close_win32_handle(job_handle)
                    job_handle = None
                if proc is not None:
                    if kill_process_tree and os.name != "nt":
                        killpg_fn = getattr(os, "killpg", None)
                        sigkill = getattr(signal, "SIGKILL", signal.SIGTERM)
                        if killpg_fn is not None:
                            try:
                                killpg_fn(proc.pid, sigkill)
                            except OSError:
                                proc.kill()
                        else:
                            proc.kill()
                    else:
                        with contextlib.suppress(OSError):
                            proc.kill()
                    try:
                        rem_out, rem_err = proc.communicate(timeout=3.0)
                    except (subprocess.TimeoutExpired, OSError):
                        rem_out, rem_err = "", ""
                else:
                    rem_out, rem_err = "", ""
                exc_out = exc.stdout.decode("utf-8", errors="replace") if isinstance(exc.stdout, bytes) else (exc.stdout or "")
                exc_err = exc.stderr.decode("utf-8", errors="replace") if isinstance(exc.stderr, bytes) else (exc.stderr or "")
                raw_stdout = (exc_out or "") + (rem_out or "")
                raw_stderr = (
                    (exc_err or "")
                    + (rem_err or "")
                    + f"\n[TierForge] Process timed out after {timeout_sec}s."
                )
            finally:
                if job_handle is not None:
                    _close_win32_handle(job_handle)

        if profile_vram:
            with vram_phase_profiler(stage_name, job_id=job_id) as holder:
                _exec()
            vram_rec = holder.get("record")
        else:
            _exec()

        duration_s = round(time.perf_counter() - t0, 3)
        out_trim = trim_output(raw_stdout, max_lines=max_output_lines, max_chars=max_output_chars)
        err_trim = trim_output(raw_stderr, max_lines=max_output_lines, max_chars=max_output_chars)

        raw_total = out_trim.raw_chars + err_trim.raw_chars
        trimmed_total = out_trim.trimmed_chars + err_trim.trimmed_chars
        saved_pct = (
            round(max(0.0, (raw_total - trimmed_total) / raw_total) * 100.0, 1)
            if raw_total > 0
            else 0.0
        )

        return SubprocessResult(
            command=cmd_list,
            returncode=returncode,
            stdout_trimmed=out_trim.text,
            stderr_trimmed=err_trim.text,
            raw_chars=raw_total,
            trimmed_chars=trimmed_total,
            saved_pct=saved_pct,
            duration_s=duration_s,
            timed_out=timed_out,
            vram_record=asdict(vram_rec) if vram_rec is not None else None,
            isolation_backend=isolation_backend,
        )

    if exclusive_gpu:
        with exclusive_gpu_lock(timeout_sec=max(30.0, timeout_sec)):
            return _run_body()
    return _run_body()
