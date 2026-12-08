"""Deep hardening & coverage tests: subprocess sandbox, snapshot atomicity, repair_loop MAX_PATH,
plus behavioral fakes for cdp_bridge, vram_manager, license_audit, and repo_map."""

from __future__ import annotations

import http.server
import json
import socket
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any
from unittest import mock

import pytest

import core.cdp_bridge as cdp_mod
import core.license_audit as lic_mod
import core.vram_manager as vram_mod
from core.repair_loop import RepairLoopManager
from core.repo_map import (
    _extract_generic_summary,
    _extract_python_summary,
    _module_key_from_relpath,
    build_repo_map,
)
from core.subprocess_runner import _enforce_sandbox_root, _extract_path_candidate, run_isolated
from core.workspace_snapshot import WorkspaceSnapshotManager

# ---------------------------------------------------------------------------
# 1. core/subprocess_runner.py — Sandbox Bypass Fixes & Full Mutation Coverage
# ---------------------------------------------------------------------------


def test_subprocess_runner_sandbox_blocks_flag_equals_tilde_file_uri_and_drive_paths(tmp_path: Path) -> None:
    box = tmp_path / "sandbox"
    box.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    inside_file = box / "sub" / "ok.txt"
    inside_file.parent.mkdir()

    # Path candidate extractor edge cases
    assert _extract_path_candidate("") is None
    assert _extract_path_candidate("--verbose") is None
    assert _extract_path_candidate("--flag=") is None
    assert _extract_path_candidate("https://example.com/a/b") is None
    assert _extract_path_candidate("--url=https://example.com") is None
    assert _extract_path_candidate("abc") is None
    assert _extract_path_candidate("C:") == "C:"
    assert _extract_path_candidate("--out=../../secret.env") == "../../secret.env"
    assert _extract_path_candidate("file:///C:/Windows/win.ini") == "C:/Windows/win.ini"
    assert _extract_path_candidate("file:///C:") == "C:"
    assert _extract_path_candidate("file:///etc/passwd") == "/etc/passwd"
    assert _extract_path_candidate("~/secret.env") == "~/secret.env"

    # All escape forms MUST raise PermissionError
    escape_cmds = [
        ["tool", "--output=../../secret.env"],
        ["tool", f"--file={outside / 'evil.txt'}"],
        ["tool", "~/secret.env"],
        ["tool", "file:///C:/Windows/win.ini"],
        ["tool", "file:///etc/passwd"],
        ["tool", str(outside / "abs_escape.txt")],
    ]
    for cmd in escape_cmds:
        with pytest.raises(PermissionError, match="Sandbox violation"):
            _enforce_sandbox_root(cmd, cwd=box, sandbox_root=box)

    # Safe args inside sandbox + non-path flags + HTTP URLs pass cleanly
    _enforce_sandbox_root(
        ["tool", "--verbose", "--timeout=30", "https://example.com", f"--out={inside_file}", str(inside_file)],
        cwd=box,
        sandbox_root=box,
    )


