"""Layer-3 Browser Extension Local Bridge Server & Client (100% Python stdlib).

Allows TierForge Harness to talk directly to the user's browser
(Chrome, Coc Coc, Edge, Brave, Opera, Firefox) via the lightweight TierForge MV3 Extension:
  - Zero `--remote-debugging-port` flags required (immune to Chrome 136-158+ CDP restrictions).
  - Persistent RFC 6455 WebSocket channel (`ws://127.0.0.1:19876/ws`) with 20s Ping keepalive
    so MV3 Service Workers stay alive past 45s idle (plus 90s HTTP fallback TTL).
  - Instant ACK + async job progress heartbeats (no 90s `sendMessage` port drops).
  - Persistent multi-browser extension allowlist (`~/.tierforge/paired_origins.json`, up to 4 origins).
  - Binds strictly to `127.0.0.1` with shared token (`X-TierForge-Token`).
"""

from __future__ import annotations

import contextlib
import html
import json
import math
import os
import re
import secrets
import threading
import time
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Optional
from urllib.parse import parse_qs, urlparse

from core.concurrency import atomic_write_json
from core.paths import urlopen_loopback_safe
from core.ws_local import (
    LocalWebSocketConnection,
    build_server_upgrade_response,
    is_allowed_localhost_host_header,
)

DEFAULT_BRIDGE_HOST = "127.0.0.1"
DEFAULT_BRIDGE_PORT = 19876
DEFAULT_BROWSER_TTL_SEC = 90.0
DEFAULT_WS_PING_INTERVAL_SEC = 20.0
DEFAULT_WS_AUTH_TIMEOUT_SEC = 5.0
DEFAULT_BODY_READ_DEADLINE_SEC = 5.0
DEFAULT_OVERSIZED_DRAIN_DEADLINE_SEC = 0.5
DEFAULT_MAX_PAIRED_ORIGINS = 4
MAX_BODY_BYTES = 1_048_576
DEFAULT_MAX_JOBS = 500
VALID_EXTENSION_SCHEMES = frozenset({"chrome-extension", "moz-extension", "extension"})
VALID_EXTENSION_PREFIXES = ("chrome-extension://", "moz-extension://", "extension://")
_EXTENSION_ID_RE = re.compile(r"^[A-Za-z0-9-]+$")
LOCALHOST_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})

