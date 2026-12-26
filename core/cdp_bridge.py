"""Universal Multi-Browser Auto-Bridge & 3-Tier Execution Router (100% Python stdlib).

Layer 1 — Multi-Browser Auto-Discovery:
  Discovers active `--remote-debugging-port=<N>` endpoints across Chrome, Coc Coc, Edge,
  Brave, Opera, Vivaldi, and Chromium on Windows/macOS/Linux, plus Chrome 144+
  `DevToolsActivePort` files.

Layer 2 — Zero-Touch Isolated Auto-Launch & Direct Stdlib CDP Execution (Chrome 136-158+ Safe):
  Launches a dedicated isolated worker profile (`~/.tierforge/browser-profile`) with
  restricted localhost CORS origins, anti-background-throttling flags, stale `SingletonLock`
  hygiene, optional clean `login_mode=True` (zero automation flags), and direct prompt
  execution via pure stdlib RFC 6455 WebSocket (`core/ws_local.py`) — zero Playwright/Selenium.

3-Tier Router:
  Tier 0 (Local Python, $0) -> Tier 0.5 (Ollama Local, $0) -> Tier 1 (Extension / Direct CDP, $0).
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import ctypes
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time
import urllib.request
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import urlparse

from core.paths import urlopen_loopback_safe
from core.ws_local import LocalWebSocketClient, LocalWebSocketConnection

SERVICE_URL_MAP: dict[str, str] = {
    "gemini": "https://gemini.google.com/app",
    "flow": "https://labs.google/fx/tools/flow",
    "chatgpt": "https://chatgpt.com/",
    "claude": "https://claude.ai/",
    "any": "https://gemini.google.com/app",
}

WINDOWS_CHROMIUM_PROCESSES: tuple[str, ...] = (
    "chrome.exe",
    "browser.exe",  # Coc Coc
    "msedge.exe",
    "brave.exe",
    "opera.exe",
    "vivaldi.exe",
    "chromium.exe",
)

SINGLETON_LOCK_FILES: tuple[str, ...] = (
    "SingletonLock",
    "SingletonCookie",
    "SingletonSocket",
    "lockfile",
)

PID_SIDECAR_FILENAME = ".tierforge_browser.pid"

BLOCKED_AUTH_URL_PATTERNS: tuple[str, ...] = (
    "accounts.google.com",
    "/auth/login",
    "/login",
    "challenges.cloudflare.com",
)


@dataclass
class BrowserCandidate:
    name: str
    executable: str


@dataclass
class CDPEndpoint:
    port: int
    url: str
    tabs: list[str] = field(default_factory=list)
    browser: str = "chromium"

    def has_service(self, service: str) -> bool:
        s = (service or "").lower().strip()
        if s in ("gemini", "flow", "chatgpt", "claude"):
            return any(_url_matches_service(t, s) for t in self.tabs)
        return True


def get_default_profile_dir() -> Path:
    """Return dedicated isolated profile directory (safe for Chrome 136-158+ CDP security rules)."""
    override = os.getenv("TIERFORGE_BROWSER_PROFILE", "").strip()
    if override:
        return Path(override).expanduser()
    return Path.home() / ".tierforge" / "browser-profile"


def find_free_port(start: int = 9222, end: int = 9299) -> int:
    """Find an unused localhost TCP port in [start, end]."""
    for port in range(start, end + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            try:
                sock.bind(("127.0.0.1", port))
                return port
            except OSError:
                continue
    raise RuntimeError(f"No free localhost TCP port found in range {start}-{end}.")


def _is_pid_alive(pid: int) -> bool:
    """Return True if process `pid` is currently running (100% stdlib, cross-OS)."""
    if pid <= 0:
        return False
    if os.name == "nt":
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
        STILL_ACTIVE = 259
        try:
            kernel32 = ctypes.windll.kernel32  # type: ignore[attr-defined]
            handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
            if not handle:
                return False
            try:
                exit_code = ctypes.c_ulong(0)
                ok = kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code))
                return bool(ok and exit_code.value == STILL_ACTIVE)
            finally:
                kernel32.CloseHandle(handle)
        except (AttributeError, OSError, ValueError):
            return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _extract_pid_from_lock(profile_dir: Path) -> Optional[int]:
    """Extract owning PID from Chromium SingletonLock (symlink/text) or sidecar PID file."""
    sidecar = profile_dir / PID_SIDECAR_FILENAME
    if sidecar.is_file():
        try:
            raw = sidecar.read_text(encoding="utf-8", errors="ignore").strip()
            if raw.isdigit():
                return int(raw)
        except OSError:
            pass

    lock_path = profile_dir / "SingletonLock"
    if lock_path.is_symlink():
        try:
            target = os.readlink(lock_path)
            m = re.search(r"-(\d+)$", target.strip())
            if m:
                return int(m.group(1))
        except OSError:
            pass
    elif lock_path.is_file():
        try:
            raw = lock_path.read_text(encoding="utf-8", errors="ignore").strip()
            m = re.search(r"(\d+)$", raw)
            if m:
                return int(m.group(1))
        except OSError:
            pass
    return None


def _is_profile_dir_in_use_by_process(profile_dir: Path) -> bool:
    """Check whether any running browser process has `--user-data-dir` matching `profile_dir`."""
    norm_target = str(profile_dir.resolve()).lower().rstrip("\\/")
    if not norm_target:
        return False
    if os.name == "nt":
        try:
            proc_filter = " OR ".join(f"name='{p}'" for p in WINDOWS_CHROMIUM_PROCESSES)
            ps_cmd = (
                f"Get-CimInstance Win32_Process -Filter \"{proc_filter}\" "
                "| Where-Object { $_.CommandLine -match 'user-data-dir' } "
                "| ForEach-Object { $_.CommandLine }"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                text=True,
                timeout=5,
                stderr=subprocess.DEVNULL,
            )
            norm_out = out.lower().replace("/", "\\")
            return norm_target.replace("/", "\\") in norm_out
        except (OSError, subprocess.SubprocessError):
            return False
    try:
        out = subprocess.check_output(["ps", "-eo", "args"], text=True, timeout=5)
        return norm_target in out.lower()
    except (OSError, subprocess.SubprocessError):
        return False


def cleanup_stale_singleton_lock(profile_dir: Path) -> list[str]:
    """Safely remove stale Chromium SingletonLock artifacts ONLY when no live process owns `profile_dir`."""
    p = Path(profile_dir)
    if not p.is_dir():
        return []

    existing = [name for name in (*SINGLETON_LOCK_FILES, PID_SIDECAR_FILENAME) if (p / name).exists() or (p / name).is_symlink()]
    if not existing:
        return []

    owner_pid = _extract_pid_from_lock(p)
    if owner_pid is not None and _is_pid_alive(owner_pid):
        return []
    if _is_profile_dir_in_use_by_process(p):
        return []

    removed: list[str] = []
    for name in existing:
        target = p / name
        try:
            target.unlink()
            removed.append(name)
        except OSError:
            continue
    return removed


def read_devtools_active_port(profile_dir: Path) -> Optional[tuple[int, str]]:
    """Read Chrome 144+ `DevToolsActivePort` file (`<port>\\n<ws_path>`) inside `profile_dir`."""
    port_file = Path(profile_dir) / "DevToolsActivePort"
    if not port_file.is_file():
        return None
    try:
        lines = [ln.strip() for ln in port_file.read_text(encoding="utf-8", errors="ignore").splitlines() if ln.strip()]
        if not lines or not lines[0].isdigit():
            return None
        ws_path = lines[1] if len(lines) > 1 else "/devtools/browser"
        return int(lines[0]), ws_path
    except OSError:
        return None


def detect_installed_browsers() -> list[BrowserCandidate]:
    """Detect installed Chromium-family browsers in priority order (Chrome -> Coc Coc -> Edge -> Brave)."""
    found: list[BrowserCandidate] = []
    seen_paths: set[str] = set()

    def _add(name: str, candidate: Optional[str]) -> None:
        if not candidate:
            return
        p = Path(candidate)
        if p.is_file():
            norm = str(p.resolve()).lower()
            if norm not in seen_paths:
                seen_paths.add(norm)
                found.append(BrowserCandidate(name=name, executable=str(p)))

    if os.name == "nt":
        local_app = os.getenv("LOCALAPPDATA", "")
        prog_files = os.getenv("PROGRAMFILES", r"C:\Program Files")
        prog_x86 = os.getenv("PROGRAMFILES(X86)", r"C:\Program Files (x86)")

        win_candidates: list[tuple[str, list[str]]] = [
            (
                "chrome",
                [
                    os.path.join(prog_files, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(prog_x86, r"Google\Chrome\Application\chrome.exe"),
                    os.path.join(local_app, r"Google\Chrome\Application\chrome.exe"),
                ],
            ),
            (
                "coccoc",
                [
                    os.path.join(local_app, r"CocCoc\Browser\Application\browser.exe"),
                    os.path.join(prog_files, r"CocCoc\Browser\Application\browser.exe"),
                    os.path.join(prog_x86, r"CocCoc\Browser\Application\browser.exe"),
                ],
            ),
            (
                "edge",
                [
                    os.path.join(prog_x86, r"Microsoft\Edge\Application\msedge.exe"),
                    os.path.join(prog_files, r"Microsoft\Edge\Application\msedge.exe"),
                    os.path.join(local_app, r"Microsoft\Edge\Application\msedge.exe"),
                ],
            ),
            (
                "brave",
                [
                    os.path.join(prog_files, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                    os.path.join(prog_x86, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                    os.path.join(local_app, r"BraveSoftware\Brave-Browser\Application\brave.exe"),
                ],
            ),
            (
                "vivaldi",
                [
                    os.path.join(local_app, r"Vivaldi\Application\vivaldi.exe"),
                    os.path.join(prog_files, r"Vivaldi\Application\vivaldi.exe"),
                ],
            ),
            (
                "opera",
                [
                    os.path.join(local_app, r"Programs\Opera\opera.exe"),
                    os.path.join(prog_files, r"Opera\opera.exe"),
                ],
            ),
        ]
        for bname, paths in win_candidates:
            for path in paths:
                _add(bname, path)
    elif sys.platform == "darwin":
        mac_candidates: list[tuple[str, str]] = [
            ("chrome", "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"),
            ("coccoc", "/Applications/CocCoc.app/Contents/MacOS/CocCoc"),
            ("edge", "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge"),
            ("brave", "/Applications/Brave Browser.app/Contents/MacOS/Brave Browser"),
            ("vivaldi", "/Applications/Vivaldi.app/Contents/MacOS/Vivaldi"),
            ("chromium", "/Applications/Chromium.app/Contents/MacOS/Chromium"),
        ]
        for bname, path in mac_candidates:
            _add(bname, path)
    else:
        linux_candidates: list[tuple[str, list[str]]] = [
            ("chrome", ["google-chrome", "google-chrome-stable"]),
            ("chromium", ["chromium", "chromium-browser"]),
            ("edge", ["microsoft-edge", "microsoft-edge-stable"]),
            ("brave", ["brave-browser", "brave"]),
            ("vivaldi", ["vivaldi"]),
            ("opera", ["opera"]),
        ]
        for bname, cmds in linux_candidates:
            for cmd in cmds:
                _add(bname, shutil.which(cmd))

    return found


def _fetch_cdp_targets(port: int, timeout: float = 1.5) -> Optional[list[dict[str, Any]]]:
    """Query `http://127.0.0.1:<port>/json/list` and return page target objects, or None if unreachable."""
    try:
        with urlopen_loopback_safe(f"http://127.0.0.1:{port}/json/list", timeout=timeout) as resp:
            if getattr(resp, "status", 200) != 200:
                return None
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
            if not isinstance(data, list):
                return None
            return [item for item in data if isinstance(item, dict) and item.get("type") == "page"]
    except Exception:
        return None


def _probe_cdp_tabs(port: int, timeout: float = 1.5) -> Optional[list[str]]:
    """Query `http://127.0.0.1:<port>/json/list` and return open page URLs, or None if unreachable."""
    # Fast localhost TCP pre-check avoids long Windows 2s connect stalls on closed ports.
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=min(timeout, 0.25)):
            pass
    except OSError:
        return None
    targets = _fetch_cdp_targets(port, timeout=timeout)
    if targets is None:
        return None
    return [str(item.get("url", "")) for item in targets]


def _scan_process_cdp_ports() -> list[int]:
    """Extract `--remote-debugging-port=<N>` from ALL running Chromium-family browser processes."""
    ports: list[int] = []
    if os.name == "nt":
        try:
            proc_filter = " OR ".join(f"name='{p}'" for p in WINDOWS_CHROMIUM_PROCESSES)
            ps_cmd = (
                f"Get-CimInstance Win32_Process -Filter \"{proc_filter}\" "
                "| Where-Object { $_.CommandLine -match 'remote-debugging-port' } "
                "| ForEach-Object { $_.CommandLine }"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_cmd],
                text=True,
                timeout=6,
                stderr=subprocess.DEVNULL,
            )
            for m in re.finditer(r"--remote-debugging-port=(\d+)", out):
                p = int(m.group(1))
                if p not in ports:
                    ports.append(p)
        except (OSError, subprocess.SubprocessError, ValueError):
            return ports
    else:
        try:
            out = subprocess.check_output(["ps", "-eo", "args"], text=True, timeout=5)
            for m in re.finditer(r"--remote-debugging-port=(\d+)", out):
                p = int(m.group(1))
                if p not in ports:
                    ports.append(p)
        except (OSError, subprocess.SubprocessError, ValueError):
            return ports
    return ports


def discover_cdp_endpoints(
    extra_ports: Optional[list[int]] = None,
    timeout: float = 1.5,
) -> list[CDPEndpoint]:
    """Return all live, responsive local Chromium/CocCoc/Edge/Brave CDP endpoints."""
    candidates: list[int] = []
    env_port = os.getenv("CHROME_CDP_PORT") or os.getenv("GPM_CDP_PORT") or os.getenv("TIERFORGE_CDP_PORT")
    if env_port and env_port.isdigit():
        candidates.append(int(env_port))
    active_info = read_devtools_active_port(get_default_profile_dir())
    if active_info is not None and active_info[0] not in candidates:
        candidates.append(active_info[0])
    for p in _scan_process_cdp_ports():
        if p not in candidates:
            candidates.append(p)
    for p in (extra_ports or []) + [9222, 9223, 9224]:
        if p not in candidates:
            candidates.append(p)

    live: list[CDPEndpoint] = []
    if not candidates:
        return live
    max_workers = min(8, len(candidates))
    with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as pool:
        results = list(pool.map(lambda p: (p, _probe_cdp_tabs(p, timeout=timeout)), candidates))
    for p, tabs in results:
        if tabs is not None:
            live.append(CDPEndpoint(port=p, url=f"http://127.0.0.1:{p}", tabs=tabs))
    return live


def launch_managed_browser(
    *,
    service: str = "gemini",
    preferred_browser: Optional[str] = None,
    port: Optional[int] = None,
    profile_dir: Optional[Path] = None,
    start_url: Optional[str] = None,
    headless: bool = False,
    login_mode: bool = False,
    wait_timeout: float = 15.0,
) -> CDPEndpoint:
    """Zero-touch launch of an installed browser using an isolated TierForge worker profile.

    Works on Chrome, Coc Coc, Edge, Brave, Vivaldi, Opera, and Chromium without touching
    the user's personal profile (compliant with Chrome 136-158+ CDP security rules).
    Set `login_mode=True` to launch a clean window with zero automation/CDP flags for one-time sign-in.
    """
    installed = detect_installed_browsers()
    if not installed:
        raise RuntimeError(
            "No supported Chromium browser found (Chrome, Coc Coc, Edge, Brave, Vivaldi, Opera). "
            "Please install one to enable Tier-1 Web AI automation."
        )

    chosen = installed[0]
    if preferred_browser:
        pref = preferred_browser.lower().strip()
        for b in installed:
            if b.name == pref:
                chosen = b
                break

    user_data = Path(profile_dir) if profile_dir else get_default_profile_dir()
    user_data.mkdir(parents=True, exist_ok=True)
    cleanup_stale_singleton_lock(user_data)

    url_to_open = start_url or SERVICE_URL_MAP.get(service.lower().strip(), SERVICE_URL_MAP["gemini"])

    if login_mode:
        cmd = [
            chosen.executable,
            f"--user-data-dir={user_data}",
            "--no-first-run",
            "--no-default-browser-check",
            url_to_open,
        ]
        target_port = 0
    else:
        target_port = port or find_free_port(9222, 9299)
        allowed_origins = f"http://127.0.0.1:{target_port},http://localhost:{target_port}"
        cmd = [
            chosen.executable,
            f"--remote-debugging-port={target_port}",
            f"--user-data-dir={user_data}",
            f"--remote-allow-origins={allowed_origins}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-background-timer-throttling",
            "--disable-renderer-backgrounding",
            "--disable-backgrounding-occluded-windows",
            "--disable-hang-monitor",
        ]
        if headless:
            cmd.append("--headless=new")
        cmd.append(url_to_open)

    popen_kwargs: dict[str, Any] = {
        "stdout": subprocess.DEVNULL,
        "stderr": subprocess.DEVNULL,
    }
    if os.name == "nt":
        popen_kwargs["creationflags"] = (
            getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            | getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        )
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    pid = getattr(proc, "pid", None)
    if isinstance(pid, int) and pid > 0:
        with contextlib.suppress(OSError):
            (user_data / PID_SIDECAR_FILENAME).write_text(str(pid), encoding="utf-8")

    if login_mode:
        return CDPEndpoint(port=0, url="", tabs=[url_to_open], browser=chosen.name)

    deadline = time.monotonic() + max(1.0, wait_timeout)
    while time.monotonic() < deadline:
        tabs = _probe_cdp_tabs(target_port, timeout=1.0)
        if tabs is not None:
            return CDPEndpoint(
                port=target_port,
                url=f"http://127.0.0.1:{target_port}",
                tabs=tabs,
                browser=chosen.name,
            )
        time.sleep(0.4)

    raise RuntimeError(
        f"Launched {chosen.name} on port {target_port}, but CDP did not respond within {wait_timeout:.1f}s."
    )


def build_cdp_dom_eval_script(
    service: str,
    prompt: str,
    *,
    timeout_ms: int = 180_000,
    stable_ms: int = 1600,
) -> str:
    """Build self-contained async JS DOM adapter for CDP `Runtime.evaluate(awaitPromise=True)`."""
    svc_js = json.dumps((service or "gemini").lower().strip())
    prompt_js = json.dumps(prompt)
    timeout_js = int(max(5000, timeout_ms))
    stable_js = int(max(200, stable_ms))

    return f"""(async () => {{
  const service = {svc_js};
  const prompt = {prompt_js};
  const timeoutMs = {timeout_js};
  const stableMs = {stable_js};
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const STOP_SELS = ['button[aria-label*="Stop"]', 'button[aria-label*="Dừng"]', '[data-testid="stop-button"]', '.stop-generating-button'];
  const THINK_SELS = ['.thinking-process', 'model-thoughts', '[data-testid="thought-container"]'];
  const detectAuth = () => {{
    const href = String(location.href || '').toLowerCase();
    const title = String(document.title || '').toLowerCase();
    const head = String((document.body && document.body.innerText) || '').slice(0, 1200).toLowerCase();
    if (href.includes('accounts.google.com') || href.includes('/auth/login') || href.includes('/login')) return 'LOGIN_OR_CAPTCHA_REQUIRED: Login page detected.';
    if (href.includes('challenges.cloudflare.com') || title.includes('just a moment') || head.includes('verify you are human')) return 'LOGIN_OR_CAPTCHA_REQUIRED: CAPTCHA detected.';
    return '';
  }};
  const isVis = (el) => Boolean(el && !el.hidden && el.getAttribute('aria-hidden') !== 'true' && (!el.style || (el.style.display !== 'none' && el.style.visibility !== 'hidden')));
  const isStop = () => STOP_SELS.some((s) => isVis(document.querySelector(s)));
  const isThinking = () => THINK_SELS.some((s) => Array.from(document.querySelectorAll(s)).some((el) => {{
    if (!isVis(el)) return false;
    const b = String(el.getAttribute('aria-busy') || '').toLowerCase();
    const st = String(el.getAttribute('data-state') || '').toLowerCase();
    const cl = String(el.className || '').toLowerCase();
    return b === 'true' || st === 'streaming' || st === 'running' || cl.includes('is-thinking') || cl.includes('streaming');
  }}));
  const cleanText = (node) => {{
    if (!node) return '';
    const c = node.cloneNode(true);
    for (const s of THINK_SELS) c.querySelectorAll(s).forEach((n) => n.remove());
    // UP_150: Strip JSON Tree / code UI buttons ("Copy path", "Copy code") and prefer <pre><code> textContent
    c.querySelectorAll('button, [role="button"], .copy-button, .code-block-decoration').forEach((n) => n.remove());
    const preCodes = c.querySelectorAll('pre code');
    if (preCodes.length === 1) {{
      const codeRaw = String(preCodes[0].textContent || '').trim();
      const wholeRaw = String(c.textContent || '').trim();
      if (codeRaw && wholeRaw.length <= codeRaw.length + 120) return codeRaw;
    }}
    return String(c.innerText || c.textContent || '').trim();
  }};
  const readLatest = () => {{
    const map = {{
      gemini: ['model-response .markdown', 'message-content .markdown', 'model-response'],
      chatgpt: ['[data-message-author-role="assistant"] .markdown', '[data-message-author-role="assistant"]'],
      claude: ['.font-claude-message', '[data-is-streaming]'],
    }};
    for (const s of (map[service] || map.gemini)) {{
      const nodes = document.querySelectorAll(s);
      for (let i = nodes.length - 1; i >= 0; i--) {{
        const t = cleanText(nodes[i]);
        if (t) return t;
      }}
    }}
    return '';
  }};
  const findInput = () => {{
    const map = {{
      gemini: ['div.ql-editor[contenteditable="true"]', 'rich-textarea div[contenteditable="true"]', 'div[role="textbox"][contenteditable="true"]'],
      chatgpt: ['#prompt-textarea', 'div[contenteditable="true"][id*="prompt"]', 'textarea'],
      claude: ['div.ProseMirror[contenteditable="true"]', 'div[contenteditable="true"]'],
    }};
    for (const s of (map[service] || map.gemini)) {{ const el = document.querySelector(s); if (el) return el; }}
    return null;
  }};
  const findSend = () => {{
    const map = {{
      gemini: ['button.send-button', 'button[aria-label*="Send"]', 'button[aria-label*="Gửi"]'],
      chatgpt: ['button[data-testid="send-button"]', 'button[aria-label*="Send"]'],
      claude: ['button[aria-label*="Send"]', 'button[type="submit"]'],
    }};
    for (const s of (map[service] || map.gemini)) {{
      const b = document.querySelector(s);
      if (b && !b.disabled && b.getAttribute('aria-disabled') !== 'true') return b;
    }}
    return null;
  }};
  const inputDeadline = Date.now() + 12000;
  let input = null;
  while (Date.now() < inputDeadline) {{
    const authErr = detectAuth();
    if (authErr) return {{ ok: false, error: authErr }};
    input = findInput();
    if (input) break;
    await sleep(300);
  }}
  if (!input) return {{ ok: false, error: 'Input box not found on ' + service + ' tab.' }};
  const beforeText = readLatest();
  input.focus();
  if (input.tagName === 'TEXTAREA' || input.tagName === 'INPUT') {{
    const proto = input.tagName === 'TEXTAREA' ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
    const setter = Object.getOwnPropertyDescriptor(proto, 'value')?.set;
    if (setter) setter.call(input, prompt); else input.value = prompt;
    input.dispatchEvent(new InputEvent('input', {{ bubbles: true, inputType: 'insertText', data: prompt }}));
  }} else {{
    try {{
      const dt = new DataTransfer();
      dt.setData('text/plain', prompt);
      input.dispatchEvent(new ClipboardEvent('paste', {{ bubbles: true, cancelable: true, clipboardData: dt }}));
    }} catch (_e) {{}}
    if (!String(input.innerText || input.textContent || '').trim()) {{
      input.innerText = prompt;
      input.dispatchEvent(new InputEvent('input', {{ bubbles: true, inputType: 'insertText', data: prompt }}));
    }}
  }}
  let sendBtn = null;
  const sendDeadline = Date.now() + 2500;
  while (Date.now() < sendDeadline) {{ sendBtn = findSend(); if (sendBtn) break; await sleep(150); }}
  if (sendBtn) sendBtn.click(); else input.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'Enter', code: 'Enter', bubbles: true }}));
  const deadline = Date.now() + timeoutMs;
  let lastText = beforeText;
  let stableSince = 0;
  return await new Promise((resolve) => {{
    let done = false;
    let obs = null;
    let iv = null;
    const finish = (r) => {{ if (done) return; done = true; if (obs) obs.disconnect(); if (iv) clearInterval(iv); resolve(r); }};
    const check = () => {{
      const now = Date.now();
      const authErr = detectAuth();
      if (authErr) return finish({{ ok: false, error: authErr }});
      const cur = readLatest();
      if (cur !== lastText) {{ lastText = cur; stableSince = 0; }}
      if (!isStop() && !isThinking() && cur && cur !== beforeText) {{
        if (!stableSince) stableSince = now;
        else if (now - stableSince >= stableMs) return finish({{ ok: true, response_text: cur }});
      }} else {{
        stableSince = 0;
      }}
      if (now >= deadline) finish({{ ok: false, error: 'Timed out waiting for CDP Web AI response.' }});
    }};
    if (typeof MutationObserver !== 'undefined' && document.body) {{
      obs = new MutationObserver(check);
      obs.observe(document.body, {{ childList: true, subtree: true, characterData: true, attributes: true }});
    }}
    iv = setInterval(check, 250);
    check();
  }});
}})()"""


def _cdp_rpc(
    ws: LocalWebSocketConnection,
    req_id: int,
    method: str,
    params: Optional[dict[str, Any]] = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """Send one CDP JSON-RPC command over a pure stdlib WebSocket and wait for its matching response."""
    ws.send_json({"id": req_id, "method": method, "params": params or {}})
    deadline = time.monotonic() + max(0.5, timeout)
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise TimeoutError(f"CDP command {method!r} timed out after {timeout:.1f}s.")
        msg = ws.recv_json(timeout=min(remaining, 5.0))
        if msg is None:
            raise ConnectionError(f"CDP WebSocket closed while waiting for {method!r}.")
        if msg.get("id") == req_id:
            if "error" in msg:
                raise RuntimeError(f"CDP {method} error: {msg['error']}")
            result = msg.get("result")
            return result if isinstance(result, dict) else {"value": result}


_SERVICE_ALLOWED_HOSTS: dict[str, frozenset[str]] = {
    "gemini": frozenset({"gemini.google.com"}),
    "flow": frozenset({"flow.google.com", "labs.google"}),
    "chatgpt": frozenset({"chatgpt.com", "chat.openai.com"}),
    "claude": frozenset({"claude.ai"}),
}


def _url_matches_service(url: str, service: str) -> bool:
    s = (service or "gemini").lower().strip()
    allowed = _SERVICE_ALLOWED_HOSTS.get(s)
    if allowed is None:
        return True
    try:
        parsed = urlparse((url or "").strip())
    except ValueError:
        return False
    if parsed.scheme.lower() not in ("http", "https"):
        return False
    host = (parsed.hostname or "").lower()
    return host in allowed


def run_tier1_cdp(
    prompt: str,
    *,
    service: str = "gemini",
    port: Optional[int] = None,
    profile_dir: Optional[Path] = None,
    timeout_sec: float = 180.0,
    redact_secrets: bool = True,
    auto_launch: bool = False,
    preferred_browser: Optional[str] = None,
) -> str:
    """Execute a Web AI prompt directly over pure stdlib RFC 6455 CDP WebSocket (zero Playwright/Selenium)."""
    outgoing = (prompt or "").strip()
    if not outgoing:
        raise ValueError("Prompt must not be empty.")
    if redact_secrets:
        from core.output_trimmer import redact_secrets_text

        outgoing, _ = redact_secrets_text(outgoing)

    target_port = port
    if target_port is None and profile_dir is not None:
        active = read_devtools_active_port(Path(profile_dir))
        if active is not None:
            target_port = active[0]

    if target_port is None:
        endpoints = discover_cdp_endpoints()
        if endpoints:
            chosen_ep = next((ep for ep in reversed(endpoints) if ep.has_service(service)), endpoints[-1])
            target_port = chosen_ep.port
        elif auto_launch:
            ep = launch_managed_browser(
                service=service,
                preferred_browser=preferred_browser,
                profile_dir=profile_dir,
            )
            target_port = ep.port
        else:
            raise RuntimeError(
                "No live CDP browser port detected on 127.0.0.1. "
                "Start Chrome with --remote-debugging-port or pass port=<port>."
            )

    targets = _fetch_cdp_targets(target_port, timeout=2.5)
    if not targets:
        raise RuntimeError(f"No page targets available on CDP port {target_port}.")

    chosen_target = next(
        (t for t in targets if _url_matches_service(str(t.get("url", "")), service) and t.get("webSocketDebuggerUrl")),
        None,
    )
    if chosen_target is None:
        chosen_target = next((t for t in targets if t.get("webSocketDebuggerUrl")), None)
    if chosen_target is None:
        raise RuntimeError(f"CDP port {target_port} returned no target with webSocketDebuggerUrl.")

    tab_url = str(chosen_target.get("url", ""))
    lower_url = tab_url.lower()
    if any(pat in lower_url for pat in BLOCKED_AUTH_URL_PATTERNS):
        raise RuntimeError(
            "LOGIN_OR_CAPTCHA_REQUIRED: Target browser tab is on a login or CAPTCHA page. Sign in manually first."
        )

    ws_url = str(chosen_target["webSocketDebuggerUrl"])
    js_script = build_cdp_dom_eval_script(service, outgoing, timeout_ms=int(timeout_sec * 1000))

    with LocalWebSocketClient.connect(ws_url, timeout=min(15.0, max(3.0, timeout_sec))) as ws:
        req_id = 1
        if not _url_matches_service(tab_url, service):
            target_url = SERVICE_URL_MAP.get(service.lower().strip(), SERVICE_URL_MAP["gemini"])
            _cdp_rpc(ws, req_id, "Page.enable", {}, timeout=10.0)
            req_id += 1
            _cdp_rpc(ws, req_id, "Page.navigate", {"url": target_url}, timeout=15.0)
            req_id += 1

        eval_res = _cdp_rpc(
            ws,
            req_id,
            "Runtime.evaluate",
            {
                "expression": js_script,
                "awaitPromise": True,
                "returnByValue": True,
            },
            timeout=timeout_sec + 5.0,
        )

    if "exceptionDetails" in eval_res:
        raise RuntimeError(f"CDP Runtime.evaluate exception: {eval_res['exceptionDetails']}")

    remote_obj = eval_res.get("result")
    val = remote_obj.get("value") if isinstance(remote_obj, dict) else eval_res.get("value")
    if isinstance(val, dict):
        if not val.get("ok"):
            raise RuntimeError(str(val.get("error") or "cdp_eval_failed"))
        response_text = str(val.get("response_text") or "")
    elif isinstance(val, str):
        response_text = val
    else:
        raise RuntimeError(f"Unexpected CDP Runtime.evaluate response payload: {val!r}")

    with contextlib.suppress(OSError, ImportError, ValueError):
        from core.extension_bridge import record_bridge_offload

        record_bridge_offload(service, outgoing, response_text)
    return response_text


def resolve_cdp_url(
    preferred_url: Optional[str] = None,
    service: str = "any",
    extra_ports: Optional[list[int]] = None,
    auto_launch: Optional[bool] = None,
    preferred_browser: Optional[str] = None,
) -> str:
    """Resolve the best live CDP URL automatically (with optional zero-touch auto-launch)."""
    if preferred_url and preferred_url.strip().lower() not in ("auto", ""):
        m = re.search(r":(\d+)", preferred_url)
        if m and _probe_cdp_tabs(int(m.group(1))) is not None:
            return preferred_url.rstrip("/")

    endpoints = discover_cdp_endpoints(extra_ports=extra_ports)
    if not endpoints:
        should_launch = (
            auto_launch
            if auto_launch is not None
            else os.getenv("TIERFORGE_AUTO_LAUNCH_BROWSER", "0").strip() in ("1", "true", "yes")
        )
        if should_launch:
            ep = launch_managed_browser(service=service, preferred_browser=preferred_browser)
            return ep.url
        raise RuntimeError(
            "No live Chrome/CocCoc/Edge CDP port detected on 127.0.0.1. "
            "Pass `auto_launch=True`, set `TIERFORGE_AUTO_LAUNCH_BROWSER=1`, "
            "or run `python scripts/browser_bridge.py ensure`."
        )

    if service.lower() in ("flow", "gemini", "chatgpt", "claude"):
        for ep in reversed(endpoints):
            if ep.has_service(service):
                return ep.url

    return endpoints[-1].url


class ThreeTierRouter:
    """Unified 3-Tier execution router: Tier-0 Local Code -> Tier-0.5 Ollama -> Tier-1 Web AI."""

    def __init__(
        self,
        ollama_base_url: Optional[str] = None,
        ollama_model: Optional[str] = None,
        preferred_browser: Optional[str] = None,
    ) -> None:
        self.ollama_base_url = (
            ollama_base_url or os.getenv("OLLAMA_BASE_URL") or "http://127.0.0.1:11434"
        ).rstrip("/")
        if self.ollama_base_url.endswith("/v1"):
            self.ollama_base_url = self.ollama_base_url[:-3]
        self.ollama_model = ollama_model or os.getenv("OLLAMA_MODEL", "qwen2.5:7b")
        self.preferred_browser = preferred_browser or os.getenv("TIERFORGE_BROWSER")

    def run_tier0_local(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        """Tier 0 ($0): Deterministic local Python execution."""
        return fn(*args, **kwargs)

    def check_tier05_ollama(self, timeout: float = 2.0) -> bool:
        """Check whether local Ollama (Tier 0.5, $0) is alive."""
        try:
            with urlopen_loopback_safe(f"{self.ollama_base_url}/api/tags", timeout=timeout) as resp:
                return getattr(resp, "status", 200) == 200
        except Exception:
            return False

    def run_tier05_ollama(
        self,
        prompt: str,
        *,
        system: str = "",
        keep_alive: int = 0,
        timeout: float = 60.0,
    ) -> str:
        """Tier 0.5 ($0): Offline local LLM via Ollama with automatic VRAM release (`keep_alive=0`)."""
        payload: dict[str, Any] = {
            "model": self.ollama_model,
            "prompt": prompt,
            "stream": False,
            "keep_alive": keep_alive,
        }
        if system:
            payload["system"] = system
        req = urllib.request.Request(
            f"{self.ollama_base_url}/api/generate",
            data=json.dumps(payload).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urlopen_loopback_safe(req, timeout=timeout) as resp:
            body = json.loads(resp.read().decode("utf-8"))
            return str(body.get("response", "")).strip()

    def get_tier1_cdp_url(
        self,
        service: str = "gemini",
        *,
        auto_launch: bool = True,
        preferred_browser: Optional[str] = None,
    ) -> str:
        """Tier 1 ($0 Cloud API): Auto-resolve or zero-touch launch local browser CDP URL."""
        return resolve_cdp_url(
            service=service,
            auto_launch=auto_launch,
            preferred_browser=preferred_browser or self.preferred_browser,
        )

    def run_tier1_cdp(
        self,
        prompt: str,
        *,
        service: str = "gemini",
        port: Optional[int] = None,
        profile_dir: Optional[Path] = None,
        timeout_sec: float = 180.0,
        auto_launch: bool = False,
    ) -> str:
        """Tier 1 Layer-2 ($0): Send prompt directly over pure stdlib CDP WebSocket."""
        return run_tier1_cdp(
            prompt,
            service=service,
            port=port,
            profile_dir=profile_dir,
            timeout_sec=timeout_sec,
            auto_launch=auto_launch,
            preferred_browser=self.preferred_browser,
        )

    def run_tier1_extension(
        self,
        prompt: str,
        *,
        service: str = "gemini",
        timeout_sec: float = 180.0,
    ) -> str:
        """Tier 1 Layer-3 ($0): Dispatch prompt to user's open browser via TierForge MV3 Extension."""
        from core.extension_bridge import ExtensionBridgeClient

        client = ExtensionBridgeClient()
        return client.dispatch_prompt(prompt, service=service, timeout_sec=timeout_sec)

    def health_snapshot(self) -> dict[str, Any]:
        """Return live availability of all 3 tiers + Extension Bridge + installed Chromium browsers."""
        eps = discover_cdp_endpoints()
        browsers = detect_installed_browsers()
        ext_ready = False
        ext_browsers: list[str] = []
        try:
            from core.extension_bridge import ExtensionBridgeClient

            ext_h = ExtensionBridgeClient().health(timeout=0.5)
            if ext_h and ext_h.get("ok"):
                ext_ready = int(ext_h.get("connected_count", 0)) > 0
                ext_browsers = [str(b.get("browser", "")) for b in ext_h.get("browsers", [])]
        except (OSError, ValueError, ImportError):
            ext_ready = False
        return {
            "tier0_local": True,
            "tier05_ollama": self.check_tier05_ollama(),
            "tier1_extension_bridge_ready": ext_ready,
            "tier1_extension_browsers": ext_browsers,
            "tier1_cdp_ports": [ep.port for ep in eps],
            "tier1_gemini_ready": ext_ready or any(ep.has_service("gemini") for ep in eps),
            "tier1_flow_ready": any(ep.has_service("flow") for ep in eps),
            "installed_browsers": [b.name for b in browsers],
            "managed_profile_dir": str(get_default_profile_dir()),
        }