def test_subprocess_runner_stderr_timeout_and_exact_saved_pct(tmp_path: Path) -> None:
    # 1. Non-empty stdout + stderr + long noisy output verifies exact raw/trimmed/saved_pct/duration_s
    noisy_script = "import sys; print('line\\n' * 120); print('err_detail', file=sys.stderr)"
    res = run_isolated(
        [sys.executable, "-c", noisy_script],
        cwd=tmp_path,
        sandbox_root=tmp_path,
        max_output_lines=10,
        max_output_chars=300,
    )
    assert res.returncode == 0
    assert res.timed_out is False
    assert "err_detail" in res.stderr_trimmed
    assert res.raw_chars > res.trimmed_chars > 0
    assert 0.0 < res.saved_pct <= 100.0
    assert 0.0 <= res.duration_s < 15.0

    # 2. Exact raw/trimmed addition across stdout + stderr (5 + 5 == 10, never 5 - 5 == 0) & empty output
    exact_res = run_isolated(
        [sys.executable, "-c", "import sys; sys.stdout.write('12345'); sys.stderr.write('abcde')"],
        cwd=tmp_path,
        sandbox_root=tmp_path,
    )
    assert exact_res.raw_chars == 10 and exact_res.trimmed_chars == 10

    empty_res = run_isolated([sys.executable, "-c", "pass"], cwd=tmp_path, sandbox_root=tmp_path)
    assert empty_res.raw_chars == 0 and empty_res.saved_pct == 0.0

    # 3. TimeoutExpired captures partial stdout/stderr (both bytes and str stderr) and appends timeout banner
    to_exc = subprocess.TimeoutExpired(
        cmd=["py", "-c", "loop"],
        timeout=0.5,
        output="partial_out_text",
        stderr=b"partial_err_bytes",
    )
    fake_proc = mock.MagicMock()
    fake_proc.pid = 999999
    fake_proc._handle = None
    fake_proc.communicate.side_effect = [to_exc, ("", "")]
    with mock.patch("core.subprocess_runner.subprocess.Popen", return_value=fake_proc):
        t_res = run_isolated([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=0.5)
    assert t_res.timed_out is True
    assert t_res.returncode == 124
    assert "partial_out_text" in t_res.stdout_trimmed
    assert "partial_err_bytes" in t_res.stderr_trimmed
    assert "[TierForge] Process timed out" in t_res.stderr_trimmed

    to_str_exc = subprocess.TimeoutExpired(cmd=["py"], timeout=0.5, output=None, stderr="str_err_detail")
    fake_proc2 = mock.MagicMock()
    fake_proc2.pid = 999998
    fake_proc2._handle = None
    fake_proc2.communicate.side_effect = [to_str_exc, ("", "")]
    with mock.patch("core.subprocess_runner.subprocess.Popen", return_value=fake_proc2):
        t_res2 = run_isolated([sys.executable, "-c", "pass"], cwd=tmp_path, timeout_sec=0.5)
    assert "str_err_detail" in t_res2.stderr_trimmed


# ---------------------------------------------------------------------------
# 2. core/workspace_snapshot.py & core/repair_loop.py — Atomicity & MAX_PATH
# ---------------------------------------------------------------------------


def test_workspace_snapshot_no_orphan_dir_on_validation_failure_and_session_cap(tmp_path: Path) -> None:
    ok_file = tmp_path / "a.py"
    ok_file.write_text("x = 1\n", encoding="utf-8")
    sub_dir = tmp_path / "subdir"
    sub_dir.mkdir()

    snaps = WorkspaceSnapshotManager(tmp_path)
    with pytest.raises(ValueError, match="directory"):
        snaps.create_snapshot(["a.py", "subdir"], label="bad_dir")
    assert not snaps.snapshots_dir.exists() or list(snaps.snapshots_dir.glob("*")) == []

    with pytest.raises(ValueError, match="escapes repo root"):
        snaps.create_snapshot(["a.py", "../outside.py"], label="bad_escape")
    assert not snaps.snapshots_dir.exists() or list(snaps.snapshots_dir.glob("*")) == []

    mgr = RepairLoopManager(tmp_path)
    long_id = "session_" + ("x" * 300)
    p = mgr._session_path(long_id)
    assert len(p.stem) == 80
    assert p.parent == mgr.sessions_dir


# ---------------------------------------------------------------------------
# 3. core/cdp_bridge.py — Loopback Fakes & Cross-OS Browser Discovery
# ---------------------------------------------------------------------------


class _FakeHTTPServer:
    """Minimal loopback HTTP server for deterministic stdlib urllib tests."""

    def __init__(self, routes: dict[str, tuple[int, Any]]) -> None:
        self.routes = routes
        parent = self

        class _Handler(http.server.BaseHTTPRequestHandler):
            def do_GET(self) -> None:
                status, body = parent.routes.get(self.path, (404, {"error": "not found"}))
                raw = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_POST(self) -> None:
                n = int(self.headers.get("Content-Length", "0") or 0)
                if n > 0:
                    self.rfile.read(n)
                self.do_GET()

            def log_message(self, format: str, *args: Any) -> None:
                return

        self._srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.port = int(self._srv.server_address[1])
        self.url = f"http://127.0.0.1:{self.port}"
        self._thread = threading.Thread(target=self._srv.serve_forever, daemon=True)

    def __enter__(self) -> _FakeHTTPServer:
        self._thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self._srv.shutdown()
        self._srv.server_close()


def test_cdp_bridge_discovery_launch_and_router_with_loopback_fakes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # 1. CDPEndpoint.has_service all services
    ep_all = cdp_mod.CDPEndpoint(
        port=9222,
        url="http://127.0.0.1:9222",
        tabs=[
            "https://gemini.google.com/app",
            "https://labs.google/fx/tools/flow",
            "https://chatgpt.com/c/1",
            "https://claude.ai/chat/1",
        ],
    )
    for svc in ("gemini", "flow", "chatgpt", "claude", "other"):
        assert ep_all.has_service(svc) is True

    # 2. Profile dir override & find_free_port (success + exhausted range)
    monkeypatch.setenv("TIERFORGE_BROWSER_PROFILE", str(tmp_path / "prof"))
    assert cdp_mod.get_default_profile_dir() == tmp_path / "prof"
    monkeypatch.delenv("TIERFORGE_BROWSER_PROFILE", raising=False)
    assert cdp_mod.get_default_profile_dir().name == "browser-profile"

    port = cdp_mod.find_free_port(49200, 49250)
    assert 49200 <= port <= 49250
    with (
        mock.patch.object(socket.socket, "bind", side_effect=OSError("in use")),
        pytest.raises(RuntimeError, match="No free localhost TCP port"),
    ):
        cdp_mod.find_free_port(49200, 49201)

    # 3. Cross-OS browser detection with isolated fake executable (native OS safe)
    fake_chrome = tmp_path / "Google" / "Chrome" / "Application" / "chrome.exe"
    fake_chrome.parent.mkdir(parents=True)
    fake_chrome.write_bytes(b"exe")
    if cdp_mod.os.name == "nt":
        monkeypatch.setenv("PROGRAMFILES", str(tmp_path))
        monkeypatch.setenv("PROGRAMFILES(X86)", str(tmp_path / "x86"))
        monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
        detected = cdp_mod.detect_installed_browsers()
        assert any(b.name == "chrome" for b in detected)
    else:
        with mock.patch(
            "core.cdp_bridge.shutil.which",
            side_effect=lambda c: str(fake_chrome) if c == "google-chrome" else None,
        ):
            detected = cdp_mod.detect_installed_browsers()
            assert isinstance(detected, list)

    # 4. Real loopback HTTP fake for _probe_cdp_tabs, discover_cdp_endpoints, resolve_cdp_url & ThreeTierRouter
    routes = {
        "/json/list": (200, [{"type": "page", "url": "https://gemini.google.com/app"}, {"type": "worker", "url": "sw"}]),
        "/api/tags": (200, {"models": [{"name": "qwen2.5:7b"}]}),
        "/api/generate": (200, {"response": "  local_answer  "}),
    }
    with _FakeHTTPServer(routes) as srv:
        tabs = cdp_mod._probe_cdp_tabs(srv.port, timeout=2.0)
        assert tabs == ["https://gemini.google.com/app"]
        assert cdp_mod._probe_cdp_tabs(1, timeout=0.2) is None

        with mock.patch("core.cdp_bridge.subprocess.check_output", return_value=f"chrome.exe --remote-debugging-port={srv.port}"):
            scanned = cdp_mod._scan_process_cdp_ports()
            assert srv.port in scanned
        with mock.patch("core.cdp_bridge.subprocess.check_output", side_effect=OSError("no ps")):
            assert cdp_mod._scan_process_cdp_ports() == []

        monkeypatch.setenv("CHROME_CDP_PORT", str(srv.port))
        with mock.patch("core.cdp_bridge._scan_process_cdp_ports", return_value=[]):
            eps = cdp_mod.discover_cdp_endpoints(extra_ports=[], timeout=1.0)
            assert any(e.port == srv.port for e in eps)

        assert cdp_mod.resolve_cdp_url(preferred_url=srv.url, service="gemini") == srv.url

        # launch_managed_browser success & error paths (no real browser spawned)
        with (
            mock.patch("core.cdp_bridge.detect_installed_browsers", return_value=[]),
            pytest.raises(RuntimeError, match="No supported Chromium"),
        ):
            cdp_mod.launch_managed_browser()

        cand = [cdp_mod.BrowserCandidate("chrome", str(fake_chrome))]
        with (
            mock.patch("core.cdp_bridge.detect_installed_browsers", return_value=cand),
            mock.patch("core.cdp_bridge.subprocess.Popen"),
            mock.patch("core.cdp_bridge._probe_cdp_tabs", return_value=["https://gemini.google.com/app"]),
        ):
            launched = cdp_mod.launch_managed_browser(
                preferred_browser="chrome",
                port=srv.port,
                profile_dir=tmp_path / "p2",
                headless=True,
                wait_timeout=1.0,
            )
            assert launched.port == srv.port and launched.browser == "chrome"

        # ThreeTierRouter Ollama + health snapshot
        router = cdp_mod.ThreeTierRouter(ollama_base_url=f"{srv.url}/v1", ollama_model="qwen2.5:7b")
        assert router.ollama_base_url == srv.url
        assert router.check_tier05_ollama(timeout=2.0) is True
        assert router.run_tier05_ollama("hi", system="sys", timeout=2.0) == "local_answer"
        with (
            mock.patch("core.cdp_bridge.discover_cdp_endpoints", return_value=[ep_all]),
            mock.patch("core.cdp_bridge.detect_installed_browsers", return_value=cand),
        ):
            snap = router.health_snapshot()
            assert snap["tier0_local"] is True and snap["tier05_ollama"] is True
            assert snap["tier1_gemini_ready"] is True and snap["tier1_flow_ready"] is True


# ---------------------------------------------------------------------------
# 4. core/license_audit.py — Banned Code, Registry & Installed Dist Metadata
# ---------------------------------------------------------------------------


def test_license_audit_code_patterns_registry_and_installed_packages(tmp_path: Path) -> None:
    core_dir = tmp_path / "core"
    core_dir.mkdir()
    (core_dir / "bad.py").write_text(
        "# banned comment ignored\n"
        "import depthflow\n"
        "MSG = 'never use insightface in production'\n",
        encoding="utf-8",
    )
    rep = lic_mod.run_license_audit(project_root=tmp_path, check_installed_pkgs=False, require_model_registry=True)
    assert rep.passed is False
    assert rep.to_dict()["passed"] is False
    cats = {f.category for f in rep.findings}
    assert "code_import" in cats and "registry" in cats

    # Installed packages check with mocked distributions (1 banned FAIL + 1 AGPL WARN)
    fake_banned = mock.MagicMock(metadata={"Name": "depthflow", "License": "AGPL-3.0"})
    fake_warn = mock.MagicMock(metadata={"Name": "otherpkg", "License": "CC-BY-NC-4.0"})
    (core_dir / "bad.py").write_text("x = 1\n", encoding="utf-8")
    with mock.patch("core.license_audit.ilm.distributions", return_value=[fake_banned, fake_warn]):
        rep_pkg = lic_mod.run_license_audit(project_root=tmp_path, check_installed_pkgs=True)
        assert rep_pkg.passed is False
        assert any(f.severity == "FAIL" and f.component == "depthflow" for f in rep_pkg.findings)
        assert any(f.severity == "WARN" and f.component == "otherpkg" for f in rep_pkg.findings)

    # CLI main() exit codes
    with mock.patch("core.license_audit.run_license_audit", return_value=rep_pkg), pytest.raises(SystemExit) as ex:
        lic_mod.main()
    assert ex.value.code == 1


# ---------------------------------------------------------------------------
# 5. core/vram_manager.py — GPU Tiers, Wait, Ollama Unload & Flush
# ---------------------------------------------------------------------------


def test_vram_manager_tiers_wait_unload_and_flush() -> None:
    assert vram_mod.GPUStatus("RTX", used_mb=2000, total_mb=8192).free_mb == 6192
    assert vram_mod.recommend_local_model(vram_mod.GPUStatus("A", 1000, 24000))["profile"] == "high_vram"
    assert vram_mod.recommend_local_model(vram_mod.GPUStatus("B", 1000, 8192))["profile"] == "mid_vram_8gb"
    assert vram_mod.recommend_local_model(vram_mod.GPUStatus("C", 1000, 4096))["profile"] == "low_vram_4gb"
    assert vram_mod.recommend_local_model(vram_mod.GPUStatus("D", 0, 0))["profile"] == "cpu_only"

    with mock.patch("core.vram_manager.subprocess.check_output", return_value="RTX 3060 Ti, 1024, 8192\n"):
        st = vram_mod.query_gpu_status()
        assert st is not None and st.free_mb == 7168
    with mock.patch("core.vram_manager.subprocess.check_output", side_effect=OSError("no nvidia-smi")):
        assert vram_mod.query_gpu_status() is None

    # wait_for_free_vram: None (CPU fallback), immediate OK, and timeout False
    with mock.patch("core.vram_manager.query_gpu_status", return_value=None):
        assert vram_mod.wait_for_free_vram(min_free_mb=4096, allow_cpu_fallback=True) == (True, None)
        assert vram_mod.wait_for_free_vram(min_free_mb=4096, allow_cpu_fallback=False) == (False, None)
    low_gpu = vram_mod.GPUStatus("RTX", used_mb=7000, total_mb=8192)
    with (
        mock.patch("core.vram_manager.query_gpu_status", return_value=low_gpu),
        mock.patch("core.vram_manager.time.sleep"),
    ):
        ok_wait, st_wait = vram_mod.wait_for_free_vram(min_free_mb=4096, timeout_sec=0.0, poll_interval_sec=0.01)
        assert ok_wait is False and st_wait == low_gpu

    # Loopback HTTP fake testing stdlib _post_json, unload_ollama_model, free_http_gpu_server, free_comfyui_vram & flush
    routes = {"/api/generate": (200, {"done": True}), "/free": (200, {"ok": True})}
    with _FakeHTTPServer(routes) as srv:
        with mock.patch.object(vram_mod, "httpx", None):
            assert vram_mod.unload_ollama_model(model="qwen2.5:7b", base_url=f"{srv.url}/v1", settle_sec=0.0) is True
            assert vram_mod.free_http_gpu_server(srv.url) is True
            assert vram_mod.free_comfyui_vram(srv.url) is True
            with mock.patch("core.vram_manager.query_gpu_status", return_value=low_gpu):
                assert vram_mod.flush(base_url=srv.url, unload_ollama=True, settle_sec=0.0) == low_gpu

        # Error branches return False gracefully
        assert vram_mod.unload_ollama_model(base_url="http://127.0.0.1:1", timeout=0.2, settle_sec=0.0) is False
        assert vram_mod.free_http_gpu_server("http://127.0.0.1:1", timeout=0.2) is False
        assert vram_mod.free_comfyui_vram("http://127.0.0.1:1", timeout=0.2) is False


# ---------------------------------------------------------------------------
# 6. core/repo_map.py — Multi-Language Extraction, Arg Truncation & Bad Syntax
# ---------------------------------------------------------------------------


def test_repo_map_multilang_extraction_and_edge_cases(tmp_path: Path) -> None:
    assert _module_key_from_relpath("pkg/__init__.py") == "pkg"
    assert _module_key_from_relpath("pkg/mod.py") == "pkg.mod"

    # Python summary: *args, **kwargs, >5 args truncation, private skip, SyntaxError fallback
    py_src = (
        "from os import path\n"
        "def _private(): pass\n"
        "def big(a, b, c, d, e, *args, **kwargs): return a\n"
    )
    syms, imps = _extract_python_summary(py_src)
    assert "os" in imps
    assert not any("_private" in s for s in syms)
    assert any("def big(a, b, c, d, ...)" in s for s in syms)
    assert _extract_python_summary("def broken(:") == ([], [])

    # Generic summary: json (valid + invalid), ts/js imports, go, rust, markdown
    j_syms, _ = _extract_generic_summary("json", '{"name": "vieforge", "version": "0.6.1"}')
    assert "key:name" in j_syms and "key:version" in j_syms
    assert _extract_generic_summary("json", "{bad json") == ([], [])

    ts_syms, ts_imps = _extract_generic_summary("typescript", "import x from './util';\nexport function runApp() {}\n")
    assert "runApp" in ts_syms and "./util" in ts_imps

    go_syms, _ = _extract_generic_summary("go", "func HandleReq() {}\ntype Config struct{}\n")
    assert "HandleReq" in go_syms and "Config" in go_syms

    rs_syms, _ = _extract_generic_summary("rust", "pub fn compute() {}\npub struct Engine {}\n")
    assert "compute" in rs_syms and "Engine" in rs_syms

    md_syms, _ = _extract_generic_summary("markdown", "# Main Title\n## Setup Guide\n")
    assert any("Main Title" in s for s in md_syms)

    # Full build_repo_map across multilingual repo
    (tmp_path / "pkg").mkdir()
    (tmp_path / "pkg" / "__init__.py").write_text("from .core import run\n", encoding="utf-8")
    (tmp_path / "pkg" / "core.py").write_text(py_src, encoding="utf-8")
    (tmp_path / "cfg.json").write_text('{"k": 1}', encoding="utf-8")
    (tmp_path / "app.ts").write_text("export function boot() {}\n", encoding="utf-8")
    (tmp_path / "README.md").write_text("# Demo\n", encoding="utf-8")
    rep = build_repo_map(tmp_path, token_budget=600)
    assert rep.total_files >= 4 and rep.included_files >= 3
