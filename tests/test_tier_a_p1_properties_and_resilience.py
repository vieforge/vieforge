"""Tier-A P1 tests: Hypothesis property-based invariants + LLMRouter retry backoff/jitter & VCR replay."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from typing import Any

from hypothesis import given, settings
from hypothesis import strategies as st

from core.cost_tracker import compute_provider_cost_usd, load_pricing
from core.llm_router import LLMRouter
from core.output_trimmer import detect_cjk_bleed, redact_secrets_text, trim_output
from core.state_db import compute_input_hash
from core.vcr_replay import VCRCassette

_PRICING = load_pricing()


@settings(max_examples=60, deadline=None)
@given(
    lines=st.lists(st.text(alphabet=st.characters(blacklist_categories=("Cs",)), max_size=80), max_size=120),
    max_lines=st.integers(min_value=5, max_value=80),
    max_chars=st.integers(min_value=120, max_value=4000),
)
def test_property_trim_output_never_crashes_and_respects_bounds(
    lines: list[str], max_lines: int, max_chars: int
) -> None:
    raw = "\n".join(lines)
    res = trim_output(raw, max_lines=max_lines, max_chars=max_chars)
    assert res.raw_chars == len(raw)
    assert res.trimmed_chars == len(res.text)
    assert "[... -" not in res.text
    # Trimmed text stays strictly bounded near max_chars (never inflated by negative omission)
    assert res.trimmed_chars <= max(len(raw), max_chars) + 60
    assert 0.0 <= res.saved_pct <= 100.0


@settings(max_examples=50, deadline=None)
@given(
    prefix=st.text(alphabet=st.characters(whitelist_categories=("Lu", "Ll", "Nd"), max_codepoint=127), max_size=40),
    secret_tail=st.text(alphabet="abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-", min_size=24, max_size=36),
)
def test_property_secret_redaction_always_removes_sk_tokens(prefix: str, secret_tail: str) -> None:
    secret = f"sk-{secret_tail}"
    redacted, count = redact_secrets_text(f"{prefix} key={secret}")
    assert secret not in redacted
    assert count >= 1


@settings(max_examples=50, deadline=None)
@given(
    vi_text=st.text(
        alphabet="aáàảãạăắằẳẵặâấầẩẫậbcdđeéèẻẽẹêếềểễệghiíìỉĩịklmnoóòỏõọôốồổỗộơớờởỡợpqrstuúùủũụưứừửữựvxyýỳỷỹỵ 0123456789.,!?",
        max_size=120,
    )
)
def test_property_cjk_bleed_zero_false_positives_on_vietnamese_ascii(vi_text: str) -> None:
    res = detect_cjk_bleed(vi_text)
    assert res["has_bleed"] is False
    assert res["cjk_count"] == 0


@settings(max_examples=60, deadline=None)
@given(
    d=st.dictionaries(
        keys=st.text(min_size=1, max_size=12),
        values=st.one_of(st.integers(-1000, 1000), st.text(max_size=30), st.booleans()),
        max_size=10,
    )
)
def test_property_input_hash_is_order_invariant_sha256(d: dict[str, Any]) -> None:
    reversed_d = dict(reversed(list(d.items())))
    h1 = compute_input_hash(d)
    h2 = compute_input_hash(reversed_d)
    assert h1 == h2
    assert len(h1) == 64


@settings(max_examples=60, deadline=None)
@given(
    in1=st.integers(min_value=0, max_value=500_000),
    in_delta=st.integers(min_value=0, max_value=500_000),
    out1=st.integers(min_value=0, max_value=200_000),
    out_delta=st.integers(min_value=0, max_value=200_000),
)
def test_property_provider_cost_is_non_negative_and_monotonic(
    in1: int, in_delta: int, out1: int, out_delta: int
) -> None:
    c1 = compute_provider_cost_usd("external/text-frontier", _PRICING, input_tokens=in1, output_tokens=out1)
    c2 = compute_provider_cost_usd(
        "external/text-frontier",
        _PRICING,
        input_tokens=in1 + in_delta,
        output_tokens=out1 + out_delta,
    )
    assert c1 >= 0.0
    assert c2 >= c1


def test_llm_router_retries_transient_429_and_503_with_backoff_and_vcr_replay(tmp_path: Path) -> None:
    state = {"calls": 0}

    class _FlakyHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_POST(self) -> None:
            length = int(self.headers.get("Content-Length", "0") or "0")
            if length > 0:
                self.rfile.read(length)
            state["calls"] += 1
            if state["calls"] == 1:
                self.send_response(429)
                self.send_header("Retry-After", "0.05")
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"rate_limited"}')
                return
            if state["calls"] == 2:
                self.send_response(503)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(b'{"error":"service_unavailable"}')
                return
            resp = {"choices": [{"message": {"role": "assistant", "content": "recovered_ok"}}]}
            raw = json.dumps(resp).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)

    srv = HTTPServer(("127.0.0.1", 0), _FlakyHandler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()

    sleeps: list[float] = []
    cassette_path = tmp_path / "llm_vcr.json"
    fake_secret = "sk-vcr-secret-1234567890abcdef"
    try:
        router_record = LLMRouter(
            base_url=f"http://127.0.0.1:{port}/v1",
            model="test-model",
            api_key=fake_secret,
            max_network_retries=2,
            backoff_base_sec=0.1,
            vcr_cassette=cassette_path,
            vcr_mode="auto",
            _sleeper=sleeps.append,
        )
        res = router_record.generate("ping", use_cache=False)
        assert res.text == "recovered_ok"
        assert state["calls"] == 3
        assert len(sleeps) == 2
        assert sleeps[0] == 0.05  # Honored Retry-After header
    finally:
        srv.shutdown()
        srv.server_close()

    # Verify cassette persisted with zero leaked API key
    raw_cassette = cassette_path.read_text(encoding="utf-8")
    assert fake_secret not in raw_cassette

    # Server is now DEAD -> replay strictly offline via VCRCassette at $0
    cassette_replay = VCRCassette(cassette_path, mode="replay")
    router_replay = LLMRouter(
        base_url=f"http://127.0.0.1:{port}/v1",
        model="test-model",
        api_key=fake_secret,
        vcr_cassette=cassette_replay,
        vcr_mode="replay",
    )
    res2 = router_replay.generate("ping", use_cache=False)
    assert res2.text == "recovered_ok"
    assert cassette_replay.hits == 1
    assert state["calls"] == 3  # Zero new network calls