SETUP_WIZARD_HTML = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1" />
  <title>TierForge — 30-Second Quick Setup</title>
  <style>
    body { margin: 0; font-family: system-ui, -apple-system, sans-serif; background: #0b1120; color: #e2e8f0; }
    .wrap { max-width: 720px; margin: 32px auto; padding: 0 20px 48px; }
    .top { display: flex; justify-content: space-between; align-items: center; gap: 12px; }
    .lang-btn { background: #1e293b; color: #cbd5e1; border: 1px solid #334155; border-radius: 8px; padding: 6px 12px; cursor: pointer; font-size: 12px; font-weight: 600; }
    .card { background: #111827; border: 1px solid #1f2937; border-radius: 14px; padding: 20px 22px; margin-top: 16px; }
    h1 { font-size: 22px; margin: 0 0 6px; }
    h2 { font-size: 16px; margin: 0 0 10px; color: #f8fafc; }
    p, li { font-size: 14px; line-height: 1.55; color: #cbd5e1; }
    .status-bar { display: flex; align-items: center; gap: 10px; padding: 12px 16px; border-radius: 10px; background: #1e293b; margin-top: 14px; font-weight: 600; font-size: 14px; }
    .dot { width: 12px; height: 12px; border-radius: 50%; background: #ef4444; flex-shrink: 0; }
    .dot.ok { background: #22c55e; box-shadow: 0 0 10px #22c55e88; }
    .btn { display: inline-block; padding: 10px 16px; border-radius: 8px; border: 0; cursor: pointer; font-weight: 600; font-size: 14px; background: #2563eb; color: #fff; margin-top: 8px; }
    .btn.green { background: #16a34a; }
    .btn:disabled { opacity: 0.6; cursor: wait; }
    .tag { display: inline-block; font-size: 11px; padding: 2px 8px; border-radius: 999px; background: #1e3a8a; color: #93c5fd; margin-left: 6px; vertical-align: middle; }
    code { background: #0f172a; padding: 2px 6px; border-radius: 5px; color: #93c5fd; font-size: 12px; }
    .legal { font-size: 12px; color: #94a3b8; border-left: 3px solid #334155; padding-left: 12px; margin-top: 16px; }
  </style>
</head>
<body>
  <div class="wrap">
    <div class="top">
      <h1 id="tTitle">TierForge AI Bridge — 30-Second Setup</h1>
      <button id="langToggle" class="lang-btn">EN / VI</button>
    </div>
    <p id="tSub">Choose either option below to connect TierForge with your browser. No command-line flags, no password sharing.</p>

    <div class="status-bar">
      <span id="dot" class="dot"></span>
      <span id="statusMsg">Checking local browser connection...</span>
    </div>

    <div class="card">
      <h2 id="tOpt1">Option 1: Open an Isolated AI Window <span class="tag">Zero-Install • Private</span></h2>
      <p id="tOpt1Desc">Launches an isolated Chrome / Edge / Coc Coc window completely separate from your personal browser (never touches personal email or banking tabs). Sign in once with a dedicated working account.</p>
      <button id="launchBtn" class="btn green">Open AI Window (1-Click)</button>
      <div id="launchMsg" style="font-size:13px;color:#86efac;margin-top:8px;"></div>
    </div>

    <div class="card">
      <h2 id="tOpt2">Option 2: Use Your Current Browser <span class="tag">Chrome / Edge / Brave / Firefox</span></h2>
      <ol id="tOpt2List">
        <li>Load the <b>TierForge AI Bridge</b> extension from <code>extensions/tierforge-bridge</code>.</li>
        <li>Paste the one-time Pairing Code below into the extension popup (<i>Advanced Settings → Pairing Code</i>) and click <b>Reconnect</b>.</li>
      </ol>
      <div style="display:flex;align-items:center;gap:8px;margin-top:10px;background:#0f172a;padding:10px 12px;border-radius:8px;border:1px solid #334155;">
        <span id="tPairLabel" style="font-size:12px;color:#94a3b8;">Pairing Code:</span>
        <code id="pairCodeBox" style="font-size:14px;color:#86efac;user-select:all;">__TIERFORGE_PAIR_CODE__</code>
        <button id="copyPairBtn" class="lang-btn" type="button" style="margin-left:auto;">Copy</button>
      </div>
    </div>

    <div id="tLegal" class="legal">
      <b>Transparency &amp; Security (BYOA — 100% Localhost):</b> TierForge runs strictly on <code>127.0.0.1</code>, collects zero telemetry, and recommends an isolated browser profile with a dedicated working account (avoid primary personal SSO/banking accounts).
    </div>
  </div>
  <script>
    const I18N = {
      en: {
        title: 'TierForge AI Bridge — 30-Second Setup',
        sub: 'Choose either option below to connect TierForge with your browser. No command-line flags, no password sharing.',
        opt1: 'Option 1: Open an Isolated AI Window <span class="tag">Zero-Install • Private</span>',
        opt1Desc: 'Launches an isolated Chrome / Edge / Coc Coc window completely separate from your personal browser. Sign in once with a dedicated working account.',
        launchBtn: 'Open AI Window (1-Click)',
        opt2: 'Option 2: Use Your Current Browser <span class="tag">Chrome / Edge / Brave / Firefox</span>',
        opt2List: '<li>Load the <b>TierForge AI Bridge</b> extension from <code>extensions/tierforge-bridge</code>.</li><li>Paste the one-time Pairing Code below into the extension popup (<i>Advanced Settings → Pairing Code</i>) and click <b>Reconnect</b>.</li>',
        pairLabel: 'Pairing Code:',
        legal: '<b>Transparency &amp; Security (BYOA — 100% Localhost):</b> TierForge runs strictly on <code>127.0.0.1</code>, collects zero telemetry, and recommends an isolated browser profile with a dedicated working account.',
        connected: 'CONNECTED via Extension: ',
        ready: 'Local Bridge is ready — pick Option 1 or Option 2 below.'
      },
      vi: {
        title: 'TierForge AI Bridge — Thiết lập 30 giây',
        sub: 'Chọn 1 trong 2 cách bên dưới để nối TierForge với trình duyệt của bạn. Không cần dòng lệnh, không cần chia sẻ mật khẩu.',
        opt1: 'Cách 1: Mở cửa sổ AI riêng biệt <span class="tag">0 cài đặt • Riêng tư</span>',
        opt1Desc: 'Tự mở cửa sổ Chrome / Cốc Cốc / Edge tách biệt hoàn toàn khỏi trình duyệt cá nhân (không đụng Gmail hay ngân hàng). Đăng nhập 1 lần bằng tài khoản làm việc tách biệt.',
        launchBtn: 'Mở cửa sổ AI ngay (1-Click)',
        opt2: 'Cách 2: Dùng trực tiếp trình duyệt hiện tại <span class="tag">Chrome / Cốc Cốc / Edge / Firefox</span>',
        opt2List: '<li>Tải tiện ích <b>TierForge AI Bridge</b> từ thư mục <code>extensions/tierforge-bridge</code>.</li><li>Dán Mã ghép nối bên dưới vào popup tiện ích (<i>Advanced Settings → Pairing Code</i>) rồi bấm <b>Reconnect</b>.</li>',
        pairLabel: 'Mã ghép nối:',
        legal: '<b>Cam kết Minh bạch &amp; Bảo mật (BYOA — 100% Localhost):</b> Chạy hoàn toàn trên <code>127.0.0.1</code>, không thu thập dữ liệu, khuyên dùng hồ sơ cô lập với tài khoản làm việc riêng.',
        connected: 'ĐÃ KẾT NỐI qua Extension: ',
        ready: 'Local Bridge sẵn sàng — hãy chọn Cách 1 hoặc Cách 2 bên dưới.'
      }
    };
    let lang = (navigator.language || '').toLowerCase().startsWith('vi') ? 'vi' : 'en';
    function applyLang() {
      const t = I18N[lang];
      document.documentElement.lang = lang;
      document.getElementById('tTitle').textContent = t.title;
      document.getElementById('tSub').textContent = t.sub;
      document.getElementById('tOpt1').innerHTML = t.opt1;
      document.getElementById('tOpt1Desc').textContent = t.opt1Desc;
      document.getElementById('launchBtn').textContent = t.launchBtn;
      document.getElementById('tOpt2').innerHTML = t.opt2;
      document.getElementById('tOpt2List').innerHTML = t.opt2List;
      document.getElementById('tPairLabel').textContent = t.pairLabel;
      document.getElementById('tLegal').innerHTML = t.legal;
    }
    document.getElementById('langToggle').addEventListener('click', () => { lang = lang === 'en' ? 'vi' : 'en'; applyLang(); pollHealth(); });
    async function pollHealth() {
      try {
        const r = await fetch('/health');
        const d = await r.json();
        const dot = document.getElementById('dot');
        const msg = document.getElementById('statusMsg');
        if (d.connected_count > 0) {
          dot.className = 'dot ok';
          msg.textContent = I18N[lang].connected + (d.browsers || []).map(b => b.browser).join(', ');
        } else {
          dot.className = 'dot';
          msg.textContent = I18N[lang].ready;
        }
      } catch (e) {
        document.getElementById('statusMsg').textContent = 'Cannot reach Local Bridge.';
      }
    }
    document.getElementById('launchBtn').addEventListener('click', async () => {
      const btn = document.getElementById('launchBtn');
      const out = document.getElementById('launchMsg');
      btn.disabled = true;
      try {
        const r = await fetch('/setup/launch-browser', {
          method: 'POST',
          headers: {'Content-Type': 'application/json', 'X-TierForge-Setup-Nonce': '__TIERFORGE_SETUP_NONCE__'},
          body: JSON.stringify({service: 'gemini'})
        });
        const d = await r.json();
        out.textContent = d.ok ? ('Opened ' + d.browser + ' at ' + d.cdp_url) : ('Error: ' + (d.error || 'unknown'));
      } catch (e) { out.textContent = 'Error: ' + e; } finally { btn.disabled = false; }
    });
    document.getElementById('copyPairBtn').addEventListener('click', async () => {
      const code = document.getElementById('pairCodeBox').textContent || '';
      try { await navigator.clipboard.writeText(code); document.getElementById('copyPairBtn').textContent = 'Copied!'; } catch (_e) {}
    });
    applyLang();
    pollHealth();
    setInterval(pollHealth, 2000);
  </script>
</body>
</html>
"""


@dataclass
class ConnectedBrowser:
    client_id: str
    browser: str
    tabs: list[str] = field(default_factory=list)
    last_seen: float = field(default_factory=time.time)
    transport: str = "http"

    def has_service(self, service: str) -> bool:
        s = service.lower().strip()
        if s == "gemini":
            return any("gemini.google.com" in t.lower() for t in self.tabs)
        if s == "flow":
            return any("flow.google.com" in t.lower() or "labs.google" in t.lower() for t in self.tabs)
        if s == "chatgpt":
            return any("chatgpt.com" in t.lower() or "chat.openai.com" in t.lower() for t in self.tabs)
        if s == "claude":
            return any("claude.ai" in t.lower() for t in self.tabs)
        return True


@dataclass
class BridgeJob:
    job_id: str
    service: str
    prompt: str
    created_at: float = field(default_factory=time.time)
    last_progress_at: float = field(default_factory=time.time)
    progress_count: int = 0
    status: str = "queued"  # queued | dispatched | done | error
    assigned_to: str = ""
    response_text: str = ""
    error: str = ""
    done_event: threading.Event = field(default_factory=threading.Event)


def get_bridge_token_path() -> Path:
    return Path.home() / ".tierforge" / "bridge_token"


def get_paired_origins_path() -> Path:
    env_path = os.getenv("TIERFORGE_PAIRED_ORIGINS_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    return Path.home() / ".tierforge" / "paired_origins.json"


def default_bridge_offload_log_path() -> Path:
    env_path = os.getenv("TIERFORGE_BRIDGE_OFFLOAD_LOG", "").strip()
    if env_path:
        return Path(env_path).expanduser()
    from core.paths import default_data_dir

    return default_data_dir() / "bridge_offload_log.jsonl"


def _estimate_tokens(text: str) -> int:
    n = len(text or "")
    return (n + 3) // 4 if n > 0 else 0


def record_bridge_offload(
    service: str,
    prompt: str,
    response_text: str,
    *,
    job_id: str = "",
    log_path: Path | str | None = None,
) -> dict[str, Any]:
    """Append a privacy-safe token offload record (counts only, never raw prompt/response text)."""
    in_tok = _estimate_tokens(prompt)
    out_tok = _estimate_tokens(response_text)
    rec: dict[str, Any] = {
        "timestamp": round(time.time(), 3),
        "job_id": job_id or ("job_" + secrets.token_hex(6)),
        "service": (service or "web").lower().strip(),
        "prompt_chars": len(prompt or ""),
        "response_chars": len(response_text or ""),
        "input_tokens": in_tok,
        "output_tokens": out_tok,
        "offloaded_tokens": in_tok + out_tok,
    }
    target = Path(log_path).expanduser() if log_path is not None else default_bridge_offload_log_path()
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec, ensure_ascii=False) + "\n")
    except OSError:
        pass
    return rec


def load_or_create_bridge_token() -> str:
    env_tok = os.getenv("TIERFORGE_BRIDGE_TOKEN", "").strip()
    if env_tok:
        return env_tok
    p = get_bridge_token_path()
    if p.exists():
        tok = p.read_text(encoding="utf-8").strip()
        if tok:
            return tok
    p.parent.mkdir(parents=True, exist_ok=True)
    tok = "tf_" + secrets.token_hex(12)
    flags = os.O_WRONLY | os.O_CREAT | os.O_TRUNC
    fd = os.open(p, flags, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        fh.write(tok)
    if os.name != "nt":
        with contextlib.suppress(OSError):
            os.chmod(p, 0o600)
    return tok


def _is_valid_extension_origin(origin: str) -> bool:
    clean = (origin or "").strip()
    if not clean or any(ch.isspace() for ch in clean) or "\\" in clean or "@" in clean:
        return False
    try:
        parsed = urlparse(clean)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() not in VALID_EXTENSION_SCHEMES:
        return False
    if parsed.username is not None or parsed.password is not None or port is not None:
        return False
    ext_id = parsed.netloc
    if not ext_id or _EXTENSION_ID_RE.fullmatch(ext_id) is None:
        return False
    if parsed.path or parsed.params or parsed.query or parsed.fragment:
        return False
    return f"{parsed.scheme}://{ext_id}" == clean


def _is_allowed_localhost_http_origin(origin: str) -> bool:
    """Strictly parse an HTTP `Origin` header and allow only bare loopback origins (no userinfo/suffix spoofing)."""
    clean = (origin or "").strip()
    if not clean or any(ch.isspace() for ch in clean) or "\\" in clean or "@" in clean:
        return False
    try:
        parsed = urlparse(clean)
        port = parsed.port
    except ValueError:
        return False
    if parsed.scheme.lower() != "http":
        return False
    if parsed.username is not None or parsed.password is not None:
        return False
    hostname = (parsed.hostname or "").lower()
    if hostname not in LOCALHOST_LOOPBACK_HOSTS:
        return False
    if port is not None and not (1 <= port <= 65535):
        return False
    return parsed.path in ("", "/") and not parsed.params and not parsed.query and not parsed.fragment


def _is_allowed_ws_origin(origin: str) -> bool:
    clean = (origin or "").strip()
    if not clean:
        return True  # Native/Python local WS clients omit Origin
    return _is_valid_extension_origin(clean) or _is_allowed_localhost_http_origin(clean)


class ExtensionBridgeState:
    """Thread-safe queue, WebSocket registry & persistent multi-browser pairing state."""

    def __init__(
        self,
        token: str = "",
        browser_ttl_sec: float = DEFAULT_BROWSER_TTL_SEC,
        allow_auto_pair: bool = True,
        offload_log_path: Path | str | None = None,
        max_jobs: int = DEFAULT_MAX_JOBS,
        max_paired_origins: int = DEFAULT_MAX_PAIRED_ORIGINS,
        paired_origins_path: Path | str | None = None,
        ws_ping_interval_sec: float = DEFAULT_WS_PING_INTERVAL_SEC,
        ws_auth_timeout_sec: float = DEFAULT_WS_AUTH_TIMEOUT_SEC,
        body_read_deadline_sec: float = DEFAULT_BODY_READ_DEADLINE_SEC,
        pair_code: Optional[str] = None,
    ) -> None:
        self.token = token
        self.browser_ttl_sec = float(browser_ttl_sec)
        self.allow_auto_pair = allow_auto_pair
        self.max_jobs = max(1, int(max_jobs))
        self.max_paired_origins = max(1, int(max_paired_origins))
        self.ws_ping_interval_sec = max(0.05, float(ws_ping_interval_sec))
        self.ws_auth_timeout_sec = max(0.1, float(ws_auth_timeout_sec))
        self.body_read_deadline_sec = max(0.1, float(body_read_deadline_sec))
        if pair_code is None:
            env_code = os.getenv("TIERFORGE_BRIDGE_PAIR_CODE", "").strip()
            self.pair_code = env_code if env_code else secrets.token_urlsafe(12)
        else:
            self.pair_code = pair_code.strip()
        self.setup_nonce: str = secrets.token_urlsafe(16)
        self.offload_log_path: Path | None = (
            Path(offload_log_path).expanduser()
            if offload_log_path is not None
            else default_bridge_offload_log_path()
        )
        self.paired_origins_path: Path | None = (
            Path(paired_origins_path).expanduser() if paired_origins_path is not None else None
        )
        self.paired_origins: list[str] = self._load_paired_origins()
        self._lock = threading.Lock()
        self._shutdown_event = threading.Event()
        self._browsers: dict[str, ConnectedBrowser] = {}
        self._ws_clients: dict[str, LocalWebSocketConnection] = {}
        self._jobs: dict[str, BridgeJob] = {}

    @property
    def paired_origin(self) -> str:
        """Primary paired origin (backward-compatible view of `paired_origins[0]`)."""
        return self.paired_origins[0] if self.paired_origins else ""

    @paired_origin.setter
    def paired_origin(self, value: str) -> None:
        clean = (value or "").strip()
        if not clean:
            self.paired_origins = []
        elif clean not in self.paired_origins:
            self.paired_origins.insert(0, clean)

    def _load_paired_origins(self) -> list[str]:
        if self.paired_origins_path is None or not self.paired_origins_path.is_file():
            return []
        try:
            raw = json.loads(self.paired_origins_path.read_text(encoding="utf-8"))
            items = raw.get("origins", []) if isinstance(raw, dict) else (raw if isinstance(raw, list) else [])
            loaded: list[str] = []
            for item in items:
                s = str(item).strip()
                if _is_valid_extension_origin(s) and s not in loaded:
                    loaded.append(s)
            return loaded[: self.max_paired_origins]
        except (OSError, ValueError, json.JSONDecodeError):
            return []

    def _save_paired_origins_locked(self) -> None:
        if self.paired_origins_path is None:
            return
        try:
            payload = {"origins": list(self.paired_origins), "max_origins": self.max_paired_origins}
            atomic_write_json(self.paired_origins_path, payload)
        except OSError:
            pass

    def is_origin_paired(self, origin: str) -> bool:
        clean = (origin or "").strip().lower()
        if not clean:
            return False
        with self._lock:
            return any(item.lower() == clean for item in self.paired_origins)

    def _prune_jobs_locked(self) -> None:
        """Keep `_jobs` strictly bounded to `self.max_jobs` (evicting oldest completed jobs first)."""
        if len(self._jobs) <= self.max_jobs:
            return
        completed = sorted(
            (j for j in self._jobs.values() if j.status in ("done", "error")),
            key=lambda j: j.created_at,
        )
        for j in completed:
            if len(self._jobs) <= self.max_jobs:
                return
            self._jobs.pop(j.job_id, None)
        if len(self._jobs) <= self.max_jobs:
            return
        oldest = sorted(self._jobs.values(), key=lambda j: j.created_at)
        for j in oldest:
            if len(self._jobs) <= self.max_jobs:
                return
            self._jobs.pop(j.job_id, None)

    def try_pair_origin(self, origin: str) -> tuple[bool, str]:
        """Multi-browser persistent extension allowlist (default up to 4 valid extension origins)."""
        clean = (origin or "").strip()
        if not _is_valid_extension_origin(clean):
            return False, "extension_origin_required"
        with self._lock:
            if any(item.lower() == clean.lower() for item in self.paired_origins):
                return True, clean
            if len(self.paired_origins) < self.max_paired_origins:
                self.paired_origins.append(clean)
                self._save_paired_origins_locked()
                return True, clean
            return False, "already_paired_to_another_origin"

    def prune_stale_browsers(self) -> None:
        now = time.time()
        with self._lock:
            stale: list[str] = []
            for cid, b in self._browsers.items():
                ws_conn = self._ws_clients.get(cid)
                if ws_conn is not None and not ws_conn.closed:
                    continue
                if now - b.last_seen > self.browser_ttl_sec:
                    stale.append(cid)
            for cid in stale:
                del self._browsers[cid]

    def active_browsers(self) -> list[ConnectedBrowser]:
        self.prune_stale_browsers()
        with self._lock:
            return list(self._browsers.values())

    def _claim_job_locked(self, client_id: str) -> Optional[dict[str, Any]]:
        queued = [j for j in self._jobs.values() if j.status == "queued"]
        queued.sort(key=lambda j: j.created_at)
        if not queued:
            return None

        chosen = queued[0]
        b_obj = self._browsers.get(client_id)
        if b_obj is not None:
            for j in queued:
                if b_obj.has_service(j.service):
                    chosen = j
                    break

        chosen.status = "dispatched"
        chosen.assigned_to = client_id
        chosen.last_progress_at = time.time()
        return {
            "job_id": chosen.job_id,
            "service": chosen.service,
            "prompt": chosen.prompt,
        }

    def register_heartbeat(
        self,
        client_id: str,
        browser: str,
        tabs: list[str],
        *,
        transport: str = "http",
    ) -> Optional[dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._browsers[client_id] = ConnectedBrowser(
                client_id=client_id,
                browser=browser or "unknown",
                tabs=[str(t) for t in tabs],
                last_seen=now,
                transport=transport,
            )
            return self._claim_job_locked(client_id)

    def register_ws_client(
        self,
        client_id: str,
        conn: LocalWebSocketConnection,
        browser: str,
        tabs: list[str],
    ) -> Optional[dict[str, Any]]:
        now = time.time()
        with self._lock:
            self._ws_clients[client_id] = conn
            self._browsers[client_id] = ConnectedBrowser(
                client_id=client_id,
                browser=browser or "chromium",
                tabs=[str(t) for t in tabs],
                last_seen=now,
                transport="ws",
            )
            return self._claim_job_locked(client_id)

    def touch_browser(self, client_id: str) -> None:
        if not client_id:
            return
        with self._lock:
            b = self._browsers.get(client_id)
            if b is not None:
                b.last_seen = time.time()

    def unregister_ws_client(
        self,
        client_id: str,
        conn: Optional[LocalWebSocketConnection] = None,
    ) -> None:
        if not client_id:
            return
        with self._lock:
            current = self._ws_clients.get(client_id)
            if conn is None or current is conn:
                self._ws_clients.pop(client_id, None)
                b = self._browsers.get(client_id)
                if b is not None and b.transport == "ws":
                    b.last_seen = time.time()

    def claim_job_for_client(self, client_id: str) -> Optional[dict[str, Any]]:
        with self._lock:
            if client_id not in self._browsers:
                return None
            return self._claim_job_locked(client_id)

    def _push_job_to_ws(self, job_id: str) -> bool:
        target_conn: Optional[LocalWebSocketConnection] = None
        payload: Optional[dict[str, Any]] = None
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None or job.status != "queued":
                return False
            # Prefer a WS browser that already has the target service tab open
            chosen_cid = ""
            for cid, conn in self._ws_clients.items():
                if conn.closed:
                    continue
                b = self._browsers.get(cid)
                if b is not None and b.has_service(job.service):
                    chosen_cid = cid
                    break
            if not chosen_cid:
                for cid, conn in self._ws_clients.items():
                    if not conn.closed:
                        chosen_cid = cid
                        break
            if not chosen_cid:
                return False
            target_conn = self._ws_clients[chosen_cid]
            job.status = "dispatched"
            job.assigned_to = chosen_cid
            job.last_progress_at = time.time()
            payload = {
                "type": "job",
                "job": {
                    "job_id": job.job_id,
                    "service": job.service,
                    "prompt": job.prompt,
                },
            }

        if target_conn is not None and payload is not None:
            try:
                target_conn.send_json(payload)
                return True
            except (OSError, ConnectionError):
                with self._lock:
                    job = self._jobs.get(job_id)
                    if job is not None and job.status == "dispatched":
                        job.status = "queued"
                        job.assigned_to = ""
        return False

    def enqueue_job(self, service: str, prompt: str) -> BridgeJob:
        job_id = "job_" + secrets.token_hex(6)
        job = BridgeJob(job_id=job_id, service=service.lower().strip(), prompt=prompt)
        with self._lock:
            self._jobs[job_id] = job
            self._prune_jobs_locked()
        self._push_job_to_ws(job_id)
        return job

    def record_job_progress(self, job_id: str, *, client_id: str = "", stage: str = "") -> bool:
        """Record an async progress heartbeat from the extension so long jobs never expire."""
        _ = stage
        now = time.time()
        with self._lock:
            job = self._jobs.get(job_id)
            if job is None:
                return False
            job.last_progress_at = now
            job.progress_count += 1
            cid = client_id or job.assigned_to
            if cid and cid in self._browsers:
                self._browsers[cid].last_seen = now
            return True

    def complete_job(self, job_id: str, *, ok: bool, response_text: str = "", error: str = "") -> bool:
        recorded: tuple[str, str, str, str] | None = None
        with self._lock:
            job = self._jobs.get(job_id)
            if not job or job.status in ("done", "error"):
                return False
            job.status = "done" if ok else "error"
            job.response_text = response_text
            job.error = error
            if job.assigned_to and job.assigned_to in self._browsers:
                self._browsers[job.assigned_to].last_seen = time.time()
            if ok:
                recorded = (job.service, job.prompt, response_text, job.job_id)
            job.done_event.set()
            self._prune_jobs_locked()
        if recorded is not None and self.offload_log_path is not None:
            record_bridge_offload(
                recorded[0],
                recorded[1],
                recorded[2],
                job_id=recorded[3],
                log_path=self.offload_log_path,
            )
        return True

    def request_shutdown(self) -> None:
        self._shutdown_event.set()
        with self._lock:
            conns = list(self._ws_clients.values())
            self._ws_clients.clear()
        for conn in conns:
            conn.close()

    @property
    def shutting_down(self) -> bool:
        return self._shutdown_event.is_set()

    def health_payload(self) -> dict[str, Any]:
        browsers = self.active_browsers()
        with self._lock:
            ws_count = sum(1 for c in self._ws_clients.values() if not c.closed)
            origins = list(self.paired_origins)
        return {
            "ok": True,
            "bridge": "tierforge-extension-bridge",
            "version": "2.0",
            "connected_count": len(browsers),
            "ws_connected_count": ws_count,
            "browser_ttl_sec": self.browser_ttl_sec,
            "paired_origin": origins[0] if origins else "",
            "paired_origins": origins,
            "browsers": [
                {
                    "client_id": b.client_id,
                    "browser": b.browser,
                    "tabs": b.tabs,
                    "transport": b.transport,
                }
                for b in browsers
            ],
            "services_ready": {
                svc: any(b.has_service(svc) for b in browsers)
                for svc in ("gemini", "chatgpt", "claude", "flow")
            },
        }


DEFAULT_HTTP_SOCKET_TIMEOUT_SEC = 10.0


class _DaemonThreadingHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def _make_handler(state: ExtensionBridgeState):
    class _BridgeHandler(BaseHTTPRequestHandler):
        def setup(self) -> None:
            super().setup()
            with contextlib.suppress(OSError):
                self.connection.settimeout(DEFAULT_HTTP_SOCKET_TIMEOUT_SEC)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return  # Quiet local daemon

        def _send_json(
            self,
            status: int,
            payload: dict[str, Any],
            *,
            allow_unpaired_origin: bool = False,
        ) -> None:
            raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                self.send_response(status)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                origin = self.headers.get("Origin", "")
                if _is_valid_extension_origin(origin) and (
                    allow_unpaired_origin or state.is_origin_paired(origin)
                ):
                    self.send_header("Access-Control-Allow-Origin", origin)
                    self.send_header("Access-Control-Allow-Headers", "Content-Type, X-TierForge-Token, X-TierForge-Pair-Code")
                    self.send_header("Access-Control-Allow-Methods", "GET, POST, OPTIONS")
                    self.send_header("Vary", "Origin")
                self.end_headers()
                self.wfile.write(raw)

        def _check_loopback_host(self) -> bool:
            host_headers = self.headers.get_all("Host") or []
            if len(host_headers) >= 2:
                self.close_connection = True
                self._send_json(400, {"ok": False, "error": "duplicate_host_header"})
                return False
            if len(host_headers) == 1 and is_allowed_localhost_host_header(host_headers[0]):
                return True
            self.close_connection = True
            self._send_json(403, {"ok": False, "error": "forbidden_host_header"})
            return False

        def _check_auth(self, supplied: Optional[str] = None) -> bool:
            if not state.token:
                return True
            got = (supplied if supplied is not None else self.headers.get("X-TierForge-Token", "")).strip()
            return secrets.compare_digest(got, state.token)

        def _drain_body(self) -> tuple[bytes, bool, bool]:
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                return b"", False, False
            if length <= 0:
                return b"", False, False
            prev_timeout = self.connection.gettimeout()
            read_once = getattr(self.rfile, "read1", self.rfile.read)
            if length > MAX_BODY_BYTES:
                # Anti-Slowloris & Slow-Trickle defense: bound total wall-clock time (0.5s) AND
                # use single-recv `read1()` so trickling 1 byte every 0.12s cannot keep the
                # worker thread alive past the hard deadline.
                self.close_connection = True
                deadline = time.monotonic() + DEFAULT_OVERSIZED_DRAIN_DEADLINE_SEC
                try:
                    remaining = min(length, MAX_BODY_BYTES + 65_536)
                    while remaining > 0:
                        time_left = deadline - time.monotonic()
                        if time_left <= 0:
                            break
                        with contextlib.suppress(OSError):
                            self.connection.settimeout(min(0.25, max(0.01, time_left)))
                        chunk = read_once(min(remaining, 65_536))
                        if not chunk:
                            break
                        remaining -= len(chunk)
                except (TimeoutError, OSError):
                    pass
                finally:
                    with contextlib.suppress(OSError):
                        self.connection.settimeout(prev_timeout)
                return b"", True, False
            # Bounded wall-clock deadline + single-recv `read1()` for normal bodies too (anti-trickle).
            deadline = time.monotonic() + state.body_read_deadline_sec
            buf = bytearray()
            remaining = length
            timed_out = False
            try:
                while remaining > 0:
                    time_left = deadline - time.monotonic()
                    if time_left <= 0:
                        timed_out = True
                        self.close_connection = True
                        break
                    with contextlib.suppress(OSError):
                        self.connection.settimeout(min(0.25, max(0.01, time_left)))
                    chunk = read_once(min(remaining, 65_536))
                    if not chunk:
                        self.close_connection = True
                        break
                    buf.extend(chunk)
                    remaining -= len(chunk)
            except (TimeoutError, OSError):
                timed_out = remaining > 0
                self.close_connection = True
            finally:
                with contextlib.suppress(OSError):
                    self.connection.settimeout(prev_timeout)
            return bytes(buf), False, timed_out

        def _parse_json_bytes(self, raw: bytes) -> dict[str, Any]:
            if not raw:
                return {}
            data = json.loads(raw.decode("utf-8", errors="replace"))
            return data if isinstance(data, dict) else {}

        def _read_json(self) -> dict[str, Any]:
            raw, _, _ = self._drain_body()
            return self._parse_json_bytes(raw)

        def _send_html(self, status: int, html: str) -> None:
            raw = html.encode("utf-8")
            with contextlib.suppress(BrokenPipeError, ConnectionResetError, ConnectionAbortedError, TimeoutError, OSError):
                self.send_response(status)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header("Referrer-Policy", "no-referrer")
                self.end_headers()
                self.wfile.write(raw)

        def _handle_websocket(self) -> None:
            if not self._check_loopback_host():
                return
            origin = self.headers.get("Origin", "")
            if not _is_allowed_ws_origin(origin):
                self._send_json(403, {"ok": False, "error": "forbidden_ws_origin"})
                return

            parsed = urlparse(self.path)
            qs = parse_qs(parsed.query)
            qs_token = (qs.get("token", [""])[0] or "").strip()
            hdr_token = self.headers.get("X-TierForge-Token", "").strip()
            authed = self._check_auth(qs_token or hdr_token)
            if state.token and (qs_token or hdr_token) and not authed:
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return

            ws_key = self.headers.get("Sec-WebSocket-Key", "").strip()
            if self.headers.get("Upgrade", "").lower() != "websocket" or not ws_key:
                self._send_json(400, {"ok": False, "error": "websocket_upgrade_required"})
                return

            # Upgrade raw socket to RFC 6455 WebSocket
            self.connection.sendall(build_server_upgrade_response(ws_key))
            self.close_connection = True
            conn = LocalWebSocketConnection(self.connection, is_client=False)
            client_id = ""
            last_ping = time.monotonic()
            last_pong_seen = conn.pong_count
            poll_step = min(0.25, state.ws_ping_interval_sec)
            auth_deadline = None if authed else (time.monotonic() + state.ws_auth_timeout_sec)

            try:
                while not state.shutting_down and not conn.closed:
                    recv_timeout = poll_step
                    if not authed and auth_deadline is not None:
                        auth_left = auth_deadline - time.monotonic()
                        if auth_left <= 0:
                            conn.send_json({"type": "error", "error": "auth_timeout"})
                            conn.close(code=4401, reason="auth_timeout")
                            break
                        recv_timeout = min(poll_step, max(0.05, auth_left))
                    try:
                        raw_msg = conn.recv_message(
                            timeout=recv_timeout,
                            deadline=None if authed else auth_deadline,
                        )
                    except TimeoutError:
                        now_m = time.monotonic()
                        if not authed:
                            if auth_deadline is not None and now_m >= auth_deadline:
                                with contextlib.suppress(OSError, TimeoutError):
                                    conn.send_json({"type": "error", "error": "auth_timeout"})
                                conn.close(code=4401, reason="auth_timeout")
                                break
                            continue
                        if conn.pong_count != last_pong_seen:
                            last_pong_seen = conn.pong_count
                            state.touch_browser(client_id)
                        if now_m - last_ping >= state.ws_ping_interval_sec:
                            try:
                                conn.send_ping(b"tf-keepalive")
                                last_ping = now_m
                            except (OSError, ConnectionError):
                                break
                        if client_id:
                            pending = state.claim_job_for_client(client_id)
                            if pending is not None:
                                conn.send_json({"type": "job", "job": pending})
                        continue

                    if raw_msg is None:
                        break

                    if conn.pong_count != last_pong_seen:
                        last_pong_seen = conn.pong_count
                        state.touch_browser(client_id)

                    try:
                        msg = json.loads(raw_msg)
                    except json.JSONDecodeError:
                        continue
                    if not isinstance(msg, dict):
                        continue

                    mtype = str(msg.get("type") or "").lower().strip()
                    if not authed:
                        msg_tok = str(msg.get("token") or "").strip()
                        if mtype != "hello" or not self._check_auth(msg_tok):
                            conn.send_json({"type": "error", "error": "unauthorized"})
                            conn.close(code=4401, reason="unauthorized")
                            break
                        authed = True
                        auth_deadline = None

                    if mtype in ("hello", "heartbeat"):
                        client_id = str(msg.get("client_id") or client_id or f"ws_{secrets.token_hex(4)}")
                        browser = str(msg.get("browser") or "chromium")
                        raw_tabs = msg.get("tabs")
                        tabs = [str(t) for t in raw_tabs] if isinstance(raw_tabs, list) else []
                        pending = state.register_ws_client(client_id, conn, browser, tabs)
                        conn.send_json({"type": "ack", "ok": True, "client_id": client_id})
                        if pending is not None:
                            conn.send_json({"type": "job", "job": pending})
                    elif mtype == "progress":
                        jid = str(msg.get("job_id") or "")
                        cid = str(msg.get("client_id") or client_id)
                        stage = str(msg.get("stage") or "")
                        ok_prog = state.record_job_progress(jid, client_id=cid, stage=stage)
                        conn.send_json({"type": "progress_ack", "ok": ok_prog, "job_id": jid})
                    elif mtype == "result":
                        jid = str(msg.get("job_id") or "")
                        ok = bool(msg.get("ok", True))
                        text = str(msg.get("response_text") or "")
                        err = str(msg.get("error") or "")
                        found = state.complete_job(jid, ok=ok, response_text=text, error=err)
                        conn.send_json({"type": "result_ack", "ok": found, "job_id": jid})
                    elif mtype == "ping":
                        state.touch_browser(client_id)
                        conn.send_json({"type": "pong", "ts": time.time()})
            except (OSError, ConnectionError):
                pass
            finally:
                state.unregister_ws_client(client_id, conn)
                conn.close()

        def do_OPTIONS(self) -> None:  # noqa: N802
            if not self._check_loopback_host():
                return
            route = self.path.split("?")[0]
            self._send_json(200, {"ok": True}, allow_unpaired_origin=(route == "/extension/pair"))

        def do_GET(self) -> None:  # noqa: N802
            if not self._check_loopback_host():
                return
            route = self.path.split("?")[0]
            if route == "/ws":
                self._handle_websocket()
                return
            if route in ("/", "/setup"):
                rendered = (
                    SETUP_WIZARD_HTML.replace("__TIERFORGE_SETUP_NONCE__", state.setup_nonce)
                    .replace("__TIERFORGE_PAIR_CODE__", html.escape(state.pair_code, quote=True))
                )
                self._send_html(200, rendered)
                return
            if route == "/health":
                self._send_json(200, state.health_payload())
                return
            self._send_json(404, {"ok": False, "error": "not_found"})

        def do_POST(self) -> None:  # noqa: N802
            if not self._check_loopback_host():
                return
            route = self.path.split("?")[0]
            # Drain POST body within bounded wall-clock deadlines for valid loopback hosts
            raw_body, too_large, body_timed_out = self._drain_body()
            if too_large:
                self._send_json(
                    413,
                    {"ok": False, "error": "payload_too_large", "max_bytes": MAX_BODY_BYTES},
                )
                return
            if body_timed_out:
                self._send_json(
                    408,
                    {"ok": False, "error": "request_body_timeout"},
                )
                return

            # 1-Click Layer-2 browser launch: requires valid X-TierForge-Token OR same-origin /setup CSRF nonce
            if route == "/setup/launch-browser":
                origin = self.headers.get("Origin", "")
                if origin and not _is_allowed_localhost_http_origin(origin):
                    self._send_json(403, {"ok": False, "error": "localhost_origin_required"})
                    return
                nonce = self.headers.get("X-TierForge-Setup-Nonce", "").strip()
                valid_wizard = (
                    bool(nonce)
                    and secrets.compare_digest(nonce, state.setup_nonce)
                    and _is_allowed_localhost_http_origin(origin)
                )
                if not (self._check_auth() or valid_wizard):
                    self._send_json(401, {"ok": False, "error": "unauthorized"})
                    return
                try:
                    body = self._parse_json_bytes(raw_body)
                    from core.cdp_bridge import launch_managed_browser

                    ep = launch_managed_browser(
                        service=str(body.get("service") or "gemini"),
                        preferred_browser=body.get("browser"),
                    )
                    self._send_json(200, {"ok": True, "browser": ep.browser, "cdp_url": ep.url})
                except Exception as exc:
                    self._send_json(500, {"ok": False, "error": str(exc)})
                return

            # Multi-browser persistent auto-pairing allowlist (strictly browser extension origins on 127.0.0.1)
            if route == "/extension/pair":
                origin = self.headers.get("Origin", "")
                if not state.allow_auto_pair:
                    self._send_json(403, {"ok": False, "error": "auto_pair_disabled"})
                    return
                if not _is_valid_extension_origin(origin):
                    self._send_json(403, {"ok": False, "error": "extension_origin_required"})
                    return
                if state.pair_code:
                    supplied_code = self.headers.get("X-TierForge-Pair-Code", "").strip()
                    if not supplied_code:
                        with contextlib.suppress(Exception):
                            pair_body = self._parse_json_bytes(raw_body)
                            supplied_code = str(pair_body.get("pair_code") or "").strip()
                    if not supplied_code or not secrets.compare_digest(supplied_code, state.pair_code):
                        self._send_json(403, {"ok": False, "error": "invalid_pair_code"})
                        return
                ok_pair, info = state.try_pair_origin(origin)
                if not ok_pair:
                    self._send_json(403, {"ok": False, "error": info})
                    return
                self._send_json(
                    200,
                    {
                        "ok": True,
                        "token": state.token,
                        "auto_paired": True,
                        "pinned_origin": info,
                        "paired_origins": list(state.paired_origins),
                    },
                    allow_unpaired_origin=True,
                )
                return

            if not self._check_auth():
                self._send_json(401, {"ok": False, "error": "unauthorized"})
                return
            try:
                body = self._parse_json_bytes(raw_body)
            except Exception as exc:
                self._send_json(400, {"ok": False, "error": f"invalid_json: {exc}"})
                return

            if route == "/extension/heartbeat":
                cid = str(body.get("client_id") or "default")
                browser = str(body.get("browser") or "chromium")
                raw_tabs = body.get("tabs")
                tabs: list[str] = [str(t) for t in raw_tabs] if isinstance(raw_tabs, list) else []
                next_job = state.register_heartbeat(cid, browser, tabs, transport="http")
                self._send_json(200, {"ok": True, "job": next_job})
                return

            if route == "/extension/progress":
                job_id = str(body.get("job_id") or "")
                cid = str(body.get("client_id") or "")
                stage = str(body.get("stage") or "")
                found = state.record_job_progress(job_id, client_id=cid, stage=stage)
                self._send_json(200 if found else 404, {"ok": found})
                return

            if route == "/extension/result":
                job_id = str(body.get("job_id") or "")
                ok = bool(body.get("ok", True))
                text = str(body.get("response_text") or "")
                err = str(body.get("error") or "")
                found = state.complete_job(job_id, ok=ok, response_text=text, error=err)
                self._send_json(200 if found else 404, {"ok": found})
                return

            if route == "/dispatch":
                service = str(body.get("service") or "gemini")
                prompt = str(body.get("prompt") or "").strip()
                raw_timeout = body.get("timeout_sec", 180.0)
                if raw_timeout is None:
                    timeout_sec = 180.0
                elif isinstance(raw_timeout, bool):
                    self._send_json(400, {"ok": False, "error": "invalid_timeout_sec"})
                    return
                else:
                    try:
                        timeout_sec = float(raw_timeout)
                    except (TypeError, ValueError):
                        self._send_json(400, {"ok": False, "error": "invalid_timeout_sec"})
                        return
                    if not math.isfinite(timeout_sec):
                        self._send_json(400, {"ok": False, "error": "invalid_timeout_sec"})
                        return
                timeout_sec = min(600.0, max(1.0, timeout_sec))
                if not prompt:
                    self._send_json(400, {"ok": False, "error": "empty_prompt"})
                    return
                if not state.active_browsers():
                    self._send_json(
                        503,
                        {
                            "ok": False,
                            "error": "No browser extension connected. Open Chrome/CocCoc/Edge/Firefox with TierForge Bridge Extension enabled.",
                        },
                    )
                    return
                job = state.enqueue_job(service=service, prompt=prompt)
                finished = job.done_event.wait(timeout=max(1.0, timeout_sec))
                if not finished:
                    state.complete_job(job.job_id, ok=False, error="timeout")
                    self._send_json(504, {"ok": False, "job_id": job.job_id, "error": "extension_timeout"})
                    return
                if job.status == "done":
                    self._send_json(200, {"ok": True, "job_id": job.job_id, "response_text": job.response_text})
                else:
                    self._send_json(500, {"ok": False, "job_id": job.job_id, "error": job.error or "extension_error"})
                return

            self._send_json(404, {"ok": False, "error": "not_found"})

    return _BridgeHandler


class ExtensionBridgeServer:
    """Localhost-only HTTP + RFC 6455 WebSocket bridge daemon (`127.0.0.1`) for TierForge MV3 Extension."""

    def __init__(
        self,
        host: str = DEFAULT_BRIDGE_HOST,
        port: int = DEFAULT_BRIDGE_PORT,
        token: Optional[str] = None,
        browser_ttl_sec: float = DEFAULT_BROWSER_TTL_SEC,
        allow_auto_pair: bool = True,
        max_paired_origins: int = DEFAULT_MAX_PAIRED_ORIGINS,
        paired_origins_path: Path | str | None = None,
        ws_ping_interval_sec: float = DEFAULT_WS_PING_INTERVAL_SEC,
        pair_code: Optional[str] = None,
    ) -> None:
        if host not in ("127.0.0.1", "localhost"):
            raise ValueError("ExtensionBridgeServer must bind strictly to localhost (127.0.0.1).")
        self.host = host
        self.token = "" if token == "" else (token or load_or_create_bridge_token())
        resolved_origins_path: Path | str | None = paired_origins_path
        if resolved_origins_path is None and (port != 0 or os.getenv("TIERFORGE_PAIRED_ORIGINS_PATH", "").strip()):
            resolved_origins_path = get_paired_origins_path()
        self.state = ExtensionBridgeState(
            token=self.token,
            browser_ttl_sec=browser_ttl_sec,
            allow_auto_pair=allow_auto_pair,
            max_paired_origins=max_paired_origins,
            paired_origins_path=resolved_origins_path,
            ws_ping_interval_sec=ws_ping_interval_sec,
            pair_code=pair_code,
        )
        self._httpd = _DaemonThreadingHTTPServer((self.host, port), _make_handler(self.state))
        self.port: int = int(self._httpd.server_address[1])
        self._thread: Optional[threading.Thread] = None

    @property
    def base_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def ws_url(self) -> str:
        return f"ws://{self.host}:{self.port}/ws"

    def start_background(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(
            target=self._httpd.serve_forever,
            kwargs={"poll_interval": 0.05},
            daemon=True,
        )
        self._thread.start()

    def serve_forever(self) -> None:
        self._httpd.serve_forever()

    def stop(self) -> None:
        self.state.request_shutdown()
        self._httpd.shutdown()
        self._httpd.server_close()


class ExtensionBridgeClient:
    """Stdlib client for querying and dispatching prompts through the Layer-3 Extension Bridge."""

    def __init__(
        self,
        base_url: Optional[str] = None,
        token: Optional[str] = None,
    ) -> None:
        port = int(os.getenv("TIERFORGE_BRIDGE_PORT", str(DEFAULT_BRIDGE_PORT)))
        self.base_url = (base_url or f"http://{DEFAULT_BRIDGE_HOST}:{port}").rstrip("/")
        self.token = "" if token == "" else (token if token is not None else self._read_existing_token())

    @staticmethod
    def _read_existing_token() -> str:
        env_tok = os.getenv("TIERFORGE_BRIDGE_TOKEN", "").strip()
        if env_tok:
            return env_tok
        p = get_bridge_token_path()
        if p.exists():
            return p.read_text(encoding="utf-8").strip()
        return ""

    def health(self, timeout: float = 1.5) -> Optional[dict[str, Any]]:
        try:
            with urlopen_loopback_safe(f"{self.base_url}/health", timeout=timeout) as resp:
                if getattr(resp, "status", 200) != 200:
                    return None
                data = json.loads(resp.read().decode("utf-8"))
                return data if isinstance(data, dict) else None
        except Exception:
            return None

    def is_ready(self, timeout: float = 1.5) -> bool:
        h = self.health(timeout=timeout)
        return bool(h and h.get("ok") and int(h.get("connected_count", 0)) > 0)

    def dispatch_prompt(
        self,
        prompt: str,
        *,
        service: str = "gemini",
        timeout_sec: float = 180.0,
        redact_secrets: bool = True,
        trim_response: bool = False,
        max_response_chars: int = 4000,
    ) -> str:
        outgoing = prompt
        if redact_secrets:
            from core.output_trimmer import redact_secrets_text

            outgoing, _ = redact_secrets_text(prompt)

        payload = json.dumps(
            {"service": service, "prompt": outgoing, "timeout_sec": timeout_sec},
            ensure_ascii=False,
        ).encode("utf-8")
        headers = {"Content-Type": "application/json"}
        if self.token:
            headers["X-TierForge-Token"] = self.token
        req = urllib.request.Request(f"{self.base_url}/dispatch", data=payload, headers=headers, method="POST")
        try:
            with urlopen_loopback_safe(req, timeout=timeout_sec + 5.0) as resp:
                body = json.loads(resp.read().decode("utf-8"))
                if not body.get("ok"):
                    raise RuntimeError(body.get("error", "extension_bridge_failed"))
                text = str(body.get("response_text", ""))
                if trim_response and text:
                    from core.output_trimmer import trim_output

                    return trim_output(text, max_chars=max_response_chars).text
                return text
        except urllib.error.HTTPError as exc:
            err_body = exc.read().decode("utf-8", errors="replace")
            raise RuntimeError(f"ExtensionBridge HTTP {exc.code}: {err_body}") from exc
