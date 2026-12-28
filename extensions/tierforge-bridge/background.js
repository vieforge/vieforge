// TierForge AI Bridge v2 — Manifest V3 Background Worker
// Works on Chrome, Coc Coc, Edge, Brave, Opera, Vivaldi, and Firefox MV3.
// - Persistent localhost WebSocket (ws://127.0.0.1:<port>/ws) keeps MV3 SW alive 24/7 (Chrome 116+).
// - Session state stored in chrome.storage.session (immune to SW suspension).
// - Instant ACK + async TIERFORGE_JOB_PROGRESS / TIERFORGE_JOB_RESULT (zero 90s port timeouts).
// - Pre-executeScript URL guard catches login/CAPTCHA redirects without extra host_permissions.

const DEFAULT_CONFIG = {
  enabled: true,
  port: 19876,
  token: "",
  pairCode: "",
  isolatedWindow: false,
};

const SERVICE_URLS = {
  gemini: "https://gemini.google.com/app",
  chatgpt: "https://chatgpt.com/",
  claude: "https://claude.ai/",
  flow: "https://labs.google/fx/tools/flow",
};

function matchesAllowedHost(rawUrl, allowedHosts, allowedSuffixes = []) {
  try {
    const text = String(rawUrl || "");
    if (!text || text.includes("\\")) return false;
    const parsed = new URL(text);
    if (parsed.protocol !== "https:" && parsed.protocol !== "http:") return false;
    if (parsed.username || parsed.password) return false;
    const host = parsed.hostname.toLowerCase();
    if (allowedHosts.includes(host)) return true;
    return allowedSuffixes.some((suf) => host.endsWith(suf));
  } catch (_err) {
    return false;
  }
}

const SERVICE_MATCHERS = {
  gemini: (u) => matchesAllowedHost(u, ["gemini.google.com"]),
  chatgpt: (u) => matchesAllowedHost(u, ["chatgpt.com", "chat.openai.com"]),
  claude: (u) => matchesAllowedHost(u, ["claude.ai"]),
  flow: (u) => matchesAllowedHost(u, ["labs.google", "flow.google.com"]),
};

const BLOCKED_AUTH_HOSTS = [
  "accounts.google.com",
  "challenges.cloudflare.com",
];

const JOB_TTL_BUFFER_MS = 15000;

let wsSocket = null;
let wsReconnectAttempt = 0;
let wsReconnectTimer = null;
let jobDispatchLock = false;
let activeJobIdMem = "";
let activeJobStartedAtMem = 0;
let activeJobTabIdMem = null;
let activeJobTimeoutMsMem = 180000;

function getSessionStorage() {
  if (typeof chrome !== "undefined" && chrome.storage && chrome.storage.session) {
    return chrome.storage.session;
  }
  return chrome.storage.local;
}

async function getSessionState() {
  const store = getSessionStorage();
  const data = await store.get([
    "clientId",
    "activeJobId",
    "activeJobStartedAt",
    "activeJobTabId",
    "activeJobTimeoutMs",
    "connected",
  ]);
  return {
    clientId: String(data.clientId || ""),
    activeJobId: String(data.activeJobId || ""),
    activeJobStartedAt: Number(data.activeJobStartedAt || 0),
    activeJobTabId: data.activeJobTabId === undefined ? null : data.activeJobTabId,
    activeJobTimeoutMs: Number(data.activeJobTimeoutMs || 180000),
    connected: Boolean(data.connected),
  };
}

async function setSessionState(patch) {
  const store = getSessionStorage();
  await store.set(patch);
}

async function clearActiveJob(expectedJobId = "") {
  const sess = await getSessionState();
  const currentId = activeJobIdMem || sess.activeJobId;
  if (expectedJobId && currentId && expectedJobId !== currentId) {
    return false;
  }
  jobDispatchLock = false;
  activeJobIdMem = "";
  activeJobStartedAtMem = 0;
  activeJobTabIdMem = null;
  activeJobTimeoutMsMem = 180000;
  await setSessionState({
    activeJobId: "",
    activeJobStartedAt: 0,
    activeJobTabId: null,
    activeJobTimeoutMs: 180000,
  });
  return true;
}

