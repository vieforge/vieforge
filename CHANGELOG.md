# Changelog

All notable changes to this project will be documented in this file.

## [0.9.7] - 2026-12-30

### Security & Hardening
- **Linear-Time `O(n)` `posixpath.normpath` `rm` Guard & Hardened `shutil.rmtree` / `rd` Protection (`core/policy_guard.py`, `scripts/hook_install.py`):**
  - Replaced regex-heavy `rm` parsing with a linear-time tokenizer (`_shell_tokens_linear`) and `posixpath.normpath` target normalizer (`_is_dangerous_rm_target`), closing `/**`, `/./etc`, `/./`, `/.`, `/.*`, `/home/.`, `~/.`, `$HOME/.`, `""/`, and escaped-space traversal evasions while eliminating quadratic backtracking latency (`6,000` slashes checked in `< 5 ms`).
  - Hardened Python `shutil.rmtree(...)` and Windows `rd`/`rmdir /s /q` root-wipe checks identically across `PolicyGuard` and isolated standalone `python -I -S` hooks (`HOOK_SCRIPT_BODY`).
  - Verified full parity across all `44/44` dangerous shell cases and `21/21` safe subpath deletes (`0` false positives).

### Website, CI & Public Hygiene
- **macOS CI Queue Stability & Pricing Layout Refresh (`.github/workflows/ci.yml`, `website/index.html`, `website/content/i18n_extra.json`):**
  - Prevented macOS CI queue starvation, removed legacy personal QR asset from the public site, and refreshed `vieforge.dev` pricing layout, design tokens, and localization strings.
  - Updated `server.json`, `core/sbom_exporter.py`, `plugins/vieforge-lens/ui/panel.html`, `website/index.html`, and `uv.lock` to `0.9.7`.

## [0.9.6] - 2026-12-29

### Security & Hardening
- **Closed `rm -rf` Root-Wipe, Traversal & Home-Dir Evasions (`core/policy_guard.py`, `scripts/hook_install.py`):**
  - Tightened both `PolicyGuard` and standalone `HOOK_SCRIPT_BODY` identically to block repeated-slash roots (`rm -rf //`, `///`), path traversal (`rm -rf /tmp/../etc`, `/tmp/../../`, `/../etc`, `$HOME/..`, `~/..`), bare top-level roots (`/home`, `/var`, `/opt` including trailing `/` or `/*`), command-substitution wrappers (`$(rm -rf /)`, `` `rm -rf /` ``), home wipes (`$HOME`, `${HOME}`, `~`, `~/*`), and backslash-escaped roots (`\/`, `\\/`).
  - Preserved safe subpath deletes (`rm -rf /tmp/my-build`, `rm -rf /var/tmp/cache`, `rm -rf /home/dev/project/dist`, `rm -rf ~/my-temp-build`).

### Fixed & Improved
- **Windows SQLite Handle Release, Accurate `actual_cost_usd` & Overlap Deduplication (`scripts/savings_report.py`):**
  - Wrapped SQLite reads in `contextlib.closing(sqlite3.connect(..., uri=True))` with `?mode=ro` so Windows file handles are released immediately after `collect_project_savings()`, eliminating `[WinError 32]` during long-running MCP sessions.
  - Read `StateDB`'s canonical `actual_cost_usd` column (with `cost_usd` fallback for legacy DBs) instead of ignoring recorded batch spend.
  - Added path-resolved deduplication sets (`seen_dbs`, `seen_audit_logs`, `seen_trace_logs`) alongside `seen_bridge_logs` so overlapping scan roots `[repo, repo/.vieforge]` never double-count items, QA runs, or cache hits.
- **Legacy Windows Console (`cp1252`) Safety & CLI Aliases (`scripts/savings_report.py`, `scripts/savings_receipt_30s.py`, `scripts/hook_install.py`, `scripts/install_skill.py`, `scripts/sbom_cli.py`):**
  - Replaced Unicode em/en dashes with ASCII `-` in terminal reports/receipts, called `ensure_utf8_stdio()` on CLI entrypoints, resolved `.vieforge` parent directory names accurately, and added `--project` / `--custom-dir` / `--output` ergonomics.
  - Split `--project` (installs into the IDE-specific skill directory such as `<project>/.claude/skills/three-tier-orchestrator`) from `--custom-dir` in `scripts/install_skill.py`, and fixed `--target all --project` to report real detected IDE target labels instead of `[all]`.
- **Public Changelog Hygiene, i18n Completeness & MCP Registry Manifests (`CHANGELOG.md`, `core/cdp_bridge.py`, `extensions/tierforge-bridge/content_bridge.js`, `website/index.html`, `website/content/i18n_extra.json`, `server.json`, `glama.json`):**
  - Removed internal tracking identifier references across public repo files, added `ja`/`de`/`ko` translations for Open-Core CTA and audit modal strings, aligned the audit request modal title with the active 48h `Proof-of-Control` pilot audit workflow (while Polar.sh handles Founding/Team checkout directly), and added `server.json` + `glama.json` registry manifests.

## [0.9.5] - 2026-12-28

### Multi-IDE First-Time User Experience, Hook Parity & Clean Packaging
- **Hardened Project Hooks Parity & Subpath Fix (`core/policy_guard.py`, `scripts/hook_install.py`):**
  - Removed overly broad literal `"rm -rf /"` token from `DANGEROUS_COMMAND_TOKENS` (relying on the exact root-wipe regex) so valid subpath deletes like `rm -rf /tmp/my-build` are no longer falsely blocked while root wipes (`rm -rf /`, `rm -rf "/"`, `rm -rf/`) remain blocked.
  - Embedded full `PolicyGuard` v0.9.4 parity rules directly into standalone `HOOK_SCRIPT_BODY` so Claude Code (`PreToolUse`, `rc=2`) and Cursor (`beforeShellExecution`, `permission: deny`) hooks block all 17+ shell evasion variants identically even when executed isolated (`python -I`, `uv tool`, `pipx`) outside the repository.
- **VS Code / GitHub Copilot Target & Commander.js-Safe `claude mcp add` (`scripts/install_skill.py`, `scripts/quick_setup.py`):**
  - Added `--target vscode` (and aliases `copilot` / `github-copilot`) to `vieforge install-skill` so VS Code users never hit `invalid choice: 'vscode'`.
  - Fixed `build_claude_cli_command()` argument order to place `tierforge-worker` **before** variadic `-e` flags (`claude mcp add tierforge-worker -e ... -- ...`) and included all 6 env vars (`PYTHONUTF8`, `PYTHONIOENCODING`, `TIERFORGE_LLM_BASE_URL`, `TIERFORGE_LLM_MODEL`, `TIERFORGE_OLLAMA_KEEP_ALIVE`, `TIERFORGE_STATE_DB`) matching the JSON/TOML configs.
  - Updated `vieforge setup` to write `vscode_mcp.generated.json` alongside `mcp_config.generated.json` and `codex_mcp.generated.toml`, and print the 1-line `claude mcp add` command directly.
