"""Offline $0 tests for VieForge core.vcr_replay & scripts.vcr_cli."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core.vcr_replay import (
    VCRCacheMissError,
    VCRCassette,
    compute_request_fingerprint,
    redact_vcr_secrets,
    verify_cassette_file,
)
from scripts.vcr_cli import main as vcr_cli_main


def test_vcr_record_and_offline_replay_zero_live_calls(tmp_path: Path):
    cassette_path = tmp_path / "demo_cassette.json"
    calls = {"count": 0}

    def live_llm(payload: dict) -> dict:
        calls["count"] += 1
        return {"reply": f"Summary of {payload['text']}", "tokens": 420}

    # 1. Record pass (auto mode)
    rec = VCRCassette(cassette_path, mode="auto")
    wrapped = rec.wrap(live_llm, provider="ollama", model="qwen2.5:7b", estimated_tokens_saved=420)
    out1 = wrapped({"text": "hello world"})
    assert out1["reply"] == "Summary of hello world"
    assert calls["count"] == 1
    assert cassette_path.exists()

    # 2. Strict offline replay pass (0 live calls!)
    rep = VCRCassette(cassette_path, mode="replay")
    out2 = rep.call("ollama", "qwen2.5:7b", {"text": "hello world"}, live_fn=live_llm)
    assert out2 == out1
    assert calls["count"] == 1
    assert rep.hits == 1

    # 3. Unknown prompt in strict replay MUST raise VCRCacheMissError
    with pytest.raises(VCRCacheMissError):
        rep.call("ollama", "qwen2.5:7b", {"text": "unseen prompt"})


def test_vcr_redacts_secrets_and_verifies_clean(tmp_path: Path):
    cassette_path = tmp_path / "redacted.json"
    rec = VCRCassette(cassette_path, mode="record")
    rec.record(
        "openai",
        "gpt-4o",
        {"prompt": "Use key sk-testsecret1234567890abcd", "api_key": "super-secret"},
        {"text": "Bearer eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9"},
        estimated_tokens_saved=800,
    )
    raw = cassette_path.read_text(encoding="utf-8")
    assert "sk-testsecret1234567890abcd" not in raw
    assert "super-secret" not in raw
    assert "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9" not in raw

    report = verify_cassette_file(cassette_path)
    assert report["passed"] is True
    assert report["interaction_count"] == 1
    assert report["secret_leaks_detected"] == []

    # Fingerprint determinism regardless of dict key order, and distinct max_tokens do NOT collide
    fp1 = compute_request_fingerprint("Ollama", "Qwen2.5:7B", {"a": 1, "b": 2, "max_tokens": 128})
    fp2 = compute_request_fingerprint("ollama", "qwen2.5:7b", {"b": 2, "max_tokens": 128, "a": 1})
    fp3 = compute_request_fingerprint("ollama", "qwen2.5:7b", {"a": 1, "b": 2, "max_tokens": 512})
    assert fp1 == fp2
    assert fp1 != fp3

    redacted = redact_vcr_secrets(
        {
            "token": "abc",
            "access_token": "xyz",
            "prompt_tokens": 100,
            "completion_tokens": 50,
            "total_tokens": 150,
            "max_tokens": 384,
            "token_count": 150,
        }
    )
    assert redacted["token"] == "[REDACTED]"
    assert redacted["access_token"] == "[REDACTED]"
    assert redacted["prompt_tokens"] == 100
    assert redacted["completion_tokens"] == 50
    assert redacted["total_tokens"] == 150
    assert redacted["max_tokens"] == 384
    assert redacted["token_count"] == 150


def test_vcr_cli_inspect_and_verify(tmp_path: Path, capsys):
    cassette_path = tmp_path / "cli_cassette.json"
    rec = VCRCassette(cassette_path, mode="record")
    rec.record("local", "qwen2.5:7b", {"q": "ping"}, {"a": "pong"}, estimated_tokens_saved=100)

    assert vcr_cli_main(["inspect", "--cassette", str(cassette_path), "--json"]) == 0
    ins = json.loads(capsys.readouterr().out)
    assert ins["interactions"] == 1
    assert ins["estimated_tokens_saved_per_replay"] == 100

    assert vcr_cli_main(["verify", "--cassette", str(cassette_path)]) == 0
    ver = json.loads(capsys.readouterr().out)
    assert ver["passed"] is True
