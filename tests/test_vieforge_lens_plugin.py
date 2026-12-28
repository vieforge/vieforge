from __future__ import annotations

import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest

from scripts.mcp_server import (
    PANEL_APP_URI,
    _load_panel_html,
    _resolve_panel_target,
    load_user_plan,
    tool_app_run_benchmark,
    tool_app_set_user_plan,
    tool_open_vieforge_panel,
)


def test_vieforge_lens_plugin_manifest_and_csp_safe_html() -> None:
    plugin_dir = Path(__file__).resolve().parent.parent / "plugins" / "vieforge-lens"
    manifest = json.loads((plugin_dir / "plugin.json").read_text(encoding="utf-8"))
    assert manifest["name"] == "vieforge-lens"
    assert manifest["logo"] == "assets/logo.svg"

    mcp_cfg = json.loads((plugin_dir / "mcp_config.json").read_text(encoding="utf-8"))
    assert "lens" in mcp_cfg["mcpServers"]

    html = _load_panel_html()
    assert PANEL_APP_URI == "ui://vieforge/panel.html"
    assert "VieForge Lens" in html
    assert "innerHTML" not in html
    assert "http://" not in html and "https://" not in html
    assert "--color-background-primary" in html
    assert "select option" in html and "background-color: #0c1324" in html and "background-color: #ffffff" in html
    assert "color-scheme: dark;" in html and "color-scheme: light;" in html
    for label in ("English", "Tiếng Việt", "日本語", "Deutsch", "한국어"):
        assert label in html
    for elem_id in (
        "balanceCard",
        "valBalSpent",
        "valBalSaved",
        "valBalNet",
        "valSessionDelta",
        "quotaSelect",
        "customQuotaInput",
        "winTabs",
        "valRemWith",
        "valRemWithout",
        "valBalDisclaimer",
        "valScopeGuardBadge",
        "valWinMismatch",
        "valRepairHint",
        "machineList",
        "benchResult",
    ):
        assert elem_id in html
    for scope_hint in ("High mode", "chế độ High", "Highモード", "High-Modus", "High 모드"):
        assert scope_hint in html


def test_tool_open_vieforge_panel_returns_structured_telemetry(tmp_path: Path) -> None:
    data = tool_open_vieforge_panel(project_dir=str(tmp_path))
    assert data["panel"] == "vieforge-lens"
    assert data.get("refreshed_at")
    assert "savings" in data and "totals" in data["savings"]
    assert "integrity_audit" in data and data["integrity_audit"]["measurement_scope"] == "vieforge_bridge_and_local_offload_only"
    assert "user_plan" in data and int(data["user_plan"]["quota_tokens"]) >= 10_000
    assert data["user_plan"]["window"] in ("5h", "7d", "30d", "all")
    assert "account_balance" in data
    assert "window_summaries" in data
    for w in ("5h", "7d", "30d", "all"):
        assert w in data["window_summaries"]
        wb = data["window_summaries"][w]
        assert wb["net_tokens"] == wb["saved_tokens"] - wb["spent_tokens"]
        for key in (
            "reduction_pct",
            "multiplier",
            "local_saved_tokens",
            "bridge_saved_tokens",
            "checkpoint_done_items",
            "tier0_qa_runs",
            "bridge_offload_jobs",
        ):
            assert key in wb
    bal = data["account_balance"]
    assert bal["net_tokens"] == bal["saved_tokens"] - bal["spent_tokens"]
    assert "burn_pct" in bal and "shield_ratio" in bal
    assert "preflight" in data and "checks" in data["preflight"]
    assert "machine_usage" in data and "windows" in data["machine_usage"]
    assert data["machine_usage"]["privacy_mode"] == "local_readonly_counts_only"