- **Native Claude Code Entrypoint (`CLAUDE.md`):** Added root `CLAUDE.md` importing `@AGENTS.md` so Claude Code loads the exact 15-line repository rules automatically upon clone.
- **Environment-Matched `[mcp]` Guidance, Clean sdist & Unified `VieForge` Branding (`scripts/quick_setup.py`, `scripts/preflight_check.py`, `scripts/mcp_server.py`, `.gitignore`, `pyproject.toml`, `README.md`, `README.vi.md`, `AGENT_INSTALL.md`):**
  - Replaced single-quoted `'mcp>=1.2.0'` hints with environment-matched double-quoted commands (`uv tool install --force "vieforge[mcp]"`, `pipx inject vieforge mcp`, or `pip install -U "vieforge[mcp]"` inside a virtualenv) so `uv tool`/`pipx` users never install `mcp` into the wrong Python environment.
  - Added `.hypothesis/` to `.gitignore` and explicit `[tool.hatch.build.targets.sdist]` exclusions so source distributions remain clean and compact with zero test-cache artifacts.
  - Standardized CLI `--help`/setup/doctor descriptions and README prose to `VieForge`.

## [0.9.4] - 2026-12-28

### Security & Hardening
- **Strict Body & WebSocket Auth Deadlines (`core/extension_bridge.py`, `core/ws_local.py`):**
  - Enforced a hard monotonic read deadline on request bodies *under* `MAX_BODY_BYTES` returning `HTTP 408 request_body_timeout`, closing slow-trickle sockets deterministically.
  - Validated `timeout_sec` on `POST /dispatch` as a finite numeric value (`HTTP 400` on strings, booleans, `NaN`, or `Infinity`).
  - Added atomic partial-frame deadline checks on unauthenticated `/ws` connections (`read_frame(..., deadline=...)`) and enforced `ws_auth_timeout_sec` so slow-trickle partial RFC 6455 frames cannot hold worker threads open.
  - Checked `Host` header validity before draining oversized request bodies (`HTTP 403 forbidden_host_header` immediately) and prevented late job completion callbacks from overwriting timed-out/failed jobs or logging phantom offload savings.
- **One-Time Pairing Code & Strict Extension Origin CORS (`core/extension_bridge.py`, `scripts/extension_bridge_server.py`, `extensions/tierforge-bridge/`):**
  - Required a valid one-time `X-TierForge-Pair-Code` / `pair_code` (displayed on local `/setup` and printed by `extension_bridge_server.py`, with UI input in `popup.html`/`popup.js`) on `POST /extension/pair`, returning `HTTP 403` with zero token leakage when missing or invalid.
  - Enforced strict extension origin validation (`_is_valid_extension_origin`) and restricted `Access-Control-Allow-Origin` headers strictly to paired origins only (never reflecting unpaired origins on `/health`).
- **Expanded Child Env Secret Scrubbing & Linear-Time Redaction (`core/subprocess_runner.py`, `core/_trimmers/rules.py`):**
  - Hardened `sanitize_child_env()` to strip common secret key families and suffixes (`AWS_SECRET_ACCESS_KEY`, `*_TOKEN`, `*_PAT`, `*_SECRET*`, `*_PASS*`, `*_PWD`, `*_DSN`, `*_CREDENTIAL*`, `SLACK_WEBHOOK_URL`, `AUTHORIZATION`, `API_KEYS`, `DATABASE_URL`, `STRIPE_SK_LIVE`) unless explicitly overridden.
  - Eliminated catastrophic regex backtracking (`O(2^n)` ReDoS on unclosed backslash runs) in JSON secret scrubbing (`< 5 ms` on 50 consecutive backslashes).
  - Expanded redaction coverage for AWS STS (`ASIA...`), Hugging Face (`hf_`), GitLab (`glpat-`), HTTP `Authorization: Basic`, `X-API-Key` headers, nested quotes, URL passwords containing multiple `@` characters, and `ftp`/`sftp`/`ssh`/`mssql` credential URLs.
- **Hardened Shell Policy & Sandbox Escape Defenses (`core/policy_guard.py`, `core/subprocess_runner.py`):**
  - Blocked quoted root deletes (`rm -rf "/"`, `rm -r -f "/*"`), attached `rm -rf/`, piped interpreter evasion chains (`tee ... | sh`, `cat | bash`, `sudo --user root sh`, `xargs sh`, `command sh`, `busybox sh`, `/usr/bin/env -S`, `cmd`, quoted `powershell.exe`), PowerShell `/enc`, process substitution (`bash <(curl ...)`), and `sh -c "$(curl ...)"` while preserving safe inspection pipelines.
  - Blocked symlink escapes (including innocent filenames inside sandbox and non-existent targets beneath symlinked directories), long single-dash path flags (`-isystem/etc/passwd`, `-file/etc/passwd`), attached short flags (`-oinnocent_link.txt`, `-Ilink_dir`), and comma/semicolon composite arguments mixing URLs, `file://`, or escape paths.
  - Added Windows `taskkill` process-tree fallback if Win32 Job Object assignment fails.
- **MV3 Extension Deadlock Recovery & Panel Origin Check (`extensions/tierforge-bridge/background.js`, `extensions/tierforge-bridge/content_bridge.js`, `plugins/vieforge-lens/ui/panel.html`):**
  - Serialized WebSocket job dispatch with a lock, ignored stale mismatched `TIERFORGE_JOB_RESULT` messages, released locks immediately on tab close (`TAB_CLOSED_BEFORE_RESULT`), swallowed offline HTTP fallback errors cleanly, preserved expired/live job TTL across MV3 cold wake-ups, and triggered expiry checks on WebSocket heartbeats.
  - Switched login-page detection to parsed hostname/pathname matching (avoiding false blocks on chat URLs containing `login`), added Flow selector support, updated `SECURITY.md` to reflect all 6 AI web app origins, and enforced `if (ev.source !== window.parent) return;` in VieForge Lens.

### Fixed & Improved
- **Atomic JSONL Log Rotation (`core/paths.py`):** Replaced truncate-in-place rotation with `os.replace()` staging to prevent losing concurrently appended log lines during `vieforge doctor --fix`.
- **Accurate SBOM Runtime Dep Reporting (`core/sbom_exporter.py`):** Reported declared runtime dependencies accurately for external projects alongside atomic CycloneDX 1.6 writes via `atomic_write_json()`.
- **Strict Pytest Summary Parsing (`core/step_auditor.py`):** Parsed pass/fail counts strictly from pytest's final summary line to avoid stdout false positives.

### Testing
- **v0.9.4 Security Hardening Regression Suites (`tests/test_security_hardening_v094_a.py`, `tests/test_security_hardening_v094_b.py`):** Added end-to-end socket, Node.js MV3 worker, ReDoS timing, symlink/composite sandbox, pairing-code, policy evasion, SBOM, and atomic rotation regressions (`230+` tests green).

## [0.9.3] - 2026-12-27

