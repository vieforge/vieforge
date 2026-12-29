"""Unit tests for MCP worker tool functions and install_skill.py absolute-path generator."""

from __future__ import annotations

import json
import sys
from pathlib import Path

from scripts.install_skill import (
    build_claude_cli_command,
    build_mcp_snippet,
    build_vscode_mcp_snippet,
    install_skill,
    resolve_target_dir,
)
from scripts.mcp_server import (
    tool_estimate_batch_dry_run,
    tool_get_job_summary,
    tool_run_local_batch,
    tool_run_trimmed_command,
)


def test_mcp_worker_tools_batch_resume_and_trim(tmp_path: Path) -> None:
    db_path = tmp_path / "mcp_state.db"
    items = [
        {"id": "a1", "text": "Server latency spiked"},
        {"id": "a2", "text": "Database backup succeeded"},
    ]

    # Run 1 (mock local batch)
    res1 = json.loads(
        tool_run_local_batch(
            job_id="mcp_job",
            items_json=json.dumps(items),
            mock=True,
            db_path=str(db_path),
        )
    )
    assert res1["summary"]["done"] == 2
    assert res1["processed_this_run"] == 2
    assert res1["savings_receipt"]["actual_usd"] == 0.0

    # Run 2 (same items -> 100% skipped from checkpoint at $0)
    res2 = json.loads(
        tool_run_local_batch(
            job_id="mcp_job",
            items_json=json.dumps(items),
            mock=True,
            db_path=str(db_path),
        )
    )
    assert res2["processed_this_run"] == 0
    assert res2["skipped_from_checkpoint"] == 2

    summary = json.loads(tool_get_job_summary("mcp_job", db_path=str(db_path)))
    assert summary["done"] == 2

    est = json.loads(tool_estimate_batch_dry_run("external/media-render-unit", item_count=10))
    assert est["estimated_base_usd"] == 0.8

    cmd_res = json.loads(tool_run_trimmed_command(f'"{sys.executable}" -c "print(123)"'))
    assert cmd_res["returncode"] == 0
    assert "123" in cmd_res["stdout_trimmed"]


def test_install_skill_and_absolute_mcp_snippet(tmp_path: Path) -> None:
    snippet = build_mcp_snippet()
    srv = snippet["mcpServers"]["tierforge-worker"]
    assert Path(srv["command"]).is_absolute()
    assert Path(srv["args"][0]).is_absolute()
    assert srv["args"][0].endswith("mcp_server.py")

    vscode = build_vscode_mcp_snippet()
    assert vscode["servers"]["tierforge-worker"]["type"] == "stdio"
    claude_cmd = build_claude_cli_command()
    assert claude_cmd.startswith("claude mcp add tierforge-worker -e ")
    assert claude_cmd.index("tierforge-worker") < claude_cmd.index(" -e ") < claude_cmd.index(" -- ")
    assert "-e PYTHONUTF8=1" in claude_cmd
    assert "-e PYTHONIOENCODING=utf-8" in claude_cmd
    assert "-e TIERFORGE_LLM_BASE_URL=" in claude_cmd
    assert "-e TIERFORGE_LLM_MODEL=qwen2.5:7b" in claude_cmd
    assert "-e TIERFORGE_OLLAMA_KEEP_ALIVE=0" in claude_cmd
    assert "-e TIERFORGE_STATE_DB=" in claude_cmd
    assert resolve_target_dir("codeium", home=tmp_path) == resolve_target_dir("windsurf", home=tmp_path)
    assert resolve_target_dir("claudecode", home=tmp_path) == resolve_target_dir("claude", home=tmp_path)
    assert resolve_target_dir("copilot", home=tmp_path) == resolve_target_dir("vscode", home=tmp_path)
    assert (Path(__file__).resolve().parent.parent / "CLAUDE.md").read_text(encoding="utf-8").startswith("@AGENTS.md")

    dest = tmp_path / "three-tier-orchestrator"
    copied = install_skill(dest, dry_run=False)
    assert len(copied) >= 3
    assert (dest / "SKILL.md").is_file()

    import subprocess

    repo_root = Path(__file__).resolve().parent.parent
    h_skill = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "install_skill.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert h_skill.returncode == 0
    assert "VieForge" in h_skill.stdout and "vscode/copilot" in h_skill.stdout

    h_setup = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "quick_setup.py"), "--help"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert h_setup.returncode == 0 and "VieForge" in h_setup.stdout

    from scripts.install_skill import main as install_skill_main

    custom_parent = tmp_path / "custom_skill_parent"
    assert install_skill_main(["--target", "antigravity", "--custom-dir", str(custom_parent), "--dry-run"]) == 0
    assert not (custom_parent / "three-tier-orchestrator").exists()
    assert install_skill_main(["--target", "antigravity", "--custom-dir", str(custom_parent)]) == 0
    assert (custom_parent / "three-tier-orchestrator" / "SKILL.md").is_file()

    # P2-02: --project maps into the IDE skill subdir and --target all --project resolves real target labels
    proj_dir = tmp_path / "ide_project_repo"
    (proj_dir / ".claude").mkdir(parents=True)
    assert install_skill_main(["--target", "claude", "--project", str(proj_dir), "--dry-run"]) == 0
    assert not (proj_dir / ".claude" / "skills" / "three-tier-orchestrator").exists()
    assert install_skill_main(["--target", "claude", "--project", str(proj_dir)]) == 0
    assert (proj_dir / ".claude" / "skills" / "three-tier-orchestrator" / "SKILL.md").is_file()
    assert not (proj_dir / "three-tier-orchestrator").exists()

    proj_all_dir = tmp_path / "ide_project_all"
    (proj_all_dir / ".cursor").mkdir(parents=True)
    r_all = subprocess.run(
        [sys.executable, str(repo_root / "scripts" / "install_skill.py"), "--target", "all", "--project", str(proj_all_dir), "--dry-run"],
        capture_output=True,
        text=True,
        check=False,
        timeout=15,
    )
    assert r_all.returncode == 0
    assert "[all]" not in r_all.stdout
    assert "[cursor]" in r_all.stdout
    assert str(proj_all_dir / ".cursor" / "skills" / "three-tier-orchestrator") in r_all.stdout


def test_release_version_sync_and_website_seo_assets() -> None:
    import re

    import core

    repo_root = Path(__file__).resolve().parent.parent
    pyproject_text = (repo_root / "pyproject.toml").read_text(encoding="utf-8")
    m = re.search(r'^version\s*=\s*"([^"]+)"', pyproject_text, re.MULTILINE)
    assert m is not None
    assert m.group(1) == core.__version__

    website_dir = repo_root / "website"
    index_html = (website_dir / "index.html").read_text(encoding="utf-8")
    assert "https://vieforge.dev/assets/og-card.png" in index_html
    assert 'name="twitter:card"' in index_html
    assert "application/ld+json" in index_html
    assert 'hreflang="vi"' in index_html
    assert "FAQPage" in index_html
    ld_blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', index_html, re.S)
    assert len(ld_blocks) == 2
    ld_types = {json.loads(b)["@type"] for b in ld_blocks}
    assert ld_types == {"SoftwareApplication", "FAQPage"}
    assert (website_dir / "_headers").is_file()
    assert (website_dir / "404.html").is_file()
    assert (website_dir / "robots.txt").is_file()
    assert (website_dir / "sitemap.xml").is_file()
    og_png = website_dir / "assets" / "og-card.png"
    assert og_png.is_file()
    assert og_png.stat().st_size > 10_000