async function releaseIfJobExpired() {
  const sess = await getSessionState();
  const hasMem = Boolean(activeJobIdMem);
  const jobId = hasMem ? activeJobIdMem : sess.activeJobId;
  if (!jobId) {
    jobDispatchLock = false;
    return false;
  }
  const useSess =
    !hasMem ||
    (sess.activeJobId === jobId &&
      sess.activeJobStartedAt > 0 &&
      (!activeJobStartedAtMem || sess.activeJobStartedAt < activeJobStartedAtMem));
  const startedAt = useSess ? sess.activeJobStartedAt : (activeJobStartedAtMem || sess.activeJobStartedAt);
  const timeoutMs = useSess ? (sess.activeJobTimeoutMs || 180000) : (activeJobTimeoutMsMem || sess.activeJobTimeoutMs || 180000);
  if (startedAt > 0 && Date.now() - startedAt > timeoutMs + JOB_TTL_BUFFER_MS) {
    await clearActiveJob(jobId);
    await appendActivity("ai", 0, "TIMEOUT");
    await setBadge("ON", "#16a34a");
    return true;
  }
  return false;
}

function detectBrowserName() {
  const ua = (typeof navigator !== "undefined" && navigator.userAgent) || "";
  if (ua.includes("coc_coc_browser")) return "coccoc";
  if (ua.includes("Edg/")) return "edge";
  if (ua.includes("OPR/")) return "opera";
  if (ua.includes("Firefox/")) return "firefox";
  if (ua.includes("Brave")) return "brave";
  return "chrome";
}

function isBlockedAuthOrCaptchaUrl(rawUrl) {
  const text = String(rawUrl || "").trim();
  if (!text) return false;
  try {
    const parsed = new URL(text);
    const host = parsed.hostname.toLowerCase();
    if (
      BLOCKED_AUTH_HOSTS.some((h) => host === h || host.endsWith("." + h))
    ) {
      return true;
    }
    const p = parsed.pathname.toLowerCase();
    return (
      p === "/login" ||
      p.startsWith("/login/") ||
      p === "/auth/login" ||
      p.startsWith("/auth/login/") ||
      p === "/signin" ||
      p.startsWith("/signin/")
    );
  } catch (_err) {
    const low = text.toLowerCase();
    return (
      low.includes("accounts.google.com") ||
      low.includes("challenges.cloudflare.com") ||
      low.includes("/auth/login")
    );
  }
}

async function getConfig() {
  const stored = await chrome.storage.local.get([
    "enabled",
    "port",
    "token",
    "pairCode",
    "clientId",
    "isolatedWindow",
  ]);
  let cid = String(stored.clientId || "");
  if (!cid) {
    cid = `${detectBrowserName()}_${Math.random().toString(36).slice(2, 10)}`;
    await chrome.storage.local.set({ clientId: cid });
  }
  await setSessionState({ clientId: cid });
  return {
    enabled: stored.enabled !== undefined ? Boolean(stored.enabled) : DEFAULT_CONFIG.enabled,
    port: Number(stored.port || DEFAULT_CONFIG.port),
    token: String(stored.token || ""),
    pairCode: String(stored.pairCode || "").trim(),
    isolatedWindow: Boolean(stored.isolatedWindow || DEFAULT_CONFIG.isolatedWindow),
    clientId: cid,
  };
}

async function listAiTabs() {
  const tabs = await chrome.tabs.query({});
  return tabs
    .map((t) => String(t.url || ""))
    .filter(
      (u) =>
        SERVICE_MATCHERS.gemini(u) ||
        SERVICE_MATCHERS.chatgpt(u) ||
        SERVICE_MATCHERS.claude(u) ||
        SERVICE_MATCHERS.flow(u)
    );
}

async function waitForTabLoad(tabId, timeoutMs = 12000) {
  await new Promise((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      chrome.tabs.onUpdated.removeListener(listener);
      resolve();
    };
    const listener = (updatedId, info) => {
      if (updatedId === tabId && info.status === "complete") {
        finish();
      }
    };
    const timer = setTimeout(finish, timeoutMs);
    chrome.tabs.onUpdated.addListener(listener);
  });
}