### Security & Hardening
- **JS/Python URL Hostname Parity (`extensions/tierforge-bridge/background.js`):** Rejected raw backslashes (`\`) and URL `username`/`password` userinfo before WHATWG `new URL()` normalization so `https://gemini.google.com\@evil.example/app` returns `false` identically in both JS and Python (`23/23`).
- **Hard-Capped Slow-Trickle Body Drain (`core/extension_bridge.py`):** Replaced buffered `rfile.read()` with single-recv `read1()` under a hard `0.5s` monotonic wall-clock deadline (`deadline = time.monotonic() + 0.5`), cutting `1 byte / 0.12s` oversized slow-trickle payloads deterministically with `HTTP 413 Payload Too Large` in `< 0.6s`.
- **Complete Secret Redaction Edge Coverage (`core/_trimmers/rules.py`):** Extended scrubbers to redact bare JSON `"token"` keys (`{"token": "..."}`), `MY_TOKEN=` env assignments, single-quoted Python dicts (`{'api_key': '...'}`), and username-less Redis/AMQP URLs (`redis://:pass@localhost:6379/0`, `rediss://`, `amqps://`) without false positives on benign counters.
- **Hardened Sandbox Argument Normalization (`core/subprocess_runner.py`):** Repeatedly stripped leading `@` response-file prefixes (`@@../escape.txt`), stripped `@` after attached short flags (`-o@../escape.txt`), parsed non-flag `key=val` assignments (`input=@../escape.txt`, `if=/etc/passwd`), and checked backslash-normalized forms on POSIX (`..\outside.py`, `\etc\passwd`).
- **Hardened Shell Pipe & PowerShell Root Wipe Guards (`core/policy_guard.py`):** Blocked `curl`/`wget` piped into `sudo`/`env`/absolute paths and interpreters (`| sudo sh`, `| /bin/sh`, `| python3`), Windows `rd /s /q C:/` with forward slash, and PowerShell `Remove-Item -Recurse -Force C:\` (order-independent flags).
- **Extension Manifest Origin Parity (`extensions/tierforge-bridge/manifest.json`):** Added `https://chat.openai.com/*` and `https://flow.google.com/*` to `host_permissions` to match `background.js` and `cdp_bridge.py`.

### Testing
- **v0.9.3 Edge-Hardening Regression Suite & Faster Parallel Step Auditor (`tests/test_adversarial_2000_suite.py`, `core/step_auditor.py`):** Added live `1 byte / 0.12s` slow-trickle TCP verification, concurrent 10-worker Slowloris HTTP fuzzing, JS/manifest contract checks, and LPT size-balanced 12-worker sharding overlapping static audits with pytest (`auto_qa_gate` `< 7s`).

## [0.9.2] - 2026-12-25

### Security & Hardening
- **Anti-Slowloris HTTP Daemon & Socket Timeouts (`core/extension_bridge.py`):** Added `10s` per-connection socket timeouts, bounded `0.25s` oversized body drain returning `HTTP 413 Payload Too Large` immediately on spoofed `Content-Length` headers, silent disconnect handling (`ConnectionAbortedError`/`BrokenPipeError`), and `X-Content-Type-Options: nosniff` + `Referrer-Policy: no-referrer` headers.
- **Strict Hostname Matching for Browser Bridge (`core/cdp_bridge.py`, `extensions/tierforge-bridge/background.js`):** Replaced substring URL checks with strict parsed `hostname` matching (`urlparse` / `new URL`), blocking spoofed subdomains (`gemini.google.com.evil.example`), query redirects (`?next=https://gemini.google.com`), and login pages (`accounts.google.com/...?continue=...`).
- **Expanded Secret Redaction (`core/_trimmers/rules.py`):** Added clean-room scrubbers for **PyPI tokens (`pypi-`)**, **Stripe keys (`sk_live_`/`rk_live_`)**, **URL credentials (`scheme://user:pass@host`)**, **PEM private key blocks**, and **quoted JSON secret fields (`"api_key"`, `"secret"`, `"token"`, `"password"`)**.
- **Hardened Dangerous Shell Detection (`core/policy_guard.py`):** Blocked separated/reordered `rm -r -f /` & `rm -fr /`, PowerShell `-e`/`-ec`/`-en` shorthand flags, Windows `rd`/`rmdir /s /q` root wipes, and one-liner `shutil.rmtree('/')`.
- **Gemini Web 2026 JSON Tree Extraction (`extensions/tierforge-bridge/content_bridge.js`, `core/cdp_bridge.py`):** Stripped UI chrome buttons (`Copy path`, `Copy code`) and prioritized `<pre><code> textContent` when extracting structured code/JSON answers.

### Fixed & Improved
- **Mobile Card Responsive Layout (`website/index.html`, `scripts/verify_ui_3viewports.py`):** Replaced flex-squishing `<td data-label>` rules with CSS Grid `minmax(0, 1fr)` + `.cell-val` wrappers across all 10 inline-code table cells (`#tiersTable` L1–L3 and `#hwTable`), backed by a zero-dependency 3-viewport UI integrity gate (`1440px`, `390px`, `360px`).
- **PyPI Wheel & CLI Ergonomics (`pyproject.toml`, `scripts/cli.py`, `scripts/mcp_server.py`):** Bundled `benchmarks/` inside the wheel, exposed Layer-2 CDP browser controls under unified `vieforge browser`, and replaced raw tracebacks with a 2-line install hint when running `vieforge-mcp` without the optional `[mcp]` extra.
- **End-User Workstation Resilience (`core/paths.py`, `scripts/cli.py`, `scripts/preflight_check.py`, `scripts/install_skill.py`, `scripts/quick_setup.py`):**
  - Added `ensure_utf8_stdio()` + clean `KeyboardInterrupt` (`exit 130`) across CLI/MCP entrypoints to eliminate `UnicodeEncodeError: 'charmap'` crashes on legacy Windows `cp1252` terminals.
  - Added `urlopen_loopback_safe()` bypassing corporate `HTTP_PROXY` / Windows system proxies for `127.0.0.1` / `localhost` (Ollama, Extension Bridge, CDP) while honoring enterprise `SSL_CERT_FILE` / `REQUESTS_CA_BUNDLE` for external HTTPS APIs.
  - Hardened MCP config generation with `PYTHONUTF8=1` + `PYTHONIOENCODING=utf-8`, OS-native Windows double-quoting for `claude mcp add`, and ephemeral `uvx` cache warnings.
  - Added Day-30 local maintenance via `vieforge doctor --fix` (SQLite `PRAGMA wal_checkpoint(TRUNCATE)` + `>10 MiB` JSONL `.gz` log rotation + stale browser lock sweep) and read-only project directory fallback for `default_data_dir()`.
- **Per-Job Bridge Savings Accounting (`scripts/savings_report.py`):** Computed `bridge_saved_tokens` per job so short probe logs never drag down `saved_tokens` below `local_saved_tokens`.

### Testing
- **2,100+ Deterministic Adversarial Suite (`tests/test_adversarial_2000_suite.py`):** Added fast (<3s) adversarial coverage spanning 15 secret families, ReDoS/chaos trimming, MCP role escalation, shell obfuscation, sandbox escapes, Host/Origin/Slowloris HTTP fuzzing, URL matcher bypasses, `StateDB`/`CostTracker`/`MCP Guard`, per-job savings math, and mobile UI contracts.

## [0.9.1] - 2026-12-25

### Security & Hardening
- **Loopback DNS Rebinding & Header-Smuggling Defense (`core/ws_local.py`, `core/extension_bridge.py`):**
  - Enforced strict loopback `Host` header validation (`127.0.0.1`, `localhost`, `[::1]`) across HTTP and WebSocket endpoints (`is_allowed_localhost_host_header`) and rejected duplicate `Host` headers (`HTTP 400`).
  - Replaced loose `Origin` prefix checks with strict parsed loopback origin validation (`_is_allowed_localhost_http_origin`) to block userinfo (`@evil.example`), subdomain, scheme, and path bypasses (`HTTP 403`).
- **Fail-Closed MCP Role Enforcement & OTel GenAI Tool Spans (`scripts/mcp_server.py`, `core/policy_guard.py`, `core/qa_logger.py`):**
  - Wired `PolicyGuard` and zero-payload OpenTelemetry GenAI `execute_tool` spans (`emit_mcp_tool_span`) into `tool_ask_web_ai` and `tool_open_vieforge_panel`, aligning `DEFAULT_ROLE_TOOLS` cleanly.
  - Added `_resolve_effective_mcp_role()` across `tool_run_trimmed_command`, `tool_ask_web_ai`, and `tool_open_vieforge_panel` so MCP callers can never escalate above `TIERFORGE_MCP_ROLE` (only keep the server role, downgrade strictly, or fail closed on unknown roles).
- **Explicit Subprocess Timeouts (`scripts/pre_push_check.py`, `scripts/wrap_cmd.py`):** Added explicit `timeout=` bounds to all `subprocess.run()` invocations.

### Added
- **Reproducible 10k-Line & Crash-Resume Benchmark Suite (`benchmarks/`):** Added `benchmarks/run_benchmarks.py`, `benchmarks/baseline.json`, and `benchmarks/README.md` with exact 10,000-line output trimming, SQLite WAL crash@600/resume@400 idempotency, and synthetic secret redaction verification.
- **Browser Bridge v2 & Clean-Room Factory Contracts (`core/ws_local.py`, `core/cdp_bridge.py`, `factory/`, `docs/`):**
  - Included pure-stdlib RFC 6455 WebSocket & direct CDP bridge (`ask_web_ai` MCP tool), grouped 3-tier `vieforge --help` CLI, Clean-Room MIT Factory contracts (`factory/SPEC_1_PAGE.md`, `factory/feature_list.json`, `factory/PROOF_30S_LATEST.md`), and Open-Core `MIT Core` vs. `Operating Kit` boundary docs (`docs/OPEN_CORE_COCKPIT_CONTRACT.md`, `docs/FIVE_PRINCIPLES.md`, `docs/DEMO_SCRIPT_45S.md`, `config/cockpit.config.example.json`).
- **Counter-Proof Security & Benchmark Tests (`tests/test_security_p0_hardening.py`, `tests/test_benchmarks_dir.py`):** Expanded the automated suite to `202/202` passing tests (`88.21%` `core/` coverage) with anti-xfail AST test hygiene auditing.

## [0.9.0] - 2026-12-08

### Added
- **OS-Level Process-Tree Isolation & Sandbox Wrappers (`core/subprocess_runner.py`):**
  - Implemented Win32 **Job Objects (`JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE`)** via 100% stdlib `ctypes` on Windows and `start_new_session` + `os.killpg` on POSIX, guaranteeing that timed-out child processes and all spawned grandchildren are reaped cleanly with zero orphan leaks.
  - Added `detect_os_sandbox_backend()`, `build_os_sandbox_command()`, and `os_sandbox=True` support for optional Linux **`bwrap` (`bubblewrap`)** and macOS **`sandbox-exec`** filesystem write isolation, plus `SubprocessResult.isolation_backend` reporting.
- **Real SSE / NDJSON Streaming & Live API Prompt Cache Telemetry (`core/_llm/streaming.py`, `core/llm_router.py`):**
  - Added zero-dependency `LLMRouter.generate_stream(...)` yielding incremental `StreamChunk` deltas across **OpenAI-compatible SSE**, **Anthropic Messages SSE**, **Ollama NDJSON**, and offline mock mode.
  - Automatically extracts normalized token and Prompt Cache counters (`cache_read_tokens`, `cache_creation_tokens`) from live OpenAI, Anthropic, and Ollama responses into `LLMResponse` and optional OTel `gen_ai.*` trace logs (`trace_log_path` / `TIERFORGE_GENAI_TRACE_LOG`), ingested directly by `core/agent_log_scanner.py`.

### Refactored
- **Modular Facade Decomposition (`core/_trimmers/`, `core/_scanners/`, `core/_llm/`):**
  - Split the 3 largest core modules (`core/output_trimmer.py`, `core/agent_log_scanner.py`, `core/llm_router.py`) into compact public Facades backed by focused internal stdlib modules while preserving 100% backward API compatibility.
  - Upgraded `core/step_auditor.py` stdlib-purity auditing to recursively inspect all `core/` subpackages (`rglob("*.py")`).

## [0.8.0] - 2026-12-08

### Added
- **1-Click Project Hook Installer & `.pre-commit-hooks.yaml` (`scripts/hook_install.py`, `.pre-commit-hooks.yaml`, `vieforge hook-install`):**
  - Generates project-scoped **Claude Code `PreToolUse`** hooks (strict `hookSpecificOutput.updatedInput` JSON rewrite into `vieforge wrap --`, fail-closed `exit 2` blocking destructive patterns and `git commit --no-verify`, zero stray stdout) and **Cursor `beforeShellExecution`** guardrails with `--dry-run` preview and zero OS mutation.
  - Added repository-root `.pre-commit-hooks.yaml` exposing `vieforge-license-audit`, `vieforge-third-patch-gate`, `vieforge-doc-drift-gate`, and `vieforge-mcp-pin-verify`.
- **MCP Contract Pinning & Anti-Tool-Poisoning Guard (`core/mcp_guard.py`, `scripts/mcp_pin.py`, `vieforge mcp-pin`):**
  - Canonical `SHA-256` tool schema lockfile (`mcp-tools.lock.json`) detecting post-approval rug-pulls (`DRIFT_QUARANTINE`), unexpected additions, or removals.
  - Static metadata scanner blocking invisible/bidi/tag Unicode smuggling and embedded prompt-injection / exfiltration patterns (`<IMPORTANT>`, `ignore previous instructions`, `~/.ssh`, `curl | sh`).
- **Zero-Dependency CycloneDX 1.6 SBOM Exporter (`core/sbom_exporter.py`, `scripts/sbom_cli.py`, `vieforge sbom`):**
  - Exports spec-compliant CycloneDX 1.6 JSON SBOMs using 100% Python stdlib bundled with clean-room license audit attestations.
- **Expanded Multi-Agent Log Scanner & DevOps/JS/Java Output Compression (`core/agent_log_scanner.py`, `core/output_trimmer.py`):**
  - Added read-only local token & Prompt Cache scanning for **Cline**, **Gemini CLI**, and **GitHub Copilot CLI** (6 external coding agents + VieForge traces total; zero prompt/token-secret extraction).
  - Added auto-detected output compression profiles for **`gradle`/`mvn`** (95–99%), **`jest`/`vitest`** (70–90%), **`terraform`** (60–85%), and **`kubectl`** (50–80%).
- **Native Cloud Prompt Caching in `LLMRouter` (`core/llm_router.py`):**
  - Automatically attaches Anthropic `cache_control: {"type": "ephemeral"}` (with optional `5m`/`1h` TTL) for long static system prompts (`>= 3500` chars) and sticky OpenAI `prompt_cache_key` hashes (with automatic 400/422 fallback for non-OpenAI compatible servers).

### Improved
- **Progressive Disclosure Context Overhead Reduction (`AGENTS.md`, `skills/three-tier-orchestrator/SKILL.md`):** Trimmed session startup overhead from `1,488 / 1,500` down below `1,250 / 1,500` tokens while retaining 100% of core guardrails.
- **Honest `cli_wrap` Accounting & Sandbox Hardening (`core/subprocess_runner.py`, `scripts/savings_report.py`, `scripts/mcp_server.py`, `plugins/vieforge-lens/ui/panel.html`):** Closed `file://localhost`, attached short-flag (`-o../`), UNC, and env-var (`%USERPROFILE%`/`$HOME`) sandbox escape vectors, rejected boolean tokens, wired `cli_wrap_runs` cleanly into VieForge Lens, and eliminated all `mypy scripts/` errors.

## [0.7.0] - 2026-12-06

### Added
- **Read-Only Local Multi-Agent Usage & Prompt Cache Scanner (`core/agent_log_scanner.py`, `scripts/mcp_server.py`, `plugins/vieforge-lens/ui/panel.html`):**
  - Scans local machine logs read-only (counts only — never stores or exports prompt/code text) across **Claude Code** (`~/.claude/projects/**/*.jsonl` with streaming `requestId` deduplication), **Codex CLI** (`~/.codex/sessions/**/*.jsonl`), **OpenCode**, and **VieForge GenAI traces**.
  - Computes real-time **Prompt Cache efficiency** (`cache_hit_ratio_pct`, `cache_saved_usd`) and flags **`THRASHING`** (`cache_write > cache_read`) across `5h`/`7d`/`30d`/`all` windows directly inside **VieForge Lens** (all 5 languages) while automatically upgrading the `Scope Guard` badge to `Scope: MULTI-AGENT` when external local logs are present.
- **1-Click Transparent CLI Output Wrapper (`vieforge wrap`) & RTK-Style Compression (`core/output_trimmer.py`, `scripts/wrap_cmd.py`, `scripts/cli.py`):**
  - Extended `core/output_trimmer.py` with auto-detected compression profiles for **`git`** (status hints, transfer progress, long diff context), **`docker`** (layer pull/build spam), **`npm`/`pnpm`/`yarn`/`bun`** (notices, progress, duplicate warns), and **`cargo`** (Compiling/Downloading bursts) while preserving errors, exit codes, and secret redaction.
  - Added `vieforge wrap -- <command...>` (plus `--install-hint` for zero-OS-mutation shell aliases) that compresses stdout/stderr by 60–90% and records verified savings live into `data/step_audit_log.jsonl`.
- **Ollama 4K Context-Length Preflight Guard (`scripts/preflight_check.py`, `plugins/vieforge-lens/ui/panel.html`):**
  - Detects when local Ollama is still on its cramped `4096`-token default (`OLLAMA_CONTEXT_LENGTH` unset or `< 16384`) and recommends VRAM-appropriate settings (`32768` for 8GB VRAM, `65536` for 16GB+, `16384` for CPU-only) in both CLI preflight and **VieForge Lens**.

### Fixed
- **Cross-OS Sandbox Parity (`core/subprocess_runner.py`):** Blocked Windows drive-qualified path arguments (`C:/...`, `file:///C:/...`) consistently on POSIX hosts as well as Windows, achieving full 7/7 green CI across Windows, Ubuntu, and macOS.

## [0.6.2] - 2026-12-06

### Fixed
- **VieForge Lens Honest Window-Synced Telemetry & UI Polish (`plugins/vieforge-lens/ui/panel.html`, `scripts/mcp_server.py`, `scripts/savings_report.py`, `scripts/pre_push_check.py`):**
  - Synced Hero, Plan Impact, and Sources cards together to the active rolling window (`5h`/`7d`/`30d`/`all`) and prevented mixing all-time totals into narrower windows.
  - Excluded failed Tier-0 QA runs (`passed: false`) and accounted for compact QA summary handoff overhead (`AVG_VIEFORGE_TOKENS_PER_QA_AUDIT = 120`), replacing inflated `300x+` ratios with honest real-world savings.
  - Added live `pre_push_6gate` audit logging on successful pre-push runs (isolated from pytest via `tests/conftest.py`) so the `5h` tab stays live during daily development.
  - Fixed white-on-white native `<select>` dropdown menus on Windows Dark Mode, added full Light/Dark theme support + host background auto-detection, responsive narrow side-pane layout, plan-vs-window mismatch warnings, persistent UI language (`en`/`vi`/`ja`/`de`/`ko`) in `~/.tierforge/user_plan.json`, 0.8s initial auto-refresh fallback, and accurate recommended Ollama model + GPU VRAM (`free/total GB`) display.
- **Sandbox Security & Core Coverage Hardening (`core/subprocess_runner.py`, `core/workspace_snapshot.py`, `core/repair_loop.py`):**
  - Closed sandbox path bypasses in `subprocess_runner` (`--flag=path`, `~`, `file://` URIs) and lifted its AST mutation score to `100%` (23/23).
  - Prevented orphan snapshot directories when `workspace_snapshot` validation fails and capped `session_id` length (`[:80]`) in `repair_loop`.
  - Lifted total `core/` test coverage above `90%` (`90.12%` across 31 stdlib modules; `150/150` tests; `100/100` test hygiene).

## [0.6.1] - 2026-12-05

### Added
- **Local 7B/8B LLM Guard & Live Ollama Benchmark (`core/local_llm_guard.py`, `scripts/benchmark_token_savings.py`):** Added protocol-level `think: false` suppression with 1-turn adaptive thinking on real tracebacks, anti-ping-pong silent-turn chatter filter, deterministic Python escape/fence syntax guard, and case-insensitive JSON object/array extraction (`extract_json_safely`) for local models such as Qwen3-8B.
- **Zero-Illusion 6-Gate Pre-Push & Tier-7 AI Eval (`scripts/pre_push_check.py`, `core/repair_eval.py`):** Added a built-in 0-dependency AST test hygiene gate (blocks assertionless tests, hardcoded `time.sleep`, and silent `except Exception: pass`), expanded offline repair evaluation from 16 to **18 cases** (adding Red-Team injection `E17` and NaN/negative budget guard `E18`), and added `pass@k` / `pass^k` repeat consistency reporting.
- **Interactive VieForge Lens UI E2E Tests & 10-Module AST Mutation Guards (`tests/test_vieforge_lens_plugin.py`, `tests/test_zero_illusion_mutation_guards.py`, `tests/test_zero_illusion_core_security_guards.py`, `tests/conftest.py`):** Added live Node.js DOM/RPC button testing for `panel.html`, pytest offload-log isolation, and closed AST mutation gaps across all 10 critical `core/` modules (`83.7%–100.0%` mutation score; `100/100` test suite health).

### Fixed
- **VieForge Lens Live UI & Server Fixes (`plugins/vieforge-lens/ui/panel.html`, `scripts/mcp_server.py`):**
  - Rendered live `app_run_benchmark` results directly inside the panel (with runtime ms, net reduction %, multiplier, and 3-workload breakdown across all 5 languages).
  - Fixed project root resolution when Antigravity spawns `mcp_server.py` from a non-repo working directory (prevented falling into a bare `data/` subdir).
  - Persisted active time window (`5h`/`7d`/`30d`/`all`) in `~/.tierforge/user_plan.json`, added `ping` reply, 15s RPC timeout, 15s auto-refresh, and eliminated manual/auto-refresh button & tab race conditions.
- **Budget & Policy Security Hardening (`core/cost_tracker.py`, `core/policy_guard.py`):** Rejected negative, `NaN`, and `±inf` spend values, enforced fail-closed `BudgetExceededError` on corrupted/negative `daily_spend.json` ledgers, normalized whitespace before command checks, and blocked obfuscated pipe-to-shell / encoded PowerShell patterns.
- **Honest Zero-Data Telemetry & CLI DX (`core/telemetry.py`, `scripts/hooks.py`, `core/output_trimmer.py`):** Reported `0.0%` (instead of misleading `100.0%`) for `tier3_first_pass_rate_pct` when zero Tier-3 responses exist, added hyphenated `pre-commit` / `post-edit` / `pre-command` CLI aliases in `scripts/hooks.py`, and fixed negative omission inflation for small trimmer budgets.

## [0.6.0] - 2026-12-01

### Added
- **VieForge Lens Compact Bento UI & Honest Plan-Impact Telemetry (`plugins/vieforge-lens/ui/panel.html`, `scripts/mcp_server.py`, `scripts/savings_report.py`):** 2-column Bento layout with 5-language support (EN/VI/JA/DE/KO), honest 5h/7d/30d/all rolling windows, persisted user plan selector (`~/.tierforge/user_plan.json`), and Anti-Illusion Scope Guard badge (`integrity_audit`).
- **Anti-Illusion Scope Guard in 30s Receipt & Japanese Docs (`scripts/savings_receipt_30s.py`, `README.ja.md`):** Added explicit `Scope Guard` scope disclosures across ASCII/Markdown/SVG/JSON receipts and aligned Japanese documentation with EN/VI.
- **Tier-A P0/P1 Engineering Hardening (`scripts/mcp_server.py`, `core/extension_bridge.py`, `core/cost_tracker.py`, `core/llm_router.py`, `scripts/pre_push_check.py`, `pyproject.toml`, `.github/workflows/ci.yml`):**
  - Wired `PolicyGuard` RBAC + `sandbox_root` enforcement into MCP `tool_run_trimmed_command`.
  - Protected `POST /setup/launch-browser` with auth token or same-origin CSRF setup nonce, returned `413 Payload Too Large` on >1 MiB bodies, and bounded `ExtensionBridgeState._jobs`.
  - Fixed TOCTOU race in cross-process `DAILY_USD_CAP` enforcement (atomic check-and-add inside `CrossProcessLock`) and wired `require_dry_run_for_paid` + `abort_on_consecutive_failures`.
  - Added exponential backoff + jitter for transient HTTP 429/5xx/timeout errors and direct `VCRCassette` transport integration in `LLMRouter`.
  - Added Ruff Bandit security rules (`S`), static type checking (`mypy core/`), Hypothesis property-based tests, coverage reporting (`pytest-cov`), and mandatory pre-push verification hook (`scripts/pre_push_check.py`).

### Fixed
- **Dockerfile Wheel Build Parity (`Dockerfile`):** Added missing `COPY plugins/ ./plugins/` matching `pyproject.toml` force-include assets, guarded by an automated fitness-function test.
- **Windows CI Stability (`scripts/verify_cross_os.py`, `core/step_auditor.py`):** Added `ignore_cleanup_errors=True` for Windows temp cleanup and tuned clean-wheel subprocess timeouts.

## [0.5.0] - 2026-11-28

### Added
- **Multi-Language Tool-Aware Log Compression (`core/output_trimmer.py` v2):** Auto-detects and compresses `pytest` (drops verbose PASSED lines), `ruff`/`mypy`/`tsc`/`eslint` linter bursts (code grouping), JS/TS stacks (collapses `node_modules/`), and Go/Rust panic dumps while preserving secret redaction.
- **Hierarchical AST Fault Locator (`core/fault_locator.py`, `vieforge locate`):** Parses multi-language error frames, computes stable 12-char error fingerprints, slices exact enclosing Python functions/imports via `ast` (with graceful syntax-error fallback), attaches repo callers and recent git history in `< 500` tokens.
- **Instant Pre-Edit Workspace Snapshots & Rollback (`core/workspace_snapshot.py`, `vieforge rollback`):** Lightweight per-file checkpoints with SHA-256 verification, repo-root containment, unified diff preview, dry-run restore, and cleanup of stray newly created files.
- **Local SQLite Error Memory & Safe Narrow Patcher (`core/error_memory.py`, `core/safe_patcher.py`):** Project-isolated SQLite WAL postmortem KB (`< 5 ms` exact fingerprint & similarity recall with automatic secret redaction) and atomic `SEARCH/REPLACE` patch validation with in-RAM Python/JSON syntax pre-checking.
- **Approval-Gated Repair Loop (`core/repair_loop.py`, `vieforge diagnose`):** Strict 2-phase human-approval workflow (`propose` with blast-radius risk tier -> explicit `approve`), Anti-Loop fingerprint detection, automatic snapshot + rollback on verification failure, and automatic postmortem recording on verified fixes.
- **Token-Budgeted Repo Map, Blast-Radius Impact Guard & Subprocess Sandbox (`core/repo_map.py`, `core/impact_guard.py`, `core/subprocess_runner.py`, `vieforge map`):** SQLite-cached ranked repository map, GREEN/YELLOW/RED reverse-dependency risk classification, secret env stripping, and `sandbox_root` boundary enforcement.
- **Deterministic Lifecycle Hooks (`core/hooks_engine.py`, `vieforge hooks`) & Third-Patch Auto-Scaffolding (`vieforge third-patch --init-diagnosis`):** Configurable `pre_command`, `post_edit`, and `pre_commit` checks (secret scan, third-patch, doc-drift) with 1-click Git hook & Claude Code snippet generation.
- **16-Case Offline Self-Healing Eval Suite & Self-Learning Playbook (`core/repair_eval.py`, `vieforge eval`, `vieforge eval learn`):** Reproducible `$0` 16-case benchmark + anonymized lesson harvesting across verified fixes, disproven hypotheses, and soft QA logs.
- **Unintended Chinese/CJK Bleed Guard (`detect_cjk_bleed`, `LLMRouter.generate_json(..., reject_cjk_bleed=True)`, `HooksEngine`, `CJK_BLEED` QA code):** Automatically detects unintended Chinese character leakage in Vietnamese/English LLM outputs and edited files while cleanly allowing Japanese Kana/Kanji localization files.
- **Read-Only MCP Intelligence & VieForge Lens Repair Health (`scripts/mcp_server.py`, `plugins/vieforge-lens/ui/panel.html`):** Added read-only `diagnose_and_locate` and `workspace_guard` MCP tools plus 5-language Debugging & Safety Health card in VieForge Lens.

## [0.4.4] - 2026-11-27

### Added
- **Browser Extension Bridge Token Offload Tracking (`core/extension_bridge.py`, `scripts/savings_report.py`):** Privacy-safe token count logging (`bridge_offload_log.jsonl`, storing only counts and service name — never raw prompts or replies) with transparent 2-source savings breakdown (Local Code/AI vs. External Browser AI).
- **VieForge Lens 2-Source Transparent Breakdown (`plugins/vieforge-lens/ui/panel.html`):** Displays separated local vs. external browser-extension savings in all 5 languages (EN/VI/JA/DE/KO).
- **Japanese Enterprise & Buyer Documentation Suite (`README.ja.md`, `docs/ja/*`):** Dedicated Japanese quickstart (with clean uninstall), security/compliance specification, and 10-point verifiable evaluation checklist.

## [0.4.3] - 2026-11-27

### Added
- **30-Second `$0` Savings Receipt (`vieforge receipt`, `scripts/savings_receipt_30s.py`):** Instant reproducible token & USD savings receipt in under 1 second (100% Python stdlib, 0 dependencies), supporting terminal ASCII box, `--markdown`, `--json`, standalone dark-mode `--svg` card, and `--projects` real local telemetry rollup.
- **Stdlib Mechanical Discipline Gates (`vieforge third-patch`, `vieforge doc-drift`):** Added zero-dependency `scripts/third_patch_gate.py` (blocks a 3rd un-diagnosed fix commit to the same file within 72h) and `scripts/doc_drift_gate.py` (flags expired `<!--measure:...-->` doc metric markers).
- **11 LLM Provider Presets & Local Auto-Discovery (`core/llm_router.py`):** Added presets including native Claude API, `<think>` reasoning tag stripping, and automatic local server discovery.
- **VieForge Lens Side Pane UI (`plugins/vieforge-lens/`):** Beginner-friendly 5-language (EN/VI/JA/DE/KO) Antigravity 2.0 MCP App panel.

## [0.4.2] - 2026-11-27

### Added
- **SQLite WAL Response Cache (`core/llm_router.py`):** Optional `cache_db_path` (`TIERFORGE_LLM_CACHE_DB`) + `use_cache=True` and `LLMResponse.cache_hit` for sub-millisecond `$0` local cache hits on repeated prompts.
- **OpenTelemetry `gen_ai.*` JSONL Tracing (`core/qa_logger.py`):** Added `emit_genai_span(...)` following OTel GenAI Semantic Conventions (`gen_ai.operation.name`, `gen_ai.provider.name`, `gen_ai.request.model`, `gen_ai.usage.*`).
- **Example 03 — CI Failure Log Triage (`examples/03_ci_log_triage/`):** Bundled into the wheel (`pyproject.toml`), showcasing smart log trimming, secret redaction, SQLite checkpointing, and `--mock-llm` / `--log-dir`.
- **OSS & Supply-Chain Standards:** Added PEP 561 `core/py.typed`, `core/__main__.py` (`python -m core`), `vieforge doctor` CLI alias, `CODE_OF_CONDUCT.md`, `.pre-commit-config.yaml`, `.github/dependabot.yml`, and PEP 740 / SLSA build provenance attestations in `.github/workflows/publish.yml`.
- **Expanded IDE Integrations (`scripts/install_skill.py`):** First-class support and aliases for **Codeium / Windsurf** (`--target codeium`), **Claude Code** (`--target claudecode` + `claude mcp add` one-liner), **Cline / Roo Code** (`--target cline`), **VS Code / GitHub Copilot** (`.vscode/mcp.json` `"servers"` schema), **Cursor**, **Antigravity**, and **Codex CLI**.

### Fixed
- **Official `mcp` PyPI SDK Collision & `mcp 2.x` Compatibility (`scripts/mcp_server.py`, `pyproject.toml`, `scripts/cli.py`):** Moved the canonical MCP server to `scripts/mcp_server.py` (removing the colliding `"mcp"` package from wheel `packages`) and added dual support for `mcp 2.x` (`MCPServer`) and `mcp 1.x` (`FastMCP`), keeping `mcp/worker_mcp_server.py` as a backwards-compatible CLI shim.
- **macOS/Linux Virtualenv Symlink Preservation (`scripts/install_skill.py`):** Preserved `.venv/bin/python` symlink paths via `os.path.abspath(...)` instead of dereferencing with `.resolve()`.

## [0.4.1] - 2026-11-27

### Fixed
- **Tier 3 VRAM Profiler Crash (`core/vram_manager.py`):** Accepted `job_id=` alongside backwards-compatible `episode_id=` in `vram_phase_profiler()`, fixing `TypeError` when running `run_isolated(..., profile_vram=True)` and full `examples/02_hybrid_media_pipeline/run_skeleton.py`.
- **Eliminated 2–5s Inter-Stage Flush Stall (`core/vram_manager.py`):** Only probe ComfyUI `/free` when `COMFYUI_BASE_URL` or explicit `base_url` is set.
- **Portable Windows Bridge Launcher & Wheel Bundling (`scripts/start_tierforge_bridge.bat`, `scripts/cli.py`, `pyproject.toml`):** Replaced hardcoded path with `%~dp0..`, added `vieforge bridge <serve|status|token|send|path>`, and bundled `extensions/tierforge-bridge/` inside the wheel.
- **MV3 Extension Reliability & Security (`extensions/tierforge-bridge/`, `core/extension_bridge.py`):** Added `chrome.runtime.onStartup` alarm recovery, 12s SPA input wait + native `execCommand("insertText")` editor input, immediate `LOGIN_OR_CAPTCHA_REQUIRED` halt, XSS-safe DOM popup logs, port-19876 warning, and default `redact_secrets=True` on `ExtensionBridgeClient.dispatch_prompt()`.

## [0.4.0] - 2026-11-26

### Added
- **Direct Disk-Input MCP Batching (`mcp/worker_mcp_server.py`):** `tool_run_local_batch` now supports `input_path` (directory, `.jsonl`, `.json`, `.csv`, or single text file) and `input_glob` (e.g. `"docs/*.md"`) so Tier 2 reads files locally from disk with zero Cloud token payload transfer.
- **Secret Redaction & Smart Error Retention (`core/output_trimmer.py`):** Automatically redacts API keys, GitHub/AWS/Google/Slack tokens, Bearer headers, and secret env assignments before returning logs to Tier 1 (`redact_secrets=True`), and retains high-signal error lines (`FAILED`, `ERROR`, `AssertionError`, `FATAL`) even when truncating huge log middles.
- **Unified `vieforge` CLI (`scripts/cli.py`):** Added single `vieforge <setup|check|bench|mcp|audit|verify-os|install-skill>` command (keeping all 5 legacy `vieforge-*` aliases intact) plus `vieforge --version`.
- **OpenAI-Compatible Preflight Detection (`scripts/preflight_check.py`):** `check_ollama()` now probes `/v1/models` for LM Studio, llama.cpp, and vLLM endpoints in addition to native Ollama `/api/tags`.
- **Flagship Website Overhaul (`https://vieforge.dev`):** Rebuilt Desktop & Mobile UI with interactive 3-tab Hero demo, asymmetrical Bento Grid, Calculator presets, 56px mobile drawer, bilingual FAQ + `FAQPage` JSON-LD, Cloudflare security `_headers`, custom `404.html`, and `hreflang`.

### Fixed
- **Windows UTF-8 Subprocess Safety (`core/subprocess_runner.py`, `scripts/preflight_check.py`):** Enforced explicit `encoding="utf-8", errors="replace"` and `PYTHONUTF8=1` on child processes to prevent `UnicodeDecodeError` on Unicode/Vietnamese output.

## [0.3.0] - 2026-11-26

### Added
- **2-Axis Cross-OS Quality Gate (`core/step_auditor.py`, `scripts/verify_cross_os.py`, `docs/CROSS_OS_QUALITY_GATE.md`):**
  - Separates **Axis A — 5 Mandatory Core Capability Contracts** (`C1_token_efficiency`, `C2_durability_resume`, `C3_budget_and_safety`, `C4_cross_os_portability`, `C5_pytest_and_hygiene`) from **Axis B — Performance (50 pts) & Developer Experience (50 pts)**.
  - Added static **Cross-Platform Portability AST Scanner** catching personal Windows paths, unguarded `msvcrt`/`fcntl`/`winreg` imports, and missing `encoding="utf-8"` text I/O.
  - Added **3-OS Parity CI Gate** in `.github/workflows/ci.yml`: builds a real `.whl`, installs offline into an isolated venv outside the repo, tests all CLI commands + interrupt/resume + real multi-process OS locks (`fcntl` / `msvcrt`) on Ubuntu, macOS, and Windows, and cross-verifies behavioral parity across all runners.
- **Clean Wheel Packaging (`core/paths.py` + `pyproject.toml`):**
  - Bundles `config/`, `skills/`, `AGENTS.md`, and `run_demo.py` into `core/_bundled_assets/` so `pip install` works cleanly from any directory on Linux, macOS, and Windows.

### Performance & Reliability Fixes
- **44x `StateDB` Bulk Registration Speedup (`core/state_db.py`):** Refactored `register_items()` into a single SQLite transaction (`executemany`) and added `mark_done_batch()`, reducing 1,000-item checkpoint + resume latency from ~1,242 ms to ~28 ms.
- **Zero-Warning Lazy Package Exports (`core/__init__.py`):** Adopted PEP 562 lazy `__getattr__`, speeding up CLI cold-start and eliminating Python `runpy` `RuntimeWarning` when running `python -m core.license_audit`.
- **Cross-OS Loopback HTTP Fix (`core/extension_bridge.py`):** Always drain POST request body before early `401`/`403`/`200` responses to prevent TCP RST (`WinError 10053` / `ConnectionResetError`).
- **Repository Hygiene:** Moved internal pre-launch notes out of public `docs/`, tightened Ruff lint (`C4`, `SIM`), and synced `examples/02_hybrid_media_pipeline/run_skeleton.py` to `default_data_dir()`.

## [0.2.0] - 2026-11-26

### Added
- **True OpenAI-Compatible Local LLM Support (`core/llm_router.py`):**
  - Added `api_style="auto"|"ollama"|"openai"` (`TIERFORGE_LLM_API_STYLE`) supporting LM Studio (`:1234/v1`), llama.cpp (`:8080/v1`), vLLM (`:8000/v1`), and OpenRouter via `/v1/chat/completions` + `Authorization: Bearer` header, with automatic fallback when servers reject `response_format={"type":"json_object"}`.
  - Preserved native Ollama `/api/chat` + `keep_alive=0` lease-managed VRAM hygiene for Ollama endpoints (`:11434`).
- **Reproducible `$0` Token Savings Benchmark (`scripts/benchmark_token_savings.py` + `tests/test_benchmark.py`):**
  - Verifies exact Cloud token burn across 100-doc batch (`118.3x`, `-99.2%`), 390-line CI log compression (`11.2x`, `-91.0%`), and 50-item crash/resume (`39.2x`, `-97.4%`) — **16.9x net reduction (`-94.1%`)** including the 1,459-token one-time session overhead.
- **Bilingual Website (`https://vieforge.dev`) + SEO & Open Graph:**
  - Interactive EN/VI savings calculator, verified benchmark charts, honest break-even scope, Ko-fi + VietQR community support modal, Cloudflare Workers Static Assets deploy (`wrangler.jsonc`), `1200x630` Open Graph card (`website/assets/og-card.png`), Twitter Card, JSON-LD `SoftwareApplication`, `robots.txt`, and `sitemap.xml`.
- **Developer Experience, CLI Entrypoints & CI Hardening:**
  - Added `[project.scripts]` console entrypoints (`vieforge-setup`, `vieforge-preflight`, `vieforge-bench`, `vieforge-mcp`, `vieforge-audit`).
  - Expanded GitHub Actions CI matrix to verify `mcp/worker_mcp_server.py --check`, `benchmark_token_savings.py --json`, and `run_demo.py --dry-run`.
  - Added real localhost `http.server` tests for both Ollama and OpenAI-compatible routing (`tests/test_llm_router.py`), plus GitHub Issue & PR templates (`.github/`).

## [0.1.0] - 2026-11-26

### Added
- **3-Tier Hybrid Core (`core/`, 100% Python stdlib, MIT):**
  - `state_db.py`: SQLite WAL per-item checkpointing, SHA-256 deduplication, and `scoped_job_id()` for multi-project isolation.
  - `llm_router.py`: Ollama / OpenAI-compatible router with `batch_session()` VRAM lease hygiene, JSON auto-repair retries (`<= 2`), and offline `--mock-llm` mode.
  - `concurrency.py`: Cross-process locks (`msvcrt`/`fcntl`), atomic JSON writes, ref-counted `OllamaLeaseManager`, and `exclusive_gpu_lock`.
  - `cost_tracker.py`: External `pricing.json` loader, `--dry-run` cost estimator, `MAX_JOB_USD` & `DAILY_USD_CAP` guards, and `SavingsReceipt`.
  - `output_trimmer.py`: Clean-room ANSI/progress-bar/traceback compressor with exact character reduction telemetry.
  - `subprocess_runner.py`, `vram_manager.py`, `pipeline_runner.py`, `qa_logger.py`, `license_audit.py`, `step_auditor.py`.
- **Multi-Agent Ecosystem & Zero-Knowledge Onboarding:**
  - `mcp/worker_mcp_server.py` (5 compact MCP tools), `AGENTS.md`, `AGENT_INSTALL.md`, `scripts/quick_setup.py`, and `scripts/install_skill.py` supporting Antigravity, Claude Code, Cursor, Windsurf, and Codex CLI (JSON + TOML).
- **Examples & Optional BYOA Bridge:**
  - `examples/01_batch_doc_processor/run_demo.py` (5-min `$0` interrupt/resume demo) and `examples/02_hybrid_media_pipeline/run_skeleton.py`.
  - Optional Manifest V3 localhost bridge (`extensions/tierforge-bridge/`) with bilingual EN/VI setup wizard and `LEGAL_AND_COMPLIANCE.md`.
- **CI & Localization:**
  - Cross-platform GitHub Actions CI (Windows / macOS / Linux) and bilingual `README.md` (EN) + `README.vi.md` (VI).
