"""Shared pytest isolation fixtures to prevent tests from polluting real workspace telemetry logs."""

from __future__ import annotations

from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def _isolate_bridge_offload_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect default ExtensionBridge offload logs & disable live audit writes during pytest runs."""
    monkeypatch.setenv("TIERFORGE_BRIDGE_OFFLOAD_LOG", str(tmp_path / "test_bridge_offload.jsonl"))
    monkeypatch.setenv("TIERFORGE_DISABLE_LIVE_AUDIT_LOG", "1")
