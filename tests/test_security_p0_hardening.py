"""Counter-proof tests for P0 security & UX hardening:
  1. DNS Rebinding HTTP `Host` header guard in `LocalWebSocketServer` & `ExtensionBridgeServer`.
  2. `PolicyGuard` role alignment for `open_vieforge_panel` & `ask_web_ai`.
  3. OpenTelemetry GenAI `execute_tool` MCP span emission with opt-in zero payloads.
  4. 3-tier grouped `vieforge --help` covering 100% of registered subcommands.
"""

from __future__ import annotations

import base64
import json
import secrets
import socket
from pathlib import Path
from typing import Any

from core.extension_bridge import ExtensionBridgeServer, _is_allowed_localhost_http_origin
from core.policy_guard import PolicyGuard
from core.qa_logger import emit_mcp_tool_span
from core.ws_local import LocalWebSocketServer, is_allowed_localhost_host_header
from scripts import cli
from scripts.mcp_server import (
    _resolve_effective_mcp_role,
    tool_ask_web_ai,
    tool_open_vieforge_panel,
    tool_run_trimmed_command,
)


def _raw_http_exchange(port: int, request_text: str) -> str:
    with socket.create_connection(("127.0.0.1", port), timeout=5.0) as sock:
        sock.settimeout(2.0)
        sock.sendall(request_text.encode("ascii"))
        chunks: list[bytes] = []
        while True:
            try:
                data = sock.recv(4096)
            except TimeoutError:
                break
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks).decode("utf-8", errors="replace")


def test_localhost_host_header_validator_blocks_dns_rebinding() -> None:
    for valid in (
        "127.0.0.1",
        "127.0.0.1:19876",
        "localhost",
        "localhost:8080",
        "LOCALHOST:19876",
        "[::1]",
        "[::1]:19876",
        "::1",
    ):
        assert is_allowed_localhost_host_header(valid) is True, f"Expected valid loopback Host: {valid!r}"

    for malicious in (
        "",
        "   ",
        "evil.com",
        "evil.com:19876",
        "127.0.0.1.evil.com:19876",
        "localhost.attacker.io",
        "127.0.0.1@evil.com:19876",
        "127.0.0.1:99999",
        "127.0.0.1:0",
        "127.0.0.1:abc",
        "127.0.0.1:",
        "[::1]:",
        "[::1]extra",
        "127.0.0.1, evil.com",
    ):
        assert is_allowed_localhost_host_header(malicious) is False, f"Expected blocked Host: {malicious!r}"