def test_panel_target_never_falls_into_bare_data_subdir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """When Antigravity spawns mcp_server.py from a non-repo cwd, target must resolve to repo root, not `data/`."""
    unrelated_cwd = tmp_path / "antigravity_host_cwd"
    unrelated_cwd.mkdir()
    monkeypatch.chdir(unrelated_cwd)

    resolved = _resolve_panel_target("")
    assert resolved.name != "data"
    assert (resolved / "core").is_dir() or (resolved / "pyproject.toml").is_file()

    payload = tool_open_vieforge_panel()
    projects = payload["savings"]["per_project"]
    assert projects and projects[0]["project"] != "data"


def test_rolling_window_since_ts_and_user_plan_persistence(tmp_path: Path) -> None:
    import time

    from scripts.savings_report import collect_project_savings

    data_dir = tmp_path / "data"
    data_dir.mkdir(parents=True, exist_ok=True)
    now = time.time()
    (data_dir / "bridge_offload_log.jsonl").write_text(
        json.dumps({"timestamp": now - 10 * 86400, "offloaded_tokens": 5000, "service": "gemini"}) + "\n"
        + json.dumps({"timestamp": now - 600, "offloaded_tokens": 1200, "service": "gemini"}) + "\n",
        encoding="utf-8",
    )
    all_sav = collect_project_savings([tmp_path])
    win_5h = collect_project_savings([tmp_path], since_ts=now - 5 * 3600)
    assert all_sav["totals"]["bridge_offload_tokens"] == 6200
    assert win_5h["totals"]["bridge_offload_tokens"] == 1200

    plan_file = tmp_path / "user_plan.json"
    tool_app_set_user_plan(
        plan_id="custom",
        quota_tokens=1_200_000,
        plan_label="Custom 1.2M",
        window="5h",
        lang="en",
        project_dir=str(tmp_path),
        plan_path=plan_file,
    )
    loaded = load_user_plan(plan_path=plan_file)
    assert loaded["quota_tokens"] == 1_200_000
    assert loaded["window"] == "5h"
    assert loaded["lang"] == "en"
    assert loaded["source"] == "saved"

    # Legacy user_plan.json without `window` infers preset window (`ag_claude_5h` -> `5h`)
    plan_file.write_text(
        json.dumps({"plan_id": "ag_claude_5h", "plan_label": "Antigravity / Claude (5h)", "quota_tokens": 500_000}),
        encoding="utf-8",
    )
    legacy = load_user_plan(plan_path=plan_file)
    assert legacy["window"] == "5h"


def test_tool_app_run_benchmark_includes_elapsed_ms_and_combined_net() -> None:
    payload = tool_app_run_benchmark()
    bm = payload.get("benchmark")
    assert isinstance(bm, dict)
    assert bm["elapsed_ms"] >= 0.0
    assert bm["combined_net"]["net_reduction_pct"] > 80.0
    assert len(bm["workloads"]) >= 3


