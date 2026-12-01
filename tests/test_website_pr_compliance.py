from __future__ import annotations

import json
import re
from pathlib import Path

BANNED_PHRASES = (
    "tránh facebook quét",
    "lách thuật toán",
    "spam bot",
    "seeding ảo",
    "0 đồng tuyệt đối",
)


def test_brand_config_and_pr_content_schema() -> None:
    website = Path(__file__).resolve().parent.parent / "website"
    brand = json.loads((website / "brand.config.json").read_text(encoding="utf-8"))
    assert brand["displayName"]
    assert brand["domain"]

    pr = json.loads((website / "content" / "pr_content.json").read_text(encoding="utf-8"))
    for lang in ("vi", "en", "ja", "de", "ko"):
        block = pr[lang]
        assert len(block["problems"]) == 5
        assert len(block["tabs"]) == 3
        assert len(block["compareRows"]) == 5
        assert block["visionTitle"]

    extra = json.loads((website / "content" / "i18n_extra.json").read_text(encoding="utf-8"))
    for lang in ("ja", "de", "ko"):
        assert extra[lang]["heroTitle"]
        assert extra[lang]["casesTitle"]
        assert extra[lang]["faqTitle"]
        assert extra[lang]["heroScopeBanner"]
        assert extra[lang]["scopeGuard"]

    index_html = (website / "index.html").read_text(encoding="utf-8")
    for code in ("en", "vi", "ja", "de", "ko"):
        assert f'hreflang="{code}"' in index_html


def test_website_version_and_benchmark_sync_with_core() -> None:
    """Fitness function: website JSON-LD, all 5 languages & overhead must stay synced with core."""
    import core
    from scripts.benchmark_token_savings import run_all_benchmarks

    website = Path(__file__).resolve().parent.parent / "website"
    index_html = (website / "index.html").read_text(encoding="utf-8")
    extra = json.loads((website / "content" / "i18n_extra.json").read_text(encoding="utf-8"))

    ver = core.__version__
    ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', index_html, re.S)
    app_ld = next(json.loads(b) for b in ld_blocks if json.loads(b).get("@type") == "SoftwareApplication")
    assert app_ld.get("softwareVersion") == ver

    for lang in ("ja", "de", "ko"):
        assert f"v{ver}" in extra[lang]["heroPill"], f"website i18n_extra[{lang}].heroPill drifted from v{ver}"

    bench = run_all_benchmarks()
    overhead_en = f"{bench['baseline_overhead']['total_session_overhead_tokens']:,}"
    assert overhead_en in index_html, f"Website index.html overhead drifted from live benchmark ({overhead_en})"


def test_website_zero_banned_compliance_phrases() -> None:
    website = Path(__file__).resolve().parent.parent / "website"
    hits: list[str] = []
    for path in sorted(website.rglob("*")):
        if not path.is_file() or path.suffix.lower() not in {".html", ".json", ".css", ".js"}:
            continue
        text = path.read_text(encoding="utf-8", errors="replace").lower()
        for phrase in BANNED_PHRASES:
            if re.search(re.escape(phrase), text):
                hits.append(f"{path.name}: {phrase}")
    assert hits == [], f"Banned compliance phrases found: {hits}"