async function findOrOpenServiceTab(service, cfg) {
  const matcher = SERVICE_MATCHERS[service] || SERVICE_MATCHERS.gemini;
  const tabs = await chrome.tabs.query({});
  const existing = tabs.find((t) => matcher(String(t.url || "")));
  if (existing && existing.id) {
    try {
      await chrome.tabs.update(existing.id, { active: true });
    } catch (_err) {
      // Ignore if tab cannot be activated
    }
    return existing;
  }

  const url = SERVICE_URLS[service] || SERVICE_URLS.gemini;
  let created = null;
  if (cfg && cfg.isolatedWindow && chrome.windows && chrome.windows.create) {
    const win = await chrome.windows.create({
      url,
      focused: true,
      width: 960,
      height: 780,
    });
    created = win && Array.isArray(win.tabs) && win.tabs[0] ? win.tabs[0] : null;
  }
  if (!created) {
    // Active tab by default prevents Chrome background timer throttling & SSE stream drops.
    created = await chrome.tabs.create({ url, active: true });
  }
  if (created && created.id) {
    await waitForTabLoad(created.id, 12000);
    if (chrome.tabs.get) {
      try {
        return await chrome.tabs.get(created.id);
      } catch (_err) {
        return created;
      }
    }
  }
  return created;
}

async function setBadge(text, color) {
  try {
    await chrome.action.setBadgeText({ text });
    if (color) {
      await chrome.action.setBadgeBackgroundColor({ color });
    }
  } catch (_err) {
    // Ignore on browsers without badge API support
  }
}

async function appendActivity(service, chars, status) {
  const stored = await chrome.storage.local.get(["activityLog"]);
  const log = Array.isArray(stored.activityLog) ? stored.activityLog : [];
  const time = new Date().toTimeString().slice(0, 8);
  log.unshift({ time, service, chars, status });
  await chrome.storage.local.set({ activityLog: log.slice(0, 10) });
}

function sendViaWebSocket(payload) {
  if (wsSocket && wsSocket.readyState === 1) {
    try {
      wsSocket.send(JSON.stringify(payload));
      return true;
    } catch (_err) {
      return false;
    }
  }
  return false;
}

async function postResult(cfg, payload) {
  if (sendViaWebSocket({ type: "result", ...payload })) {
    return true;
  }
  const headers = { "Content-Type": "application/json" };
  if (cfg.token) headers["X-TierForge-Token"] = cfg.token;
  try {
    const resp = await fetch(`http://127.0.0.1:${cfg.port}/extension/result`, {
      method: "POST",
      headers,
      body: JSON.stringify(payload),
    });
    return Boolean(resp && resp.ok);
  } catch (_err) {
    return false;
  }
}

