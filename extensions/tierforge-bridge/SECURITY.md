# TierForge AI Bridge v2 — Security & Privacy Architecture (Glass-Box Trust)

1. **Zero Cloud Telemetry (100% Localhost):** All HTTP & RFC 6455 WebSocket traffic (`http://127.0.0.1:19876`, `ws://127.0.0.1:19876/ws`) stays strictly inside your local machine. Zero bytes are ever sent to any third-party telemetry server.
2. **Least-Privilege Permissions & Pre-Injection Auth Guard:**
   - NEVER requests `<all_urls>`, `cookies`, `history`, or `webRequest`.
   - Restricted strictly to 1 localhost port (`http://127.0.0.1:19876/*`) and 6 AI web app origins (`gemini.google.com`, `chatgpt.com`, `chat.openai.com`, `claude.ai`, `labs.google`, `flow.google.com`).
   - Checks `tab.url` **before** calling `chrome.scripting.executeScript`: if a tab redirects to `accounts.google.com`, `/login`, or `challenges.cloudflare.com`, execution stops immediately with `LOGIN_OR_CAPTCHA_REQUIRED` without needing permission on login pages.
3. **Persistent Multi-Browser Extension Allowlist:**
   - Auto-pairing (`POST /extension/pair`) accepts ONLY browser extension origins (`chrome-extension://`, `moz-extension://`, `extension://`) and persists up to 4 paired local extensions in `~/.tierforge/paired_origins.json`.
   - Any website origin (`https://...`) or unauthorized extension past the limit is hard-blocked with `HTTP 403`.
4. **SSO & Dedicated Account Isolation Warning (IMPORTANT):**
   - **Recommended:** Run browser automation inside an **isolated browser profile (`--user-data-dir`) signed into a dedicated working account**, separated from your primary personal Google / banking / SSO browser profile.
   - Avoid running high-frequency automated loops on personal accounts holding banking, recovery email, or cloud billing SSO credentials.
5. **Visible Execution & Instant Kill Switch:**
   - Icon badge switches to orange `RUN` whenever a prompt is actively executing.
   - Popup displays the last 10 local jobs (`time • service • chars • status`) and provides a 1-click red **Pause Bridge** kill switch.
6. **100% Readable Unminified Source:** All JS files (`background.js`, `content_bridge.js`, `popup.js`) are plain, unminified JavaScript so any user or security auditor can inspect every line in minutes.
