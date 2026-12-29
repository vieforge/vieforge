"""Registry & distribution manifest tests (Glama + Official MCP Registry + Dockerfile)."""

from __future__ import annotations

import json
from pathlib import Path

from core import __version__

REPO_ROOT = Path(__file__).resolve().parent.parent


def test_glama_manifest_valid_and_has_maintainer() -> None:
    path = REPO_ROOT / "glama.json"
    assert path.is_file(), "glama.json must exist at repository root for Glama ownership & A-grade evaluation"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data.get("$schema") == "https://glama.ai/mcp/schemas/server.json"
    maintainers = data.get("maintainers")
    assert isinstance(maintainers, list) and len(maintainers) >= 1
    assert "vieforgedev" in maintainers


def test_official_mcp_registry_server_json_matches_version_and_readme() -> None:
    path = REPO_ROOT / "server.json"
    assert path.is_file(), "server.json must exist at repository root for Official MCP Registry"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert data.get("name") == "io.github.vieforge/vieforge"
    assert data.get("version") == __version__
    desc = str(data.get("description") or "")
    assert 1 <= len(desc) <= 100, f"Official MCP Registry schema requires description <= 100 chars, got {len(desc)}"
    pkgs = data.get("packages") or []
    assert any(
        p.get("registryType") == "pypi"
        and p.get("identifier") == "vieforge"
        and p.get("version") == __version__
        and (p.get("transport") or {}).get("type") == "stdio"
        and any(a.get("type") == "positional" and a.get("value") == "mcp" for a in (p.get("packageArguments") or []))
        for p in pkgs
    )
    readme = (REPO_ROOT / "README.md").read_text(encoding="utf-8")
    assert "<!-- mcp-name: io.github.vieforge/vieforge -->" in readme
    assert "https://glama.ai/mcp/servers/vieforge/vieforge" in readme


def test_dockerfile_non_root_and_mcp_entrypoint() -> None:
    dockerfile = (REPO_ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "USER vieforge" in dockerfile
    assert 'ENTRYPOINT ["vieforge"]' in dockerfile
    assert 'CMD ["mcp"]' in dockerfile
