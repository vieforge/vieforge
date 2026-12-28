"""10 Adversarial / Counter-Proof Tests for VieForge Browser Bridge v2 (100% Python stdlib, MIT clean-room)."""

from __future__ import annotations

import ast
import json
import os
import shutil
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

import core.cdp_bridge as cdp_bridge
import core.extension_bridge as ext_bridge
from core.cdp_bridge import (
    BrowserCandidate,
    cleanup_stale_singleton_lock,
    launch_managed_browser,
    read_devtools_active_port,
    run_tier1_cdp,
)
from core.extension_bridge import (
    ExtensionBridgeClient,
    ExtensionBridgeServer,
    ExtensionBridgeState,
)
from core.license_audit import run_license_audit
from core.step_auditor import run_step_telemetry
from core.ws_local import (
    LocalWebSocketClient,
    LocalWebSocketConnection,
    LocalWebSocketServer,
)
from scripts.mcp_server import tool_ask_web_ai

REPO_ROOT = Path(__file__).resolve().parent.parent
EXT_DIR = REPO_ROOT / "extensions" / "tierforge-bridge"


# ---------------------------------------------------------------------------
# 1. Pure Stdlib RFC 6455 WebSocket Handshake, >8KB Vietnamese UTF-8 & Ping/Pong
# ---------------------------------------------------------------------------
def test_ws_rfc6455_handshake_ping_pong_stdlib() -> None:
    with pytest.raises(ValueError, match="localhost"):
        LocalWebSocketClient.connect("ws://example.com:8080/ws")

    server_seen: dict[str, Any] = {}
    ping_done = threading.Event()
    long_vi = ("Xin chào VieForge — kiểm thử khung WebSocket RFC 6455 thuần Python stdlib! " * 140).strip()
    assert len(long_vi.encode("utf-8")) > 8192

    def _ws_handler(conn: LocalWebSocketConnection, path: str, _headers: dict[str, str]) -> None:
        server_seen["path"] = path
        conn.send_ping(b"hb-check")
        conn.send_text("READY")
        msg = conn.recv_message(timeout=5.0)
        server_seen["received"] = msg
        server_seen["pong_count"] = conn.pong_count
        ping_done.set()
        if msg is not None:
            conn.send_text("ECHO:" + msg)

    srv = LocalWebSocketServer(_ws_handler)
    srv.start_background()
    try:
        with LocalWebSocketClient.connect(f"{srv.ws_url}/ws?token=abc") as client:
            ready = client.recv_message(timeout=5.0)
            assert ready == "READY"
            client.send_text(long_vi)
            reply = client.recv_message(timeout=5.0)
            assert reply == "ECHO:" + long_vi
        assert ping_done.wait(timeout=3.0)
        assert server_seen["path"] == "/ws?token=abc"
        assert server_seen["received"] == long_vi
        assert server_seen["pong_count"] >= 1
    finally:
        srv.stop()