async function postProgress(cfg, jobId, stage = "streaming") {
  const body = { job_id: jobId, client_id: cfg.clientId, stage };
  if (sendViaWebSocket({ type: "progress", ...body })) {
    return;
  }
  const headers = { "Content-Type": "application/json" };
  if (cfg.token) headers["X-TierForge-Token"] = cfg.token;
  try {
    await fetch(`http://127.0.0.1:${cfg.port}/extension/progress`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
  } catch (_err) {
    // Best-effort keepalive
  }
}

async function executeJob(cfg, job) {
  const svc = job.service || "gemini";
  const jobId = String(job.job_id || "");
  const timeoutMs = Number(job.timeout_ms || 180000);
  const promptLen = String(job.prompt || "").length;
  const startedAt = Date.now();
  jobDispatchLock = true;
  activeJobIdMem = jobId;
  activeJobStartedAtMem = startedAt;
  activeJobTabIdMem = null;
  activeJobTimeoutMsMem = timeoutMs;
  await setSessionState({
    activeJobId: jobId,
    activeJobStartedAt: startedAt,
    activeJobTabId: null,
    activeJobTimeoutMs: timeoutMs,
  });
  await chrome.storage.local.set({
    activeJobMeta: { job_id: jobId, service: svc, promptLen },
  });
  await setBadge("RUN", "#ea580c");

  try {
    const tab = await findOrOpenServiceTab(svc, cfg);
    if (tab && tab.id !== undefined && tab.id !== null) {
      activeJobTabIdMem = tab.id;
      await setSessionState({ activeJobTabId: tab.id });
    }
    const liveTab = tab && tab.id && chrome.tabs.get ? await chrome.tabs.get(tab.id).catch(() => tab) : tab;
    const currentUrl = String((liveTab && liveTab.url) || (tab && tab.url) || "");

    // Guard BEFORE chrome.scripting.executeScript so login/CAPTCHA redirects never throw host permission errors.
    if (isBlockedAuthOrCaptchaUrl(currentUrl)) {
      const errMsg =
        "LOGIN_OR_CAPTCHA_REQUIRED: Browser tab redirected to login or human verification. Sign in manually in this tab, then retry.";
      await appendActivity(svc, promptLen, "AUTH");
      await clearActiveJob(jobId);
      await setBadge("ON", "#16a34a");
      await postResult(cfg, {
        job_id: jobId,
        ok: false,
        response_text: "",
        error: errMsg,
      });
      return { ok: false, error: errMsg, executedScript: false };
    }

    await chrome.scripting.executeScript({
      target: { tabId: tab.id },
      files: ["content_bridge.js"],
    });

    // Instant ACK (<50ms) — content_bridge.js sends async TIERFORGE_JOB_PROGRESS & TIERFORGE_JOB_RESULT.
    const ack = await chrome.tabs.sendMessage(tab.id, {
      type: "TIERFORGE_START_JOB",
      job_id: jobId,
      service: svc,
      prompt: job.prompt,
      timeout_ms: timeoutMs,
    });

    if (!ack || !ack.accepted) {
      throw new Error((ack && ack.error) || "content_bridge did not accept job");
    }
    return { ok: true, accepted: true, executedScript: true };
  } catch (err) {
    const errMsg = String(err && err.message ? err.message : err);
    await appendActivity(svc, promptLen, "ERR");
    await clearActiveJob(jobId);
    await setBadge("ON", "#16a34a");
    await postResult(cfg, {
      job_id: jobId,
      ok: false,
      response_text: "",
      error: errMsg,
    });
    return { ok: false, error: errMsg };
  }
}

async function tryAutoPair(port, pairCode = "") {
  try {
    let code = String(pairCode || "").trim();
    if (!code) {
      const stored = await chrome.storage.local.get(["pairCode"]);
      code = String(stored.pairCode || "").trim();
    }
    const headers = { "Content-Type": "application/json" };
    const body = { browser: detectBrowserName() };
    if (code) {
      headers["X-TierForge-Pair-Code"] = code;
      body.pair_code = code;
    }
    const resp = await fetch(`http://127.0.0.1:${port}/extension/pair`, {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    if (!resp.ok) return "";
    const data = await resp.json();
    if (data && data.ok && typeof data.token === "string") {
      await chrome.storage.local.set({ token: data.token, autoPaired: true });
      return data.token;
    }
  } catch (_err) {
    // Bridge offline; will retry automatically
  }
  return "";
}

function scheduleWsReconnect() {
  if (wsReconnectTimer) return;
  const delayMs = Math.min(30000, 1000 * Math.pow(2, Math.min(wsReconnectAttempt, 5)));
  wsReconnectAttempt += 1;
  wsReconnectTimer = setTimeout(() => {
    wsReconnectTimer = null;
    connectWebSocket();
  }, delayMs);
}

async function connectWebSocket() {
  if (typeof WebSocket === "undefined") return false;
  const cfg = await getConfig();
  if (!cfg.enabled) {
    if (wsSocket) {
      try {
        wsSocket.close();
      } catch (_err) {
        // ignore
      }
      wsSocket = null;
    }
    await setSessionState({ connected: false });
    await setBadge("OFF", "#475569");
    await chrome.storage.local.set({ lastStatus: "Paused by user", lastConnected: false });
    return false;
  }

  if (wsSocket && (wsSocket.readyState === 0 || wsSocket.readyState === 1)) {
    return true;
  }

  let activeToken = cfg.token;
  if (!activeToken) {
    activeToken = await tryAutoPair(cfg.port, cfg.pairCode);
    cfg.token = activeToken;
  }

  const tokenQuery = activeToken ? `?token=${encodeURIComponent(activeToken)}` : "";
  const url = `ws://127.0.0.1:${cfg.port}/ws${tokenQuery}`;

  try {
    const sock = new WebSocket(url);
    wsSocket = sock;

    sock.onopen = async () => {
      wsReconnectAttempt = 0;
      const tabs = await listAiTabs();
      sock.send(
        JSON.stringify({
          type: "hello",
          token: activeToken,
          client_id: cfg.clientId,
          browser: detectBrowserName(),
          tabs,
        })
      );
      await setSessionState({ connected: true });
      await setBadge("ON", "#16a34a");
      await chrome.storage.local.set({
        lastStatus: "Connected (WebSocket ✓)",
        lastConnected: true,
        lastHeartbeatAt: Date.now(),
      });
    };

    sock.onmessage = async (event) => {
      let msg = null;
      try {
        msg = JSON.parse(String(event.data || ""));
      } catch (_err) {
        return;
      }
      if (!msg || typeof msg !== "object") return;
      if (msg.type === "job" && msg.job) {
        // Synchronous in-memory lock BEFORE any await prevents concurrent dual-job dispatch races.
        if (jobDispatchLock) {
          return;
        }
        const incomingJobId = String(msg.job.job_id || "");
        jobDispatchLock = true;
        let claimedJob = false;
        try {
          const curCfg = await getConfig();
          await releaseIfJobExpired();
          const sess = await getSessionState();
          if (sess.activeJobId && sess.activeJobId !== incomingJobId) {
            // Restore full persisted session state without ever refreshing a live or old job's TTL.
            activeJobIdMem = sess.activeJobId;
            activeJobStartedAtMem = sess.activeJobStartedAt;
            activeJobTabIdMem = sess.activeJobTabId;
            activeJobTimeoutMsMem = sess.activeJobTimeoutMs || 180000;
            jobDispatchLock = false;
            return;
          }
          claimedJob = true;
          await executeJob(curCfg, msg.job);
        } catch (_err) {
          if (claimedJob) {
            await clearActiveJob(incomingJobId);
          } else {
            jobDispatchLock = false;
          }
        }
      } else if (msg.type === "error" && msg.error === "unauthorized") {
        await tryAutoPair(cfg.port, cfg.pairCode);
      }
    };

    sock.onclose = async () => {
      if (wsSocket === sock) wsSocket = null;
      await setSessionState({ connected: false });
      await setBadge("", "#475569");
      await chrome.storage.local.set({
        lastStatus: "Reconnecting local WebSocket...",
        lastConnected: false,
      });
      scheduleWsReconnect();
    };

    sock.onerror = () => {
      try {
        sock.close();
      } catch (_err) {
        // ignore
      }
    };
    return true;
  } catch (_err) {
    scheduleWsReconnect();
    return false;
  }
}

async function heartbeatTick() {
  const cfg = await getConfig();
  if (!cfg.enabled) {
    await setSessionState({ connected: false });
    await setBadge("OFF", "#475569");
    await chrome.storage.local.set({ lastStatus: "Paused by user", lastConnected: false });
    return;
  }

  // Always expire stuck jobs first — including while WebSocket is open (readyState === 1).
  await releaseIfJobExpired();

  // Primary path: keep WebSocket alive & refresh tab list
  if (wsSocket && wsSocket.readyState === 1) {
    const tabs = await listAiTabs();
    sendViaWebSocket({
      type: "heartbeat",
      client_id: cfg.clientId,
      browser: detectBrowserName(),
      tabs,
    });
    return;
  }

  await connectWebSocket();
  if (wsSocket && wsSocket.readyState === 1) {
    return;
  }

  // HTTP fallback when WebSocket is temporarily unavailable
  const sess = await getSessionState();
  if (jobDispatchLock || sess.activeJobId) return;

  try {
    let activeToken = cfg.token;
    if (!activeToken) {
      activeToken = await tryAutoPair(cfg.port, cfg.pairCode);
    }

    const tabs = await listAiTabs();
    const buildHeaders = (tok) => {
      const h = { "Content-Type": "application/json" };
      if (tok) h["X-TierForge-Token"] = tok;
      return h;
    };

    let resp = await fetch(`http://127.0.0.1:${cfg.port}/extension/heartbeat`, {
      method: "POST",
      headers: buildHeaders(activeToken),
      body: JSON.stringify({
        client_id: cfg.clientId,
        browser: detectBrowserName(),
        tabs,
      }),
    });

    if (resp.status === 401) {
      const freshToken = await tryAutoPair(cfg.port, cfg.pairCode);
      if (freshToken) {
        activeToken = freshToken;
        cfg.token = freshToken;
        resp = await fetch(`http://127.0.0.1:${cfg.port}/extension/heartbeat`, {
          method: "POST",
          headers: buildHeaders(activeToken),
          body: JSON.stringify({
            client_id: cfg.clientId,
            browser: detectBrowserName(),
            tabs,
          }),
        });
      }
    }

    if (!resp.ok) {
      await setBadge("ERR", "#dc2626");
      await chrome.storage.local.set({ lastStatus: `HTTP ${resp.status}`, lastConnected: false });
      return;
    }
    const data = await resp.json();
    await setSessionState({ connected: true });
    await setBadge("ON", "#16a34a");
    await chrome.storage.local.set({
      lastStatus: "Connected (HTTP Fallback ✓)",
      lastConnected: true,
      lastHeartbeatAt: Date.now(),
    });
    if (data && data.job) {
      if (jobDispatchLock) return;
      cfg.token = activeToken;
      await executeJob(cfg, data.job);
    }
  } catch (_err) {
    await setSessionState({ connected: false });
    await setBadge("", "#475569");
    await chrome.storage.local.set({
      lastStatus: "Offline (Waiting for local bridge...)",
      lastConnected: false,
    });
  }
}

function ensurePollAlarm() {
  try {
    chrome.alarms.create("tierforge_poll", { periodInMinutes: 0.5 });
  } catch (_err) {
    // Ignore if alarms API unavailable
  }
}

if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onInstalled) {
  chrome.runtime.onInstalled.addListener(() => {
    ensurePollAlarm();
    connectWebSocket();
  });
}

if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onStartup) {
  chrome.runtime.onStartup.addListener(() => {
    ensurePollAlarm();
    connectWebSocket();
  });
}

if (typeof chrome !== "undefined" && chrome.alarms && chrome.alarms.onAlarm) {
  chrome.alarms.onAlarm.addListener((alarm) => {
    if (alarm.name === "tierforge_poll") {
      heartbeatTick();
    }
  });
}

async function handleTabRemoved(removedTabId) {
  const sess = await getSessionState();
  const activeId = activeJobIdMem || sess.activeJobId;
  const activeTabId = activeJobTabIdMem !== null ? activeJobTabIdMem : sess.activeJobTabId;
  if (!activeId || activeTabId === null || activeTabId !== removedTabId) {
    return false;
  }
  const cfg = await getConfig();
  await appendActivity("ai", 0, "CLOSED");
  await clearActiveJob(activeId);
  await setBadge("ON", "#16a34a");
  await postResult(cfg, {
    job_id: activeId,
    ok: false,
    response_text: "",
    error: "TAB_CLOSED_BEFORE_RESULT: The AI browser tab was closed before returning a response.",
  });
  return true;
}

if (typeof chrome !== "undefined" && chrome.tabs && chrome.tabs.onRemoved) {
  chrome.tabs.onRemoved.addListener((tabId) => {
    handleTabRemoved(tabId);
  });
}

if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
  chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
    if (!msg || typeof msg !== "object") return false;

    if (msg.type === "TIERFORGE_PING_NOW") {
      heartbeatTick().then(() => sendResponse({ ok: true }));
      return true;
    }

    if (msg.type === "TIERFORGE_JOB_PROGRESS") {
      getConfig().then((cfg) => postProgress(cfg, String(msg.job_id || ""), String(msg.stage || "streaming")));
      sendResponse({ ok: true });
      return false;
    }

    if (msg.type === "TIERFORGE_JOB_RESULT") {
      (async () => {
        const cfg = await getConfig();
        const sess = await getSessionState();
        const stored = await chrome.storage.local.get(["activeJobMeta"]);
        const meta = stored.activeJobMeta || {};
        const incomingId = String(msg.job_id || "");
        const activeId = activeJobIdMem || sess.activeJobId || String(meta.job_id || "");
        const ok = Boolean(msg.ok);
        if (!activeId || incomingId === activeId) {
          await appendActivity(meta.service || "ai", meta.promptLen || 0, ok ? "OK" : "ERR");
          await clearActiveJob(activeId);
          await setBadge("ON", "#16a34a");
        }
        await postResult(cfg, {
          job_id: incomingId || String(meta.job_id || ""),
          ok,
          response_text: String(msg.response_text || ""),
          error: String(msg.error || ""),
        });
        sendResponse({ ok: true });
      })();
      return true;
    }

    return false;
  });
}

if (typeof globalThis !== "undefined") {
  globalThis.__TIERFORGE_BG_TEST__ = {
    isBlockedAuthOrCaptchaUrl,
    executeJob,
    findOrOpenServiceTab,
    connectWebSocket,
    heartbeatTick,
    postResult,
    handleTabRemoved,
    releaseIfJobExpired,
    clearActiveJob,
    getLockState: () => ({
      jobDispatchLock,
      activeJobIdMem,
      activeJobTabIdMem,
      activeJobStartedAtMem,
      activeJobTimeoutMsMem,
    }),
  };
}

if (typeof chrome !== "undefined" && chrome.alarms && !globalThis.__TIERFORGE_TEST_MODE__) {
  ensurePollAlarm();
  connectWebSocket();
}
