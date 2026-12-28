// TierForge AI Bridge v2 — Content Script Adapter (Gemini Web, ChatGPT, Claude Web)
// - 2-tier modern input injection: ClipboardEvent("paste") via DataTransfer -> InputEvent / native value setter.
// - Thinking-Mode safe MutationObserver state machine (waits for Stop button removal, thinking end, and >= 1.6s stability).
// - Instant ACK on TIERFORGE_START_JOB + 15s TIERFORGE_JOB_PROGRESS keepalives + async TIERFORGE_JOB_RESULT.

if (!window.__TIERFORGE_BRIDGE_LOADED__) {
  window.__TIERFORGE_BRIDGE_LOADED__ = true;

  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  const STOP_BUTTON_SELECTORS = [
    'button[aria-label*="Stop"]',
    'button[aria-label*="Dừng"]',
    '[data-testid="stop-button"]',
    '.stop-generating-button',
  ];

  const THINKING_SELECTORS = [
    '.thinking-process',
    'model-thoughts',
    '[data-testid="thought-container"]',
  ];

  function detectAuthOrCaptchaBlock() {
    const rawHref = String(window.location.href || "");
    const href = rawHref.toLowerCase();
    const title = String(document.title || "").toLowerCase();
    const bodyHead = String((document.body && document.body.innerText) || "").slice(0, 1200).toLowerCase();

    let isLoginPage = false;
    try {
      const parsed = new URL(rawHref);
      const host = parsed.hostname.toLowerCase();
      const path = parsed.pathname.toLowerCase();
      isLoginPage =
        host === "accounts.google.com" ||
        host.endsWith(".accounts.google.com") ||
        path === "/login" ||
        path.startsWith("/login/") ||
        path === "/auth/login" ||
        path.startsWith("/auth/login/") ||
        path === "/signin" ||
        path.startsWith("/signin/");
    } catch (_err) {
      isLoginPage = href.includes("accounts.google.com") || href.includes("/auth/login");
    }

    if (isLoginPage) {
      return "LOGIN_REQUIRED: Please sign in manually in this browser tab, then retry.";
    }
    if (
      href.includes("challenges.cloudflare.com") ||
      title.includes("just a moment") ||
      bodyHead.includes("verify you are human") ||
      bodyHead.includes("unusual traffic") ||
      Boolean(document.querySelector('iframe[src*="recaptcha"], iframe[src*="turnstile"], iframe[src*="hcaptcha"]'))
    ) {
      return "LOGIN_OR_CAPTCHA_REQUIRED: Human verification / CAPTCHA detected. Complete it manually in the browser tab.";
    }
    return "";
  }

  function isElementVisible(el) {
    if (!el) return false;
    if (el.hidden) return false;
    if (el.getAttribute && el.getAttribute("aria-hidden") === "true") return false;
    if (el.style && (el.style.display === "none" || el.style.visibility === "hidden")) return false;
    return true;
  }

  function isStopButtonPresent() {
    for (const sel of STOP_BUTTON_SELECTORS) {
      const el = document.querySelector(sel);
      if (el && isElementVisible(el)) return true;
    }
    return false;
  }

  function isThinkingRunning() {
    for (const sel of THINKING_SELECTORS) {
      const nodes = document.querySelectorAll(sel);
      for (const el of nodes) {
        if (!isElementVisible(el)) continue;
        const busy = String((el.getAttribute && el.getAttribute("aria-busy")) || "").toLowerCase();
        const state = String((el.getAttribute && el.getAttribute("data-state")) || "").toLowerCase();
        const cls = String(el.className || "").toLowerCase();
        if (
          busy === "true" ||
          state === "streaming" ||
          state === "running" ||
          cls.includes("thinking-active") ||
          cls.includes("is-thinking") ||
          cls.includes("streaming")
        ) {
          return true;
        }
      }
    }
    return false;
  }

  function findInputEl(service) {
    const selectors = {
      gemini: [
        'div.ql-editor[contenteditable="true"]',
        'rich-textarea div[contenteditable="true"]',
        'div[role="textbox"][contenteditable="true"]',
      ],
      chatgpt: [
        '#prompt-textarea',
        'div[contenteditable="true"][id*="prompt"]',
        'textarea',
      ],
      claude: [
        'div.ProseMirror[contenteditable="true"]',
        'div[contenteditable="true"]',
      ],
      flow: [
        'textarea[placeholder*="prompt" i]',
        'textarea[placeholder*="create" i]',
        'div[contenteditable="true"][role="textbox"]',
        'textarea',
      ],
    };
    const list = selectors[service] || selectors.gemini;
    for (const sel of list) {
      const el = document.querySelector(sel);
      if (el) return el;
    }
    return null;
  }

  async function waitForInputEl(service, timeoutMs = 12000) {
    const deadline = Date.now() + timeoutMs;
    while (Date.now() < deadline) {
      const block = detectAuthOrCaptchaBlock();
      if (block) return { el: null, blockError: block };
      const el = findInputEl(service);
      if (el) return { el, blockError: "" };
      await sleep(300);
    }
    return { el: null, blockError: "" };
  }

  function findSendButton(service) {
    const selectors = {
      gemini: [
        'button.send-button',
        'button[aria-label*="Send"]',
        'button[aria-label*="Gửi"]',
      ],
      chatgpt: [
        'button[data-testid="send-button"]',
        'button[aria-label*="Send"]',
      ],
      claude: [
        'button[aria-label*="Send"]',
        'button[type="submit"]',
      ],
      flow: [
        'button[aria-label*="Create" i]',
        'button[aria-label*="Generate" i]',
        'button[aria-label*="Send" i]',
        'button[type="submit"]',
      ],
    };
    const list = selectors[service] || selectors.gemini;
    for (const sel of list) {
      const btn = document.querySelector(sel);
      if (btn && !btn.disabled && btn.getAttribute("aria-disabled") !== "true") return btn;
    }
    return null;
  }

  function readEditorValue(input) {
    if (input.tagName === "TEXTAREA" || input.tagName === "INPUT") {
      return String(input.value || "");
    }
    return String(input.innerText || input.textContent || "");
  }

  function setNativeInputValue(el, value) {
    const proto = el.tagName === "TEXTAREA"
      ? (typeof HTMLTextAreaElement !== "undefined" ? HTMLTextAreaElement.prototype : null)
      : (typeof HTMLInputElement !== "undefined" ? HTMLInputElement.prototype : null);
    const desc = proto ? Object.getOwnPropertyDescriptor(proto, "value") : null;
    if (desc && typeof desc.set === "function") {
      desc.set.call(el, value);
    } else {
      el.value = value;
    }
  }

  function setEditorText(input, prompt) {
    if (typeof input.focus === "function") input.focus();

    if (input.tagName === "TEXTAREA" || input.tagName === "INPUT") {
      setNativeInputValue(input, prompt);
      if (typeof InputEvent !== "undefined") {
        input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: prompt }));
      } else {
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
      input.dispatchEvent(new Event("change", { bubbles: true }));
      return;
    }

    // Tier 1: Modern ClipboardEvent("paste") with DataTransfer (works cleanly on React / Quill / ProseMirror)
    try {
      if (typeof DataTransfer !== "undefined" && typeof ClipboardEvent !== "undefined") {
        const dt = new DataTransfer();
        dt.setData("text/plain", prompt);
        const pasteEv = new ClipboardEvent("paste", {
          bubbles: true,
          cancelable: true,
          clipboardData: dt,
        });
        input.dispatchEvent(pasteEv);
      }
    } catch (_err) {
      // Fall through to Tier 2
    }

    // Tier 2 fallback: if editor text is still empty, write text directly & emit InputEvent("insertText")
    if (!readEditorValue(input).trim()) {
      if ("innerText" in input) {
        input.innerText = prompt;
      } else {
        input.textContent = prompt;
      }
      if (typeof InputEvent !== "undefined") {
        input.dispatchEvent(new InputEvent("input", { bubbles: true, inputType: "insertText", data: prompt }));
      } else {
        input.dispatchEvent(new Event("input", { bubbles: true }));
      }
    }
  }

  function extractCleanAnswerText(node) {
    if (!node) return "";
    if (typeof node.cloneNode === "function") {
      const clone = node.cloneNode(true);
      if (clone && typeof clone.querySelectorAll === "function") {
        for (const sel of THINKING_SELECTORS) {
          const thoughtNodes = clone.querySelectorAll(sel);
          for (const tn of thoughtNodes) {
            if (tn && tn.parentNode && typeof tn.parentNode.removeChild === "function") {
              tn.parentNode.removeChild(tn);
            }
          }
        }
        // UP_150: Gemini Web JSON Tree / code headers inject UI chrome ("Copy path", "Copy code")
        // into innerText; strip button chrome and read <pre><code> textContent cleanly when present.
        const uiChrome = clone.querySelectorAll('button, [role="button"], .copy-button, .code-block-decoration');
        for (const el of uiChrome) {
          if (el && el.parentNode && typeof el.parentNode.removeChild === "function") {
            el.parentNode.removeChild(el);
          }
        }
        const preCodes = clone.querySelectorAll("pre code");
        if (preCodes.length === 1) {
          const codeRaw = String(preCodes[0].textContent || "").trim();
          const wholeRaw = String(clone.textContent || "").trim();
          if (codeRaw && wholeRaw.length <= codeRaw.length + 120) {
            return codeRaw;
          }
        }
      }
      return String((clone && (clone.innerText || clone.textContent)) || "").trim();
    }
    return String(node.innerText || node.textContent || "").trim();
  }

  function readLatestResponseText(service) {
    const selectors = {
      gemini: ['model-response .markdown', 'message-content .markdown', 'model-response'],
      chatgpt: ['[data-message-author-role="assistant"] .markdown', '[data-message-author-role="assistant"]'],
      claude: ['.font-claude-message', '[data-is-streaming]'],
      flow: ['[data-testid="generation-status"]', 'main [role="status"]', 'main'],
    };
    const list = selectors[service] || selectors.gemini;
    for (const sel of list) {
      const nodes = document.querySelectorAll(sel);
      if (nodes.length > 0) {
        for (let i = nodes.length - 1; i >= 0; i -= 1) {
          const txt = extractCleanAnswerText(nodes[i]);
          if (txt) return txt;
        }
      }
    }
    return "";
  }

  async function waitForStableCompletion(service, beforeText, options = {}) {
    const timeoutMs = Number(options.timeoutMs || 180000);
    const stableMs = Number(options.stableMs || 1600);
    const pollMs = Number(options.pollMs || 250);
    const deadline = Date.now() + timeoutMs;

    let lastText = beforeText;
    let stableSince = 0;

    return await new Promise((resolve) => {
      let settled = false;
      let observer = null;
      let timerId = null;

      const finish = (result) => {
        if (settled) return;
        settled = true;
        if (observer && typeof observer.disconnect === "function") observer.disconnect();
        if (timerId) clearInterval(timerId);
        resolve(result);
      };

      const check = () => {
        if (settled) return;
        const now = Date.now();
        const midBlock = detectAuthOrCaptchaBlock();
        if (midBlock) {
          finish({ ok: false, error: midBlock });
          return;
        }

        const stopPresent = isStopButtonPresent();
        const thinkingNow = isThinkingRunning();
        const cur = readLatestResponseText(service);

        if (cur !== lastText) {
          lastText = cur;
          stableSince = 0;
        }

        const hasNewAnswer = Boolean(cur && cur !== beforeText);

        // Must satisfy ALL 3 conditions simultaneously:
        // (1) Stop button absent, (2) Thinking block not running, (3) Answer text stable >= stableMs.
        if (!stopPresent && !thinkingNow && hasNewAnswer) {
          if (!stableSince) {
            stableSince = now;
          } else if (now - stableSince >= stableMs) {
            finish({ ok: true, response_text: cur });
            return;
          }
        } else {
          stableSince = 0;
        }

        if (now >= deadline) {
          if (lastText && lastText !== beforeText && !stopPresent && !thinkingNow) {
            finish({ ok: true, response_text: lastText });
          } else {
            finish({ ok: false, error: `Timed out waiting for Web AI response (${Math.round(timeoutMs / 1000)}s).` });
          }
        }
      };

      if (typeof MutationObserver !== "undefined" && document.body) {
        try {
          observer = new MutationObserver(() => check());
          observer.observe(document.body, {
            childList: true,
            subtree: true,
            characterData: true,
            attributes: true,
          });
        } catch (_err) {
          observer = null;
        }
      }

      timerId = setInterval(check, pollMs);
      check();
    });
  }

  async function runPromptInDom(service, prompt, options = {}) {
    const { el: input, blockError } = await waitForInputEl(service, Number(options.inputTimeoutMs || 12000));
    if (blockError) {
      return { ok: false, error: blockError };
    }
    if (!input) {
      return { ok: false, error: `Input box not found on ${service} tab (verify tab is open & signed in).` };
    }

    const beforeText = readLatestResponseText(service);
    setEditorText(input, prompt);

    let btn = null;
    const btnDeadline = Date.now() + Number(options.sendTimeoutMs || 2500);
    while (Date.now() < btnDeadline) {
      btn = findSendButton(service);
      if (btn) break;
      await sleep(150);
    }
    if (btn) {
      btn.click();
    } else {
      input.dispatchEvent(new KeyboardEvent("keydown", { key: "Enter", code: "Enter", bubbles: true }));
    }

    return await waitForStableCompletion(service, beforeText, options);
  }

  function startAsyncJob(jobId, service, prompt, timeoutMs) {
    const progressTimer = setInterval(() => {
      try {
        chrome.runtime.sendMessage({
          type: "TIERFORGE_JOB_PROGRESS",
          job_id: jobId,
          stage: isThinkingRunning() ? "thinking" : "streaming",
        });
      } catch (_err) {
        // ignore
      }
    }, 15000);

    runPromptInDom(service, prompt, { timeoutMs })
      .then((res) => {
        clearInterval(progressTimer);
        chrome.runtime.sendMessage({
          type: "TIERFORGE_JOB_RESULT",
          job_id: jobId,
          ok: Boolean(res && res.ok),
          response_text: (res && res.response_text) || "",
          error: (res && res.error) || "",
        });
      })
      .catch((err) => {
        clearInterval(progressTimer);
        chrome.runtime.sendMessage({
          type: "TIERFORGE_JOB_RESULT",
          job_id: jobId,
          ok: false,
          response_text: "",
          error: String(err && err.message ? err.message : err),
        });
      });
  }

  if (typeof chrome !== "undefined" && chrome.runtime && chrome.runtime.onMessage) {
    chrome.runtime.onMessage.addListener((msg, _sender, sendResponse) => {
      if (!msg || typeof msg !== "object") return false;

      if (msg.type === "TIERFORGE_START_JOB") {
        // Instant ACK (<50ms) prevents MV3 "The message port closed" timeouts on long thinking responses.
        const jobId = String(msg.job_id || "");
        const svc = String(msg.service || "gemini");
        const prompt = String(msg.prompt || "");
        const timeoutMs = Number(msg.timeout_ms || 180000);
        sendResponse({ accepted: true, job_id: jobId });
        startAsyncJob(jobId, svc, prompt, timeoutMs);
        return false;
      }

      if (msg.type === "TIERFORGE_RUN_PROMPT") {
        runPromptInDom(msg.service || "gemini", msg.prompt || "", {
          timeoutMs: Number(msg.timeout_ms || 180000),
        }).then(sendResponse);
        return true;
      }

      return false;
    });
  }

  window.__TIERFORGE_CONTENT_API__ = {
    detectAuthOrCaptchaBlock,
    isStopButtonPresent,
    isThinkingRunning,
    setEditorText,
    readLatestResponseText,
    waitForStableCompletion,
    runPromptInDom,
  };
}