def test_local_ws_server_rejects_dns_rebinding_host_header() -> None:
    def _noop(_conn: Any, _path: str, _headers: dict[str, str]) -> None:
        return

    server = LocalWebSocketServer(_noop, host="127.0.0.1", port=0)
    server.start_background()
    try:
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        bad_req = (
            "GET /ws HTTP/1.1\r\n"
            f"Host: attacker.example:{server.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        resp = _raw_http_exchange(server.port, bad_req)
        assert "403 Forbidden" in resp
    finally:
        server.stop()


def test_extension_bridge_blocks_dns_rebinding_across_http_and_ws(tmp_path: Path) -> None:
    srv = ExtensionBridgeServer(
        host="127.0.0.1",
        port=0,
        token="bridge-secret",
        paired_origins_path=tmp_path / "paired_origins.json",
    )
    srv.start_background()
    try:
        # 1. Malicious Host on GET /health -> 403 forbidden_host_header
        bad_get = f"GET /health HTTP/1.1\r\nHost: rebind.evil.test:{srv.port}\r\nConnection: close\r\n\r\n"
        resp_get = _raw_http_exchange(srv.port, bad_get)
        assert "403" in resp_get and "forbidden_host_header" in resp_get

        # 2. Malicious Host on POST /setup/launch-browser -> 403 forbidden_host_header
        body = "{}"
        bad_post = (
            "POST /setup/launch-browser HTTP/1.1\r\n"
            f"Host: rebind.evil.test:{srv.port}\r\n"
            "Content-Type: application/json\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
            f"{body}"
        )
        resp_post = _raw_http_exchange(srv.port, bad_post)
        assert "403" in resp_post and "forbidden_host_header" in resp_post

        # 3. Malicious Host on OPTIONS /health -> 403 forbidden_host_header
        bad_opt = f"OPTIONS /health HTTP/1.1\r\nHost: rebind.evil.test:{srv.port}\r\nConnection: close\r\n\r\n"
        resp_opt = _raw_http_exchange(srv.port, bad_opt)
        assert "403" in resp_opt and "forbidden_host_header" in resp_opt

        # 4. Malicious Host on GET /ws upgrade -> 403 forbidden_host_header
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        bad_ws = (
            "GET /ws HTTP/1.1\r\n"
            f"Host: rebind.evil.test:{srv.port}\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        resp_ws = _raw_http_exchange(srv.port, bad_ws)
        assert "403" in resp_ws and "forbidden_host_header" in resp_ws

        # 5. Legitimate loopback Host on GET /health -> 200 OK
        good_get = f"GET /health HTTP/1.1\r\nHost: 127.0.0.1:{srv.port}\r\nConnection: close\r\n\r\n"
        resp_ok = _raw_http_exchange(srv.port, good_get)
        assert "200" in resp_ok and "tierforge-extension-bridge" in resp_ok
    finally:
        srv.stop()


def test_policy_guard_roles_include_lens_and_web_ai_boundaries(tmp_path: Path) -> None:
    guard = PolicyGuard(audit_log_path=tmp_path / "policy_audit.jsonl")

    # Viewer can inspect the read-only Lens panel, but cannot trigger web AI dispatch
    assert guard.authorize(role="viewer", action="open_vieforge_panel").allowed is True
    assert guard.authorize(role="viewer", action="ask_web_ai").allowed is False

    # Developer & operator can use both tools
    for role in ("developer", "operator"):
        assert guard.authorize(role=role, action="open_vieforge_panel").allowed is True
        assert guard.authorize(role=role, action="ask_web_ai").allowed is True


def test_emit_mcp_tool_span_follows_otel_genai_opt_in_contract(tmp_path: Path) -> None:
    trace_file = tmp_path / "genai_traces.jsonl"
    span = emit_mcp_tool_span(
        tool_name="run_trimmed_command",
        tool_call_id="call_abc123",
        mcp_protocol_version="2025-11-25",
        status="ok",
        duration_ms=14.25,
        trace_path=trace_file,
    )
    assert span["gen_ai.operation.name"] == "execute_tool"
    assert span["gen_ai.tool.name"] == "run_trimmed_command"
    assert span["gen_ai.tool.call.id"] == "call_abc123"
    assert span["mcp.protocol.version"] == "2025-11-25"
    assert "prompt" not in span and "source_code" not in span

    lines = trace_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    persisted = json.loads(lines[0])
    assert persisted["gen_ai.operation.name"] == "execute_tool"
    assert persisted["vieforge.duration_ms"] == 14.25


def test_cli_help_is_grouped_into_three_tiers_and_covers_all_subcommands(capsys: Any) -> None:
    rc = cli.main(["--help"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "Core Daily (Start Here):" in out
    assert "Security & Compliance:" in out
    assert "Advanced & Orchestration:" in out
    assert "uvx vieforge bench" in out
    for cmd_name in cli.SUBCOMMANDS:
        assert f"  {cmd_name}" in out, f"Subcommand {cmd_name!r} missing from grouped CLI help"


def test_mcp_tool_ask_web_ai_enforces_policy_guard_and_emits_span(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("TIERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", raising=False)
    monkeypatch.setenv("TIERFORGE_MCP_ROLE", "viewer")

    secret_marker = "TOP_SECRET_PROMPT_NEVER_LOG_98765"
    denied_raw = tool_ask_web_ai(f"Analyze {secret_marker}", service="gemini", mode="auto")
    denied = json.loads(denied_raw)
    assert denied["ok"] is False
    assert denied["error"] == "policy_denied"
    assert denied["role"] == "viewer"
    assert denied["returncode"] == 126

    # Developer path (isolated mocked bridge so tests never touch live browsers) emits span without prompt content
    class _FakeBridge:
        def is_ready(self, timeout: float = 0.8) -> bool:
            del timeout
            return True

        def dispatch_prompt(
            self,
            prompt: str,
            service: str = "gemini",
            timeout_sec: float = 120.0,
            redact_secrets: bool = False,
        ) -> str:
            del prompt, service, timeout_sec, redact_secrets
            return "mocked_bridge_reply"

    monkeypatch.setattr("scripts.mcp_server.ExtensionBridgeClient", _FakeBridge)
    monkeypatch.setattr("scripts.mcp_server.discover_cdp_endpoints", lambda timeout=0.8: [])
    monkeypatch.setenv("TIERFORGE_MCP_ROLE", "developer")
    dev_raw = tool_ask_web_ai(f"Summarize {secret_marker}", service="gemini", mode="auto", timeout_sec=5.0)
    dev_out = json.loads(dev_raw)
    assert dev_out["ok"] is True
    assert dev_out["transport"] == "extension_bridge"
    assert dev_out["response_text"] == "mocked_bridge_reply"

    trace_file = tmp_path / "genai_traces.jsonl"
    assert trace_file.is_file(), "MCP tool execution must emit genai_traces.jsonl span"
    raw_trace = trace_file.read_text(encoding="utf-8")
    assert secret_marker not in raw_trace, "Prompt text must never be written into MCP telemetry spans"
    spans = [json.loads(line) for line in raw_trace.splitlines() if line.strip()]
    ask_spans = [s for s in spans if s.get("gen_ai.tool.name") == "ask_web_ai"]
    assert len(ask_spans) >= 2
    assert ask_spans[0]["gen_ai.operation.name"] == "execute_tool"
    assert ask_spans[0]["vieforge.tool_status"] == "policy_denied"
    assert ask_spans[1]["gen_ai.operation.name"] == "execute_tool"
    assert ask_spans[1]["vieforge.tool_status"] == "ok"

    audit_file = tmp_path / "policy_audit.jsonl"
    assert audit_file.is_file()
    audit_raw = audit_file.read_text(encoding="utf-8")
    assert secret_marker not in audit_raw


def test_mcp_tool_open_vieforge_panel_enforces_policy_guard_and_emits_span(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("TIERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", raising=False)

    # Unknown/untrusted role is blocked by PolicyGuard
    denied = tool_open_vieforge_panel(project_dir=str(tmp_path), role="guest")
    assert denied.get("ok") is False
    assert denied.get("error") == "policy_denied"
    assert denied.get("returncode") == 126

    # Viewer role is permitted on read-only Lens panel
    allowed = tool_open_vieforge_panel(project_dir=str(tmp_path), role="viewer")
    assert allowed.get("panel") == "vieforge-lens"

    trace_file = tmp_path / "genai_traces.jsonl"
    assert trace_file.is_file()
    spans = [json.loads(line) for line in trace_file.read_text(encoding="utf-8").splitlines() if line.strip()]
    panel_spans = [s for s in spans if s.get("gen_ai.tool.name") == "open_vieforge_panel"]
    assert len(panel_spans) >= 2
    assert panel_spans[0]["vieforge.tool_status"] == "policy_denied"
    assert panel_spans[1]["vieforge.tool_status"] == "ok"


def test_local_ws_server_rejects_duplicate_host_headers() -> None:
    def _noop(_conn: Any, _path: str, _headers: dict[str, str]) -> None:
        return

    server = LocalWebSocketServer(_noop, host="127.0.0.1", port=0)
    server.start_background()
    try:
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        for host_lines in (
            f"Host: evil.example:{server.port}\r\nHost: 127.0.0.1:{server.port}\r\n",
            f"Host: 127.0.0.1:{server.port}\r\nHost: evil.example:{server.port}\r\n",
            f"Host: 127.0.0.1:{server.port}\r\nHost: 127.0.0.1:{server.port}\r\n",
        ):
            req = (
                "GET /ws HTTP/1.1\r\n"
                f"{host_lines}"
                "Upgrade: websocket\r\n"
                "Connection: Upgrade\r\n"
                f"Sec-WebSocket-Key: {key}\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n"
            )
            resp = _raw_http_exchange(server.port, req)
            assert "101 Switching Protocols" not in resp, f"Duplicate Host bypassed WS upgrade: {resp!r}"
            assert ("400 Bad Request" in resp) or ("403 Forbidden" in resp)
    finally:
        server.stop()


def test_extension_bridge_blocks_origin_prefix_bypass_and_duplicate_host(tmp_path: Path) -> None:
    for valid in ("http://127.0.0.1", "http://127.0.0.1:19876", "http://localhost:8080", "http://[::1]:19876"):
        assert _is_allowed_localhost_http_origin(valid) is True, f"Expected valid origin: {valid!r}"
    for spoofed in (
        "http://127.0.0.1:80@evil.example",
        "http://localhost:80@evil.example",
        "http://127.0.0.1.evil.example:19876",
        "http://localhost.evil.example",
        "https://127.0.0.1:19876",
        "http://user:pass@127.0.0.1:19876",
        "http://127.0.0.1:99999",
        "http://127.0.0.1:19876/evil",
    ):
        assert _is_allowed_localhost_http_origin(spoofed) is False, f"Expected blocked origin: {spoofed!r}"

    srv = ExtensionBridgeServer(
        host="127.0.0.1",
        port=0,
        token="bridge-secret",
        paired_origins_path=tmp_path / "paired_origins.json",
    )
    srv.start_background()
    try:
        # 1. Spoofed Origin prefix bypass on POST /setup/launch-browser MUST return 403 (not 401!)
        body = "{}"
        for origin in ("http://127.0.0.1:80@evil.example", "http://localhost.attacker.test:19876"):
            spoof_post = (
                "POST /setup/launch-browser HTTP/1.1\r\n"
                f"Host: 127.0.0.1:{srv.port}\r\n"
                f"Origin: {origin}\r\n"
                "Content-Type: application/json\r\n"
                f"Content-Length: {len(body)}\r\n"
                "Connection: close\r\n\r\n"
                f"{body}"
            )
            resp = _raw_http_exchange(srv.port, spoof_post)
            assert "403" in resp and "localhost_origin_required" in resp, f"Expected 403 for {origin!r}, got: {resp!r}"

        # 2. Spoofed Origin on GET /ws MUST return 403 forbidden_ws_origin
        key = base64.b64encode(secrets.token_bytes(16)).decode("ascii")
        spoof_ws = (
            "GET /ws HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{srv.port}\r\n"
            "Origin: http://127.0.0.1:80@evil.example\r\n"
            "Upgrade: websocket\r\n"
            "Connection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\n"
            "Sec-WebSocket-Version: 13\r\n\r\n"
        )
        resp_ws = _raw_http_exchange(srv.port, spoof_ws)
        assert "403" in resp_ws and "forbidden_ws_origin" in resp_ws

        # 3. Duplicate Host headers on GET /health MUST be rejected (400 or 403)
        dup_get = (
            "GET /health HTTP/1.1\r\n"
            f"Host: evil.example:{srv.port}\r\n"
            f"Host: 127.0.0.1:{srv.port}\r\n"
            "Connection: close\r\n\r\n"
        )
        resp_dup = _raw_http_exchange(srv.port, dup_get)
        assert "200 OK" not in resp_dup
        assert ("400" in resp_dup) or ("403" in resp_dup)
    finally:
        srv.stop()


def test_subprocess_run_calls_have_explicit_timeout() -> None:
    import ast

    repo_root = Path(__file__).resolve().parent.parent
    for rel in ("scripts/pre_push_check.py", "scripts/wrap_cmd.py"):
        src = (repo_root / rel).read_text(encoding="utf-8")
        tree = ast.parse(src, filename=rel)
        found = 0
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Attribute)
                and isinstance(node.func.value, ast.Name)
                and node.func.value.id == "subprocess"
                and node.func.attr == "run"
            ):
                found += 1
                kw_names = {kw.arg for kw in node.keywords if kw.arg}
                assert "timeout" in kw_names, f"{rel}:{node.lineno} subprocess.run() missing explicit timeout="
        assert found >= 1


def test_mcp_caller_cannot_escalate_role_above_env(
    tmp_path: Path,
    monkeypatch: Any,
) -> None:
    monkeypatch.setenv("TIERFORGE_DATA_DIR", str(tmp_path))
    monkeypatch.delenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", raising=False)
    monkeypatch.setenv("TIERFORGE_MCP_ROLE", "viewer")

    # Helper invariants: block escalation, allow strict downgrade, fail-closed on unknown roles
    assert _resolve_effective_mcp_role("admin", "developer") == "viewer"
    assert _resolve_effective_mcp_role("developer", "developer") == "viewer"
    assert _resolve_effective_mcp_role("operator", "developer") == "viewer"
    assert _resolve_effective_mcp_role("guest", "viewer") == "guest"

    # ask_web_ai with empty prompt must return policy_denied (NOT empty_prompt) when caller spoofs role="admin"
    for spoofed in ("admin", "developer", "operator"):
        ask_out = json.loads(tool_ask_web_ai("", service="gemini", mode="auto", role=spoofed))
        assert ask_out["ok"] is False
        assert ask_out["error"] == "policy_denied"
        assert ask_out["role"] == "viewer"
        assert ask_out["returncode"] == 126

        cmd_out = json.loads(
            tool_run_trimmed_command("python -c \"print(1)\"", cwd=str(tmp_path), role=spoofed)
        )
        assert cmd_out["error"] == "policy_denied"
        assert cmd_out["role"] == "viewer"
        assert cmd_out["returncode"] == 126

    # open_vieforge_panel stays capped at viewer role in audit log (never recorded as admin)
    panel_out = tool_open_vieforge_panel(project_dir=str(tmp_path), role="admin")
    assert panel_out.get("panel") == "vieforge-lens"
    audit_lines = (tmp_path / "policy_audit.jsonl").read_text(encoding="utf-8").splitlines()
    panel_entries = [json.loads(line) for line in audit_lines if '"open_vieforge_panel"' in line]
    assert panel_entries and panel_entries[-1]["role"] == "viewer"

    # Strict downgrade remains permitted when env has a broader role
    monkeypatch.setenv("TIERFORGE_MCP_ROLE", "developer")
    assert _resolve_effective_mcp_role("viewer", "developer") == "viewer"
    assert _resolve_effective_mcp_role("admin", "developer") == "developer"
    downgraded = json.loads(tool_ask_web_ai("hi", service="gemini", mode="auto", role="viewer"))
    assert downgraded["error"] == "policy_denied"
    assert downgraded["role"] == "viewer"

    # Unknown env role fails closed even if caller passes a known role
    monkeypatch.setenv("TIERFORGE_MCP_ROLE", "locked_unknown")
    assert _resolve_effective_mcp_role("admin", "viewer") == "locked_unknown"
    assert _resolve_effective_mcp_role("viewer", "viewer") == "locked_unknown"