# ---------------------------------------------------------------------------
# 2. Extension Bridge Survives Past 45s Idle (WS Keepalive + 90s HTTP TTL)
# ---------------------------------------------------------------------------
def test_extension_bridge_survives_past_45s_idle(monkeypatch: pytest.MonkeyPatch) -> None:
    # Part A: HTTP fallback TTL >= 90s survives past 45s idle without HTTP 503
    fake_now = [1_700_000_000.0]
    with monkeypatch.context() as mp:
        mp.setattr(ext_bridge.time, "time", lambda: fake_now[0])

        st = ExtensionBridgeState(token="tok_idle", offload_log_path=None)
        assert st.browser_ttl_sec >= 90.0
        st.register_heartbeat("c_http", "chrome", ["https://gemini.google.com/app"])
        fake_now[0] += 50.0  # > 45s old death threshold
        assert len(st.active_browsers()) == 1
        fake_now[0] += 45.0  # total 95s > 90s TTL -> pruned cleanly
        assert len(st.active_browsers()) == 0

    # Part B: Live WebSocket client stays connected past Ping interval & receives dispatched job (no 503)
    token = "tf_ws_idle_tok"
    server = ExtensionBridgeServer(port=0, token=token, ws_ping_interval_sec=0.08)
    server.start_background()
    try:
        with LocalWebSocketClient.connect(f"{server.ws_url}?token={token}") as ws:
            ws.send_json(
                {
                    "type": "hello",
                    "client_id": "ws_chrome_01",
                    "browser": "chrome",
                    "tabs": ["https://gemini.google.com/app"],
                }
            )
            ack = ws.recv_json(timeout=3.0)
            assert ack is not None and ack.get("type") == "ack"

            # Wait past 2 keepalive ping cycles (no time.sleep — uses Event.wait)
            threading.Event().wait(0.22)

            # Even if HTTP timestamp were 120s old, active WS socket keeps browser alive
            with server.state._lock:
                server.state._browsers["ws_chrome_01"].last_seen -= 120.0

            client = ExtensionBridgeClient(base_url=server.base_url, token=token)
            assert client.is_ready() is True

            holder: dict[str, str] = {}

            def _caller() -> None:
                holder["ans"] = client.dispatch_prompt("Hello after 45s idle", service="gemini", timeout_sec=5.0)

            t = threading.Thread(target=_caller, daemon=True)
            t.start()

            job_msg = ws.recv_json(timeout=3.0)
            assert job_msg is not None and job_msg.get("type") == "job"
            jid = job_msg["job"]["job_id"]
            ws.send_json({"type": "result", "job_id": jid, "ok": True, "response_text": "Alive past 45s!"})
            res_ack = ws.recv_json(timeout=3.0)
            assert res_ack is not None and res_ack.get("ok") is True

            t.join(timeout=3.0)
            assert holder.get("ans") == "Alive past 45s!"
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# 3. Persistent Multi-Browser Extension Allowlist (<=4) + Evil Origin Blocked
# ---------------------------------------------------------------------------
def test_multi_browser_pairing_persisted(tmp_path: Path) -> None:
    origins_file = tmp_path / "paired_origins.json"
    token = "tf_multi_pair_tok"
    pair_code = "tf_test_pair_code_v2"

    def _pair(base_url: str, origin: str) -> dict[str, Any]:
        req = urllib.request.Request(
            f"{base_url}/extension/pair",
            data=json.dumps({"browser": "chrome"}).encode("utf-8"),
            headers={
                "Content-Type": "application/json",
                "Origin": origin,
                "X-TierForge-Pair-Code": pair_code,
            },
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    srv1 = ExtensionBridgeServer(port=0, token=token, pair_code=pair_code, paired_origins_path=origins_file)
    srv1.start_background()
    try:
        r1 = _pair(srv1.base_url, "chrome-extension://extalpha111")
        r2 = _pair(srv1.base_url, "moz-extension://extbeta222")
        assert r1["ok"] is True
        assert r2["ok"] is True
        assert set(r2["paired_origins"]) == {
            "chrome-extension://extalpha111",
            "moz-extension://extbeta222",
        }

        # Evil web origin MUST be rejected with HTTP 403
        with pytest.raises(urllib.error.HTTPError) as evil_exc:
            _pair(srv1.base_url, "https://evil.com")
        assert evil_exc.value.code == 403
    finally:
        srv1.stop()

    # Restart server: persisted origins reload from paired_origins.json
    assert origins_file.is_file()
    srv2 = ExtensionBridgeServer(port=0, token=token, pair_code=pair_code, paired_origins_path=origins_file)
    srv2.start_background()
    try:
        assert srv2.state.paired_origins == [
            "chrome-extension://extalpha111",
            "moz-extension://extbeta222",
        ]
        assert _pair(srv2.base_url, "chrome-extension://extgamma333")["ok"] is True
        assert _pair(srv2.base_url, "chrome-extension://extdelta444")["ok"] is True
        # 5th origin beyond cap of 4 MUST fail with HTTP 403
        with pytest.raises(urllib.error.HTTPError) as cap_exc:
            _pair(srv2.base_url, "chrome-extension://extfifth555")
        assert cap_exc.value.code == 403
    finally:
        srv2.stop()


# ---------------------------------------------------------------------------
# 4. Async Job Progress + Result (No 90s Port Timeout on >35s Jobs)
# ---------------------------------------------------------------------------
def test_async_job_progress_and_result_no_port_timeout() -> None:
    token = "tf_progress_tok"
    server = ExtensionBridgeServer(port=0, token=token)
    server.start_background()
    try:
        with LocalWebSocketClient.connect(f"{server.ws_url}?token={token}") as ws:
            ws.send_json(
                {
                    "type": "hello",
                    "client_id": "ws_long_worker",
                    "browser": "edge",
                    "tabs": ["https://chatgpt.com/"],
                }
            )
            assert ws.recv_json(timeout=3.0) is not None

            client = ExtensionBridgeClient(base_url=server.base_url, token=token)
            out: dict[str, str] = {}

            def _dispatch() -> None:
                out["text"] = client.dispatch_prompt("Deep reasoning prompt", service="chatgpt", timeout_sec=10.0)

            t = threading.Thread(target=_dispatch, daemon=True)
            t.start()

            job_msg = ws.recv_json(timeout=3.0)
            assert job_msg is not None and job_msg.get("type") == "job"
            jid = job_msg["job"]["job_id"]

            # Simulate >35s job with 3 progress heartbeats (2 via WS + 1 via HTTP /extension/progress)
            for stage in ("thinking_15s", "thinking_30s"):
                with server.state._lock:
                    server.state._browsers["ws_long_worker"].last_seen -= 20.0
                ws.send_json({"type": "progress", "job_id": jid, "client_id": "ws_long_worker", "stage": stage})
                p_ack = ws.recv_json(timeout=3.0)
                assert p_ack is not None and p_ack.get("type") == "progress_ack" and p_ack.get("ok") is True

            req_p = urllib.request.Request(
                f"{server.base_url}/extension/progress",
                data=json.dumps({"job_id": jid, "client_id": "ws_long_worker", "stage": "streaming_40s"}).encode("utf-8"),
                headers={"Content-Type": "application/json", "X-TierForge-Token": token},
                method="POST",
            )
            with urllib.request.urlopen(req_p, timeout=3.0) as resp_p:
                assert json.loads(resp_p.read().decode("utf-8"))["ok"] is True

            with server.state._lock:
                assert server.state._jobs[jid].progress_count == 3

            ws.send_json({"type": "result", "job_id": jid, "ok": True, "response_text": "Completed after 40s!"})
            r_ack = ws.recv_json(timeout=3.0)
            assert r_ack is not None and r_ack.get("ok") is True

            t.join(timeout=3.0)
            assert out.get("text") == "Completed after 40s!"
    finally:
        server.stop()


# ---------------------------------------------------------------------------
# 5. background.js Catches Login / CAPTCHA Redirect BEFORE executeScript
# ---------------------------------------------------------------------------
def test_background_catches_login_redirect_before_execute_script() -> None:
    bg_path = EXT_DIR / "background.js"
    bg_src = bg_path.read_text(encoding="utf-8")
    assert "isBlockedAuthOrCaptchaUrl" in bg_src
    assert "LOGIN_OR_CAPTCHA_REQUIRED" in bg_src
    assert "active: true" in bg_src
    assert "active: false" not in bg_src

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not installed in PATH")

    runner_js = r"""
const fs = require("fs");
const vm = require("vm");
const bgCode = fs.readFileSync(process.argv[1], "utf8");

async function runCase(tabUrl) {
  const localStore = { enabled: true, port: 19876, token: "t1", clientId: "c1" };
  const sessionStore = {};
  let executeScriptCalls = 0;
  let createTabOpts = null;
  let sentMsg = null;
  let postedBody = null;

  const chrome = {
    storage: {
      local: {
        get: async (keys) => Object.fromEntries(keys.map((k) => [k, localStore[k]])),
        set: async (obj) => Object.assign(localStore, obj),
      },
      session: {
        get: async (keys) => Object.fromEntries(keys.map((k) => [k, sessionStore[k]])),
        set: async (obj) => Object.assign(sessionStore, obj),
      },
    },
    tabs: {
      query: async () => [],
      create: async (opts) => { createTabOpts = opts; return { id: 77, url: tabUrl }; },
      update: async () => ({ id: 77, url: tabUrl }),
      get: async () => ({ id: 77, url: tabUrl }),
      onUpdated: {
        addListener: (fn) => setTimeout(() => fn(77, { status: "complete" }), 5),
        removeListener: () => {},
      },
      sendMessage: async (_id, msg) => { sentMsg = msg; return { accepted: true }; },
    },
    scripting: {
      executeScript: async () => { executeScriptCalls += 1; },
    },
    action: {
      setBadgeText: async () => {},
      setBadgeBackgroundColor: async () => {},
    },
    alarms: {
      create: () => {},
      onAlarm: { addListener: () => {} },
    },
    runtime: {
      onInstalled: { addListener: () => {} },
      onStartup: { addListener: () => {} },
      onMessage: { addListener: () => {} },
    },
  };

  const sandbox = {
    __TIERFORGE_TEST_MODE__: true,
    chrome,
    navigator: { userAgent: "Chrome/158.0" },
    fetch: async (_url, init) => {
      postedBody = JSON.parse(init.body);
      return { ok: true, status: 200, json: async () => ({ ok: true }) };
    },
    setTimeout,
    clearTimeout,
    Date,
    Math,
    JSON,
    Promise,
    Error,
    String,
    Number,
    Boolean,
    Array,
    Object,
  };
  sandbox.globalThis = sandbox;
  vm.runInNewContext(bgCode, sandbox);
  const res = await sandbox.__TIERFORGE_BG_TEST__.executeJob(
    { port: 19876, token: "t1", clientId: "c1", isolatedWindow: false },
    { job_id: "j_auth", service: "gemini", prompt: "Hi" }
  );
  return { res, executeScriptCalls, createTabOpts, sentMsg, postedBody };
}

(async () => {
  const c1 = await runCase("https://accounts.google.com/v3/signin/identifier");
  const c2 = await runCase("https://challenges.cloudflare.com/cdn-cgi/challenge");
  const c3 = await runCase("https://gemini.google.com/app");
  console.log(JSON.stringify({ c1, c2, c3 }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", runner_js, str(bg_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)

    for key in ("c1", "c2"):
        assert out[key]["executeScriptCalls"] == 0
        assert out[key]["postedBody"]["ok"] is False
        assert "LOGIN_OR_CAPTCHA_REQUIRED" in out[key]["postedBody"]["error"]

    assert out["c3"]["createTabOpts"]["active"] is True
    assert out["c3"]["executeScriptCalls"] == 1
    assert out["c3"]["sentMsg"]["type"] == "TIERFORGE_START_JOB"
    assert out["c3"]["res"]["accepted"] is True


# ---------------------------------------------------------------------------
# 6. content_bridge.js Thinking Mode Not Truncated + Modern Paste Input
# ---------------------------------------------------------------------------
def test_content_dom_adapter_thinking_mode_not_truncated() -> None:
    cs_path = EXT_DIR / "content_bridge.js"
    cs_src = cs_path.read_text(encoding="utf-8")
    assert "ClipboardEvent" in cs_src
    assert "DataTransfer" in cs_src
    assert "MutationObserver" in cs_src
    assert "model-thoughts" in cs_src
    assert "execCommand" not in cs_src

    node_bin = shutil.which("node")
    if not node_bin:
        pytest.skip("Node.js not installed in PATH")

    runner_js = r"""
const fs = require("fs");
const vm = require("vm");
const csCode = fs.readFileSync(process.argv[1], "utf8");

// Virtual clock so 4s thinking pause + 1.6s stability runs in < 50ms wall time
let vNow = 10000;
const timers = [];
let nextId = 1;
const vSetTimeout = (fn, ms) => { const id = nextId++; timers.push({ id, at: vNow + ms, fn, interval: 0 }); return id; };
const vSetInterval = (fn, ms) => { const id = nextId++; timers.push({ id, at: vNow + ms, fn, interval: ms }); return id; };
const vClear = (id) => { const i = timers.findIndex((t) => t.id === id); if (i >= 0) timers.splice(i, 1); };
const FakeDate = { now: () => vNow };

let stopVisible = false;
let thinkingBusy = false;
let finalAnswer = "";
let pasteReceived = "";
let observerCbs = [];

class FakeMutationObserver {
  constructor(cb) { this.cb = cb; }
  observe() { observerCbs.push(this.cb); }
  disconnect() { observerCbs = observerCbs.filter((c) => c !== this.cb); }
}
const notifyDom = () => observerCbs.slice().forEach((cb) => cb());

class FakeDataTransfer {
  constructor() { this.map = {}; }
  setData(k, v) { this.map[k] = v; }
  getData(k) { return this.map[k] || ""; }
}
class FakeClipboardEvent {
  constructor(type, init) { this.type = type; this.clipboardData = init.clipboardData; }
}
class FakeInputEvent {
  constructor(type, init) { this.type = type; this.inputType = init && init.inputType; this.data = init && init.data; }
}
class FakeEvent {
  constructor(type) { this.type = type; }
}

const inputEl = {
  tagName: "DIV",
  innerText: "",
  focus: () => {},
  dispatchEvent: (ev) => {
    if (ev.type === "paste" && ev.clipboardData) {
      pasteReceived = ev.clipboardData.getData("text/plain");
      inputEl.innerText = pasteReceived;
    }
  },
};

const sendBtn = {
  disabled: false,
  getAttribute: () => null,
  click: () => {
    // AI starts thinking: Stop button visible + model-thoughts aria-busy="true"
    stopVisible = true;
    thinkingBusy = true;
    notifyDom();
    // Pause 4000ms in Thinking Mode (would have been truncated by old 2.4s heuristic!)
    vSetTimeout(() => {
      thinkingBusy = false;
      finalAnswer = "Câu trả lời cuối cùng hoàn chỉnh 100%.";
      stopVisible = false;
      notifyDom();
    }, 4000);
  },
};

const stopBtnEl = { hidden: false, style: {}, getAttribute: () => "Stop response" };
const thoughtEl = {
  hidden: false,
  style: {},
  className: "thinking-process",
  getAttribute: (k) => (k === "aria-busy" ? (thinkingBusy ? "true" : "false") : ""),
  innerText: "Đang suy nghĩ nội bộ bước 1...",
};
const makeResponseNode = () => ({
  innerText: (thinkingBusy ? "Đang suy nghĩ nội bộ bước 1...\n" : "") + finalAnswer,
  cloneNode: () => {
    let removedThinking = false;
    return {
      querySelectorAll: (sel) => {
        if (sel.includes("thought") || sel.includes("thinking")) {
          return [{ parentNode: { removeChild: () => { removedThinking = true; } } }];
        }
        return [];
      },
      get innerText() {
        return removedThinking ? finalAnswer : ("Đang suy nghĩ nội bộ bước 1...\n" + finalAnswer);
      },
    };
  },
});

const document = {
  title: "Gemini",
  body: { innerText: "Gemini App" },
  querySelector: (sel) => {
    if (sel.includes("ql-editor")) return inputEl;
    if (sel.includes("send-button")) return sendBtn;
    if (sel.includes("Stop") && stopVisible) return stopBtnEl;
    return null;
  },
  querySelectorAll: (sel) => {
    if (sel.includes("thinking-process")) return [thoughtEl];
    if (sel.includes("model-response")) return (thinkingBusy || finalAnswer) ? [makeResponseNode()] : [];
    return [];
  },
};

const sandbox = {
  window: { location: { href: "https://gemini.google.com/app" } },
  document,
  Date: FakeDate,
  setTimeout: vSetTimeout,
  setInterval: vSetInterval,
  clearInterval: vClear,
  clearTimeout: vClear,
  MutationObserver: FakeMutationObserver,
  DataTransfer: FakeDataTransfer,
  ClipboardEvent: FakeClipboardEvent,
  InputEvent: FakeInputEvent,
  Event: FakeEvent,
  KeyboardEvent: FakeEvent,
  Promise,
  String,
  Number,
  Boolean,
  Array,
  Object,
  Math,
  chrome: { runtime: { onMessage: { addListener: () => {} }, sendMessage: () => {} } },
};
sandbox.globalThis = sandbox;
vm.runInNewContext(csCode, sandbox);

(async () => {
  const startAt = vNow;
  let result = null;
  const p = sandbox.window.__TIERFORGE_CONTENT_API__
    .runPromptInDom("gemini", "Giải thích kiến trúc v2", { timeoutMs: 30000, stableMs: 1600, pollMs: 200 })
    .then((r) => { result = r; });

  for (let step = 0; step < 200 && !result; step++) {
    await Promise.resolve();
    await Promise.resolve();
    if (!timers.length) break;
    timers.sort((a, b) => a.at - b.at);
    const next = timers.shift();
    vNow = Math.max(vNow, next.at);
    if (next.interval > 0) {
      timers.push({ id: next.id, at: vNow + next.interval, fn: next.fn, interval: next.interval });
    }
    next.fn();
  }
  await p;
  console.log(JSON.stringify({ result, pasteReceived, elapsedMs: vNow - startAt }));
})();
"""
    proc = subprocess.run(
        [node_bin, "-e", runner_js, str(cs_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
    )
    assert proc.returncode == 0, proc.stderr
    out = json.loads(proc.stdout)
    assert out["pasteReceived"] == "Giải thích kiến trúc v2"
    assert out["result"]["ok"] is True
    assert out["result"]["response_text"] == "Câu trả lời cuối cùng hoàn chỉnh 100%."
    assert "Đang suy nghĩ" not in out["result"]["response_text"]
    assert out["elapsedMs"] >= 5600


# ---------------------------------------------------------------------------
# 7. Direct CDP Execution via Pure Stdlib Mock WebSocket Server
# ---------------------------------------------------------------------------
def test_cdp_bridge_direct_evaluate_mock_ws(tmp_path: Path) -> None:
    # Verify Chrome 144+ DevToolsActivePort reader
    (tmp_path / "DevToolsActivePort").write_text("9245\n/devtools/browser/abc-123\n", encoding="utf-8")
    assert read_devtools_active_port(tmp_path) == (9245, "/devtools/browser/abc-123")

    cdp_seen: list[dict[str, Any]] = []

    def _cdp_ws_handler(conn: LocalWebSocketConnection, _path: str, _headers: dict[str, str]) -> None:
        while True:
            msg = conn.recv_json(timeout=5.0)
            if msg is None:
                break
            cdp_seen.append(msg)
            req_id = msg.get("id")
            method = msg.get("method")
            if method == "Runtime.evaluate":
                # Emit an unrelated CDP event first to ensure _cdp_rpc skips events cleanly
                conn.send_json({"method": "Runtime.consoleAPICalled", "params": {"type": "log"}})
                conn.send_json(
                    {
                        "id": req_id,
                        "result": {
                            "result": {
                                "type": "object",
                                "value": {"ok": True, "response_text": "Direct CDP Stdlib Reply OK"},
                            }
                        },
                    }
                )
            else:
                conn.send_json({"id": req_id, "result": {}})

    ws_srv = LocalWebSocketServer(_cdp_ws_handler)
    ws_srv.start_background()
    tab_url_holder = ["https://gemini.google.com/app"]

    class _MockCDPHttp(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

        def do_GET(self) -> None:  # noqa: N802
            if self.path == "/json/list":
                payload = json.dumps(
                    [
                        {
                            "id": "page-1",
                            "type": "page",
                            "url": tab_url_holder[0],
                            "webSocketDebuggerUrl": f"{ws_srv.ws_url}/devtools/page/page-1",
                        }
                    ]
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
            else:
                self.send_response(404)
                self.end_headers()

    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _MockCDPHttp)
    http_port = int(httpd.server_address[1])
    t_http = threading.Thread(target=httpd.serve_forever, daemon=True)
    t_http.start()
    try:
        answer = run_tier1_cdp(
            "Summarize this clean-room design",
            service="gemini",
            port=http_port,
            timeout_sec=10.0,
        )
        assert answer == "Direct CDP Stdlib Reply OK"
        eval_calls = [m for m in cdp_seen if m.get("method") == "Runtime.evaluate"]
        assert len(eval_calls) == 1
        assert eval_calls[0]["params"]["awaitPromise"] is True
        assert eval_calls[0]["params"]["returnByValue"] is True

        # Auth/CAPTCHA tab URL must fail closed immediately
        tab_url_holder[0] = "https://accounts.google.com/signin"
        with pytest.raises(RuntimeError, match="LOGIN_OR_CAPTCHA_REQUIRED"):
            run_tier1_cdp("Hello", service="gemini", port=http_port, timeout_sec=5.0)
    finally:
        httpd.shutdown()
        httpd.server_close()
        ws_srv.stop()


# ---------------------------------------------------------------------------
# 8. Stale SingletonLock Cleanup (Dead vs Alive PID) + Restricted CORS Origins
# ---------------------------------------------------------------------------
def test_cdp_bridge_stale_singleton_lock_cleanup_and_restricted_origins(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    # A. Alive PID lock MUST NOT be deleted
    alive_dir = tmp_path / "alive_profile"
    alive_dir.mkdir()
    (alive_dir / "SingletonLock").write_text(f"host-{os.getpid()}", encoding="utf-8")
    (alive_dir / ".tierforge_browser.pid").write_text(str(os.getpid()), encoding="utf-8")
    assert cleanup_stale_singleton_lock(alive_dir) == []
    assert (alive_dir / "SingletonLock").exists()

    # B. Dead PID lock MUST be cleaned safely
    dead_dir = tmp_path / "dead_profile"
    dead_dir.mkdir()
    (dead_dir / "SingletonLock").write_text("host-99999999", encoding="utf-8")
    (dead_dir / "SingletonCookie").write_text("stale", encoding="utf-8")
    monkeypatch.setattr(cdp_bridge, "_is_pid_alive", lambda _pid: False)
    monkeypatch.setattr(cdp_bridge, "_is_profile_dir_in_use_by_process", lambda _p: False)
    removed = cleanup_stale_singleton_lock(dead_dir)
    assert "SingletonLock" in removed
    assert "SingletonCookie" in removed
    assert not (dead_dir / "SingletonLock").exists()

    # C. Launch flags: restricted localhost origins, anti-throttling flags, and clean login_mode=True
    cmds: list[list[str]] = []

    class _FakeProc:
        pid = 424242

    def _fake_popen(cmd: list[str], **_kw: Any) -> _FakeProc:
        cmds.append(list(cmd))
        return _FakeProc()

    monkeypatch.setattr(cdp_bridge, "detect_installed_browsers", lambda: [BrowserCandidate("chrome", "/bin/chrome")])
    monkeypatch.setattr(cdp_bridge, "find_free_port", lambda _s=9222, _e=9299: 9255)
    monkeypatch.setattr(cdp_bridge.subprocess, "Popen", _fake_popen)
    monkeypatch.setattr(cdp_bridge, "_probe_cdp_tabs", lambda _p, timeout=1.0: ["https://gemini.google.com/app"])

    ep = launch_managed_browser(service="gemini", profile_dir=dead_dir)
    assert ep.port == 9255
    cdp_cmd = cmds[0]
    assert "--remote-allow-origins=*" not in cdp_cmd
    assert "--remote-allow-origins=http://127.0.0.1:9255,http://localhost:9255" in cdp_cmd
    assert "--disable-renderer-backgrounding" in cdp_cmd
    assert "--disable-backgrounding-occluded-windows" in cdp_cmd
    assert "--disable-hang-monitor" in cdp_cmd

    ep_login = launch_managed_browser(service="gemini", profile_dir=dead_dir, login_mode=True)
    assert ep_login.port == 0
    login_cmd = cmds[1]
    assert not any(a.startswith("--remote-debugging-port") for a in login_cmd)
    assert not any(a.startswith("--remote-allow-origins") for a in login_cmd)


# ---------------------------------------------------------------------------
# 9. MCP Tool `tool_ask_web_ai` Redacts Secrets Before Dispatching
# ---------------------------------------------------------------------------
def test_mcp_tool_ask_web_ai_redacts_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    captured_ext: list[str] = []
    captured_cdp: list[str] = []
    fake_api_key = "sk-proj-" + ("AbCdEf1234567890" * 2)
    fake_gh_tok = "ghp_" + ("9zXyWvUtSrQpOnMlKjIhGfEdCbA1234567890")

    monkeypatch.setattr(ExtensionBridgeClient, "is_ready", lambda self, timeout=1.5: True)

    def _fake_dispatch(
        self: ExtensionBridgeClient,
        prompt: str,
        *,
        service: str = "gemini",
        timeout_sec: float = 120.0,
        redact_secrets: bool = True,
        **_kw: Any,
    ) -> str:
        _ = (service, timeout_sec, redact_secrets)
        captured_ext.append(prompt)
        return "Ext redacted reply"

    monkeypatch.setattr(ExtensionBridgeClient, "dispatch_prompt", _fake_dispatch)

    out_ext = json.loads(
        tool_ask_web_ai(
            f"Check key {fake_api_key} and token {fake_gh_tok}",
            service="gemini",
            mode="auto",
            timeout_sec=30.0,
        )
    )
    assert out_ext["ok"] is True
    assert out_ext["transport"] == "extension_bridge"
    assert out_ext["secrets_redacted"] >= 1
    assert len(captured_ext) == 1
    assert fake_api_key not in captured_ext[0]
    assert fake_gh_tok not in captured_ext[0]
    assert "[REDACTED_" in captured_ext[0]

    # Direct CDP mode also redacts before calling run_tier1_cdp
    def _fake_cdp(prompt: str, *, service: str = "gemini", timeout_sec: float = 120.0, redact_secrets: bool = True, **_kw: Any) -> str:
        _ = (service, timeout_sec, redact_secrets)
        captured_cdp.append(prompt)
        return "CDP redacted reply"

    monkeypatch.setattr("scripts.mcp_server.run_tier1_cdp", _fake_cdp)
    out_cdp = json.loads(tool_ask_web_ai(f"Analyze {fake_api_key}", service="gemini", mode="cdp"))
    assert out_cdp["ok"] is True
    assert out_cdp["transport"] == "direct_cdp"
    assert fake_api_key not in captured_cdp[0]

    # Actionable hint when neither extension nor CDP is running
    monkeypatch.setattr(ExtensionBridgeClient, "is_ready", lambda self, timeout=1.5: False)
    monkeypatch.setattr("scripts.mcp_server.discover_cdp_endpoints", lambda timeout=0.8: [])
    out_none = json.loads(tool_ask_web_ai("Hello", service="gemini", mode="auto"))
    assert out_none["ok"] is False
    assert out_none["error"] == "no_browser_bridge_connected"
    assert "vieforge bridge serve" in out_none["hint"]


# ---------------------------------------------------------------------------
# 10. Full Repo Stdlib Purity, MIT Clean-Room & Zero Internal Leakage
# ---------------------------------------------------------------------------
def test_full_repo_stdlib_pure_and_mit_clean() -> None:
    stdlib_names = set(sys.stdlib_module_names) | {"core", "__future__"}
    for mod_file in (
        REPO_ROOT / "core" / "ws_local.py",
        REPO_ROOT / "core" / "extension_bridge.py",
        REPO_ROOT / "core" / "cdp_bridge.py",
    ):
        tree = ast.parse(mod_file.read_text(encoding="utf-8"), filename=mod_file.name)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root_pkg = alias.name.split(".")[0]
                    assert root_pkg in stdlib_names, f"Non-stdlib import {root_pkg!r} in {mod_file.name}"
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                root_pkg = node.module.split(".")[0]
                assert root_pkg in stdlib_names, f"Non-stdlib import {root_pkg!r} in {mod_file.name}"

    lic = run_license_audit(REPO_ROOT, check_installed_pkgs=False)
    assert lic.passed is True
    assert lic.findings == []

    tel = run_step_telemetry(REPO_ROOT, "browser_bridge_v2_clean_check", run_tests=False)
    assert tel.stdlib_pure is True
    assert tel.license_passed is True
    assert tel.core_gate_passed is True

    forbidden_internal_markers = (
        "internal_agent_inbox",
        "private_ops",
        "c:\\users\\",
        "d:\\",
        "sk-live-",
    )
    public_files = [
        REPO_ROOT / "core" / "ws_local.py",
        REPO_ROOT / "core" / "extension_bridge.py",
        REPO_ROOT / "core" / "cdp_bridge.py",
        REPO_ROOT / "scripts" / "mcp_server.py",
        REPO_ROOT / "scripts" / "browser_bridge.py",
        REPO_ROOT / "README.md",
        EXT_DIR / "manifest.json",
        EXT_DIR / "background.js",
        EXT_DIR / "content_bridge.js",
        EXT_DIR / "SECURITY.md",
    ]
    for pf in public_files:
        txt = pf.read_text(encoding="utf-8").lower()
        for marker in forbidden_internal_markers:
            assert marker not in txt, f"Internal marker {marker!r} leaked into public file {pf.name}"