def test_panel_html_interactive_js_buttons_and_rpc_e2e(tmp_path: Path) -> None:
    """Execute panel.html's actual JavaScript in Node against real MCP payloads to verify buttons & RPC."""
    node = shutil.which("node")
    if not node:
        pytest.skip("Node.js not available for live panel.html JS interaction test")

    html = _load_panel_html()
    m = re.search(r"<script>([\s\S]*?)</script>", html)
    assert m is not None, "Missing <script> block in panel.html"
    script_src = m.group(1)

    init_payload = tool_open_vieforge_panel(project_dir=str(tmp_path))
    init_payload["user_plan"] = {
        "plan_id": "ag_claude_5h",
        "plan_label": "Antigravity / Claude (5h · 500K)",
        "quota_tokens": 500_000,
        "window": "5h",
        "lang": "vi",
        "source": "saved",
    }
    init_payload["window_summaries"]["5h"] = {
        "spent_tokens": 0,
        "saved_tokens": 0,
        "net_tokens": 0,
        "spent_usd": 0.0,
        "saved_usd": 0.0,
        "net_usd": 0.0,
        "cloud_baseline_tokens": 0,
        "burn_pct": 0.0,
        "shield_ratio": 1.0,
        "reduction_pct": 0.0,
        "multiplier": 1.0,
        "local_saved_tokens": 0,
        "bridge_saved_tokens": 0,
        "checkpoint_done_items": 0,
        "tier0_qa_runs": 0,
        "bridge_offload_jobs": 0,
        "llm_cache_hits": 0,
    }
    init_payload["window_summaries"]["7d"] = {
        "spent_tokens": 5_000,
        "saved_tokens": 95_000,
        "net_tokens": 90_000,
        "spent_usd": 0.03,
        "saved_usd": 0.57,
        "net_usd": 0.54,
        "cloud_baseline_tokens": 100_000,
        "burn_pct": 5.0,
        "shield_ratio": 20.0,
        "reduction_pct": 95.0,
        "multiplier": 20.0,
        "local_saved_tokens": 90_000,
        "bridge_saved_tokens": 5_000,
        "checkpoint_done_items": 10,
        "tier0_qa_runs": 12,
        "bridge_offload_jobs": 1,
        "llm_cache_hits": 2,
    }
    init_payload["preflight"]["recommended_local_model"] = {"model": "qwen2.5:7b"}
    init_payload["preflight"]["checks"]["ollama"] = {
        "status": "OK",
        "models_count": 4,
        "models_sample": ["qwen3-coder:30b", "qwen2.5:7b"],
        "context_length": {"configured": 0, "effective_est": 4096, "recommended": 32768, "status": "WARN"},
    }
    init_payload["machine_usage"] = {
        "privacy_mode": "local_readonly_counts_only",
        "detected_agents": ["claude_code"],
        "external_agents_detected": ["claude_code"],
        "scope_mode": "MULTI_AGENT_LOCAL",
        "windows": {
            "5h": {
                "events_count": 2,
                "total_tokens": 12000,
                "estimated_usd": 0.04,
                "cache_hit_ratio_pct": 82.5,
                "cache_saved_usd": 0.03,
                "cache_health": "WARM",
                "per_agent": [{"agent": "claude_code", "total_tokens": 12000}],
            },
            "7d": {
                "events_count": 5,
                "total_tokens": 45000,
                "estimated_usd": 0.25,
                "cache_hit_ratio_pct": 8.0,
                "cache_saved_usd": -0.02,
                "cache_health": "THRASHING",
                "per_agent": [{"agent": "claude_code", "total_tokens": 45000}],
            },
            "all": {
                "events_count": 5,
                "total_tokens": 45000,
                "estimated_usd": 0.25,
                "cache_hit_ratio_pct": 8.0,
                "cache_saved_usd": -0.02,
                "cache_health": "THRASHING",
                "per_agent": [{"agent": "claude_code", "total_tokens": 45000}],
            },
        },
    }
    init_payload["preflight"]["checks"]["gpu"] = {
        "profile": "8GB VRAM",
        "gpus": [{"name": "NVIDIA GeForce RTX 3060 Ti", "free_vram_mb": 6964, "total_vram_mb": 8192}],
    }
    init_payload["repair_health"] = {"memory_incidents": 0, "snapshots_count": 0, "pending_approvals": 0}
    bench_payload = tool_app_run_benchmark()
    bench_payload["user_plan"] = dict(init_payload["user_plan"])

    # Collect every element id declared in panel.html so the lightweight DOM harness matches 1:1
    html_ids = sorted(set(re.findall(r'id="([^"]+)"', html)))
    quota_opts = re.findall(r'<option\s+value="([^"]+)"[^>]*>([^<]+)</option>', html)

    harness = r"""
const vm = require("vm");
const fs = require("fs");
const cfg = JSON.parse(fs.readFileSync(process.argv[2], "utf8"));

function makeClassList() {
  const set = new Set();
  return {
    add: (...c) => c.forEach((x) => set.add(x)),
    remove: (...c) => c.forEach((x) => set.delete(x)),
    toggle: (c, force) => (force === undefined ? (set.has(c) ? set.delete(c) : set.add(c)) : (force ? set.add(c) : set.delete(c))),
    contains: (c) => set.has(c),
    toArray: () => Array.from(set),
  };
}

function makeEl(tag, id) {
  const listeners = {};
  const attrs = {};
  const el = {
    tagName: tag.toUpperCase(),
    id: id || "",
    className: "",
    textContent: "",
    value: "",
    disabled: false,
    selectedIndex: 0,
    options: [],
    children: [],
    style: { _vars: {}, setProperty(k, v) { this._vars[k] = v; } },
    classList: makeClassList(),
    setAttribute(k, v) { attrs[k] = String(v); },
    getAttribute(k) { return attrs[k] || null; },
    append(...nodes) { this.children.push(...nodes); },
    appendChild(n) { this.children.push(n); return n; },
    replaceChildren(...nodes) { this.children = [...nodes]; },
    addEventListener(ev, fn) { (listeners[ev] = listeners[ev] || []).push(fn); },
    dispatch(ev, payload) { (listeners[ev] || []).forEach((fn) => fn(payload || {})); },
    focus() {},
    collectText() {
      return [this.textContent, ...this.children.map((c) => (c.collectText ? c.collectText() : String(c.textContent || "")))].filter(Boolean).join(" | ");
    },
  };
  return el;
}

const byId = new Map();
for (const id of cfg.html_ids) {
  byId.set(id, makeEl("div", id));
}
const winBtns = [];
for (const [id, win] of [["btnWin5h", "5h"], ["btnWin7d", "7d"], ["btnWin30d", "30d"], ["btnWinAll", "all"]]) {
  const b = byId.get(id);
  b.setAttribute("data-win", win);
  winBtns.push(b);
}
const qSel = byId.get("quotaSelect");
qSel.options = cfg.quota_opts.filter(([v]) => v.includes(":")).map(([value, textContent]) => ({ value, textContent }));
const langSel = byId.get("langSelect");
langSel.options = ["en", "vi", "ja", "de", "ko"].map((value) => ({ value, textContent: value }));

const msgListeners = [];
const sentToHost = [];
let activeIntervals = [];
let holdNextRefresh = false;
let heldRefreshDeliver = null;

const sandbox = {
  console,
  Number, String, Boolean, Array, Object, Map, Set, Date, Math, JSON, Promise, Error,
  setTimeout: (fn, ms) => setTimeout(fn, ms),
  clearTimeout: (id) => clearTimeout(id),
  setInterval: (fn, ms) => { activeIntervals.push({ fn, ms }); return activeIntervals.length; },
  clearInterval: () => {},
  localStorage: { getItem() { throw new Error("sandboxed iframe"); }, setItem() { throw new Error("sandboxed iframe"); } },
  document: {
    hidden: false,
    documentElement: makeEl("html"),
    getElementById: (id) => byId.get(id) || null,
    querySelectorAll: (sel) => (sel === ".win-btn" ? winBtns : []),
    createElement: (tag) => makeEl(tag),
  },
  window: {
    addEventListener: (ev, fn) => { if (ev === "message") msgListeners.push(fn); },
    parent: {
      postMessage(msg) {
        sentToHost.push(msg);
        if (msg && msg.method === "ui/initialize") {
          deliver({ jsonrpc: "2.0", id: msg.id, result: { hostContext: { theme: "light", styles: { variables: { "--color-background-primary": "#111111" } } } } });
        } else if (msg && msg.method === "tools/call") {
          const name = msg.params && msg.params.name;
          if (name === "app_run_benchmark") {
            deliver({ jsonrpc: "2.0", id: msg.id, result: { structuredContent: cfg.bench_payload } });
          } else if (name === "app_refresh_panel") {
            const payload = { jsonrpc: "2.0", id: msg.id, result: { structuredContent: cfg.init_payload } };
            if (holdNextRefresh) {
              holdNextRefresh = false;
              heldRefreshDeliver = () => deliver(payload);
            } else {
              deliver(payload);
            }
          } else if (name === "app_set_user_plan") {
            const updated = JSON.parse(JSON.stringify(cfg.init_payload));
            updated.user_plan.window = msg.params.arguments.window || updated.user_plan.window;
            if (msg.params.arguments.lang) updated.user_plan.lang = msg.params.arguments.lang;
            deliver({ jsonrpc: "2.0", id: msg.id, result: { structuredContent: updated } });
          }
        }
      },
    },
  },
};

function deliver(msg) {
  queueMicrotask(() => {
    msgListeners.forEach((fn) => fn({ data: msg, source: sandbox.window.parent }));
  });
}

vm.runInNewContext(cfg.script_src, sandbox);

(async () => {
  await new Promise((r) => setTimeout(r, 20));
  // 1. Verify ping response
  deliver({ jsonrpc: "2.0", id: 999, method: "ping", params: {} });
  // 2. Deliver initial tool-result
  deliver({ jsonrpc: "2.0", method: "ui/notifications/tool-result", params: { structuredContent: cfg.init_payload } });
  await new Promise((r) => setTimeout(r, 20));

  const win5hActiveAfterInit = byId.get("btnWin5h").classList.contains("active");
  const heroPctOn5h = byId.get("valReduction").textContent;
  const mismatchOn5h = byId.get("valWinMismatch").classList.contains("open");
  const healthText = byId.get("healthList").collectText();
  const machineTextOn5h = byId.get("machineList").collectText();
  const scopeBadgeText = byId.get("valScopeGuardBadge").textContent;
  const repairHintOpen = byId.get("valRepairHint").classList.contains("open");

  // 3. Click Benchmark button
  byId.get("btnBench").dispatch("click");
  await new Promise((r) => setTimeout(r, 30));
  const benchOpen = byId.get("benchResult").classList.contains("open");
  const benchText = byId.get("benchResult").collectText();

  // 4. Click Refresh button -> benchmark card must remain visible and statusLine has HH:MM:SS clock
  byId.get("btnRefresh").dispatch("click");
  await new Promise((r) => setTimeout(r, 30));
  const benchStillOpen = byId.get("benchResult").classList.contains("open");
  const statusAfterRefresh = byId.get("statusLine").textContent;

  // 5. Overlap race guard: start a slow silent auto-refresh (with stale 5h window), then click 7d + Bench while it is still in flight
  holdNextRefresh = true;
  activeIntervals[0].fn();
  byId.get("btnWin7d").dispatch("click");
  const heroPctOn7d = byId.get("valReduction").textContent;
  const heroMultOn7d = byId.get("valMult").textContent;
  const mismatchOn7d = byId.get("valWinMismatch").classList.contains("open");
  const sourcesTextOn7d = byId.get("sourceList").collectText();
  const workTotalOn7d = byId.get("valWorkTotal").textContent;
  const machineTextOn7d = byId.get("machineList").collectText();
  byId.get("btnBench").dispatch("click");
  await new Promise((r) => setTimeout(r, 30));
  const buttonsUnlockedWhileSilentPending = !byId.get("btnBench").disabled && !byId.get("btnRefresh").disabled;
  if (heldRefreshDeliver) heldRefreshDeliver();
  await new Promise((r) => setTimeout(r, 30));
  const win7dActiveAfterStaleRefresh = byId.get("btnWin7d").classList.contains("active");

  // 6. Switch language to EN (must persist via app_set_user_plan)
  langSel.value = "en";
  langSel.dispatch("change");
  await new Promise((r) => setTimeout(r, 20));
  const enBenchTitle = byId.get("benchResult").collectText();

  const out = {
    sentMethods: sentToHost.map((m) => m.method || (m.id === 999 ? "ping_reply" : "other")),
    calledTools: sentToHost.filter((m) => m.method === "tools/call").map((m) => ({ name: m.params.name, args: m.params.arguments })),
    hostVarApplied: sandbox.document.documentElement.style._vars["--color-background-primary"],
    themeApplied: sandbox.document.documentElement.getAttribute("data-theme"),
    win5hActiveAfterInit,
    heroPctOn5h,
    mismatchOn5h,
    heroPctOn7d,
    heroMultOn7d,
    mismatchOn7d,
    sourcesTextOn7d,
    workTotalOn7d,
    healthText,
    machineTextOn5h,
    machineTextOn7d,
    scopeBadgeText,
    repairHintOpen,
    benchOpen,
    benchStillOpen,
    benchText,
    statusAfterRefresh,
    buttonsUnlockedWhileSilentPending,
    win7dActiveAfterClick: win7dActiveAfterStaleRefresh,
    enBenchTitle,
    autoRefreshIntervals: activeIntervals.map((x) => x.ms),
  };
  console.log(JSON.stringify(out));
  process.exit(0);
})();
"""
    cfg_path = tmp_path / "panel_e2e_cfg.json"
    cfg_path.write_text(
        json.dumps(
            {
                "script_src": script_src,
                "html_ids": html_ids,
                "quota_opts": quota_opts,
                "init_payload": init_payload,
                "bench_payload": bench_payload,
            },
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    js_path = tmp_path / "run_panel_e2e.js"
    js_path.write_text(harness, encoding="utf-8")

    proc = subprocess.run(
        [node, str(js_path), str(cfg_path)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=15,
        check=False,
    )
    assert proc.returncode == 0, f"panel.html JS test failed:\nSTDOUT: {proc.stdout}\nSTDERR: {proc.stderr}"
    res = json.loads(proc.stdout.strip())

    assert "ui/initialize" in res["sentMethods"]
    assert "ui/notifications/initialized" in res["sentMethods"]
    assert "ping_reply" in res["sentMethods"]
    assert res["hostVarApplied"] == "#111111"
    assert res["themeApplied"] == "light"
    assert res["win5hActiveAfterInit"] is True
    assert res["heroPctOn5h"] == "0.0%"
    assert res["mismatchOn5h"] is False
    assert res["heroPctOn7d"] == "95.0%"
    assert "20.0x" in res["heroMultOn7d"]
    assert res["mismatchOn7d"] is True
    assert "90,000" in res["sourcesTextOn7d"]
    assert "23" in res["workTotalOn7d"]
    assert "qwen2.5:7b" in res["healthText"]
    assert "qwen3-coder:30b" not in res["healthText"]
    assert "RTX 3060 Ti" in res["healthText"]
    assert "6.8/8.0 GB" in res["healthText"]
    assert "32K" in res["healthText"]
    assert res["scopeBadgeText"] == "Scope: MULTI-AGENT"
    assert "82.5% hit" in res["machineTextOn5h"] and "claude_code" in res["machineTextOn5h"]
    assert "Bị phá cache" in res["machineTextOn7d"]
    assert res["repairHintOpen"] is True
    assert res["benchOpen"] is True
    assert res["benchStillOpen"] is True
    cn = bench_payload["benchmark"]["combined_net"]
    assert cn["net_reduction_pct"] >= 94.0
    assert cn["net_multiplier"] >= 16.0
    assert f"{cn['net_reduction_pct']:.1f}%" in res["benchText"]
    assert f"{cn['net_multiplier']:.1f}x" in res["benchText"]
    assert "ms" in res["benchText"]
    assert "100-Document Batch" in res["benchText"]
    assert re.search(r"\d{2}:\d{2}:\d{2}", res["statusAfterRefresh"])
    assert res["buttonsUnlockedWhileSilentPending"] is True
    assert res["win7dActiveAfterClick"] is True
    assert "Speed check passed" in res["enBenchTitle"]
    assert res["autoRefreshIntervals"] == [15000]

    tool_names = [c["name"] for c in res["calledTools"]]
    assert "app_run_benchmark" in tool_names
    assert "app_refresh_panel" in tool_names
    set_plan_calls = [c for c in res["calledTools"] if c["name"] == "app_set_user_plan"]
    assert set_plan_calls and set_plan_calls[-1]["args"].get("window") == "7d"
    assert set_plan_calls[-1]["args"].get("lang") == "en"
