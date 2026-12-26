#!/usr/bin/env python3
"""3-Viewport Mobile & Desktop UI Integrity Gate for VieForge (100% Python stdlib + optional live Playwright).

Prevents mobile responsive card regressions (such as `display: flex` squishing inline `<code>` tags
into 1-character vertical columns on 360px/390px viewports) on both `website/index.html` and
`plugins/vieforge-lens/ui/panel.html`.
"""

from __future__ import annotations

import argparse
import http.server
import json
import re
import socketserver
import threading
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
VIEWPORTS: tuple[tuple[str, int, int], ...] = (
    ("desktop", 1440, 900),
    ("mobile_390", 390, 844),
    ("mobile_360", 360, 800),
)

_TD_INLINE_CODE_RE = re.compile(
    r'<td\b(?P<attrs>[^>]*)data-label="[^"]*"(?P<attrs2>[^>]*)>(?P<body>.*?)</td>',
    re.DOTALL,
)


def audit_static_ui_contracts(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Zero-dependency static HTML/CSS contract audit for website & VieForge Lens panel."""
    findings: list[str] = []

    web_path = repo_root / "website" / "index.html"
    if not web_path.is_file():
        findings.append("MISSING: website/index.html")
    else:
        html = web_path.read_text(encoding="utf-8")
        if "grid-template-columns: minmax(96px, 38%) minmax(0, 1fr)" not in html:
            findings.append("WEBSITE_CSS: table.resp-table mobile layout must use CSS Grid minmax(0, 1fr)")
        if "table.resp-table td > .cell-val" not in html:
            findings.append("WEBSITE_CSS: missing `.cell-val` wrapper rule to prevent inline code squishing")

        unwrapped = 0
        for m in _TD_INLINE_CODE_RE.finditer(html):
            body = m.group("body")
            if "<code" in body and 'class="cell-val"' not in body:
                unwrapped += 1
        if unwrapped > 0:
            findings.append(f"WEBSITE_HTML: {unwrapped} <td data-label> cell(s) with <code> lack <span class='cell-val'>")

        if "viewport" not in html:
            findings.append("WEBSITE_HTML: missing responsive viewport meta tag")

    panel_path = repo_root / "plugins" / "vieforge-lens" / "ui" / "panel.html"
    if not panel_path.is_file():
        findings.append("MISSING: plugins/vieforge-lens/ui/panel.html")
    else:
        panel_html = panel_path.read_text(encoding="utf-8")
        if "viewport" not in panel_html:
            findings.append("LENS_HTML: missing responsive viewport meta tag")
        if "VieForge Lens" not in panel_html:
            findings.append("LENS_HTML: missing VieForge Lens title marker")

    return {
        "mode": "static_stdlib",
        "passed": not findings,
        "findings": findings,
    }


def run_live_playwright_check(repo_root: Path = REPO_ROOT) -> dict[str, Any]:
    """Optional live headless browser verification across 1440px, 390px, and 360px (EN & VI)."""
    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        return {"mode": "live_playwright", "available": False, "passed": True, "results": []}

    web_dir = repo_root / "website"

    class _QuietHandler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *args: Any, **kwargs: Any) -> None:
            super().__init__(*args, directory=str(web_dir), **kwargs)

        def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
            return

    results: list[dict[str, Any]] = []
    failed = False
    with socketserver.TCPServer(("127.0.0.1", 0), _QuietHandler) as srv:
        port = srv.server_address[1]
        thread = threading.Thread(target=srv.serve_forever, daemon=True)
        thread.start()
        try:
            with sync_playwright() as p:
                browser = p.chromium.launch(headless=True)
                try:
                    for lang in ("en", "vi"):
                        for label, width, height in VIEWPORTS:
                            page = browser.new_page(viewport={"width": width, "height": height})
                            page_errors: list[str] = []
                            page.on("pageerror", lambda err, bag=page_errors: bag.append(str(err)))
                            page.goto(f"http://127.0.0.1:{port}/?lang={lang}", wait_until="load", timeout=15000)
                            overflow_px = int(
                                page.evaluate("Math.max(0, document.documentElement.scrollWidth - window.innerWidth)")
                            )
                            squished = page.evaluate(
                                """() => {
                                    const bad = [];
                                    document.querySelectorAll('table.resp-table td code').forEach(el => {
                                        const r = el.getBoundingClientRect();
                                        if (r.width > 0 && r.height > 44 && r.width < 60) {
                                            bad.push({text: el.textContent.trim(), w: Math.round(r.width), h: Math.round(r.height)});
                                        }
                                    });
                                    return bad;
                                }"""
                            )
                            page.close()
                            ok = overflow_px == 0 and not squished and not page_errors
                            if not ok:
                                failed = True
                            results.append(
                                {
                                    "lang": lang,
                                    "viewport": label,
                                    "size": f"{width}x{height}",
                                    "overflow_px": overflow_px,
                                    "squished_codes": squished,
                                    "page_errors": page_errors,
                                    "passed": ok,
                                }
                            )
                finally:
                    browser.close()
        finally:
            srv.shutdown()

    return {
        "mode": "live_playwright",
        "available": True,
        "passed": not failed,
        "results": results,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="VieForge 3-Viewport UI Integrity Gate.")
    parser.add_argument("--live", action="store_true", help="Also run live headless Playwright check if installed.")
    parser.add_argument("--json", action="store_true", dest="as_json", help="Emit JSON output.")
    args = parser.parse_args(argv)

    static_res = audit_static_ui_contracts(REPO_ROOT)
    live_res = run_live_playwright_check(REPO_ROOT) if args.live else None
    overall = bool(static_res["passed"] and (live_res is None or live_res["passed"]))

    payload = {"passed": overall, "static": static_res, "live": live_res}
    if args.as_json:
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        status = "PASS" if overall else "FAIL"
        print(f"[UI-3VIEWPORTS {status}] static={static_res['passed']} findings={len(static_res['findings'])}")
        for f in static_res["findings"]:
            print(f"  - {f}")
    return 0 if overall else 1


if __name__ == "__main__":
    raise SystemExit(main())
