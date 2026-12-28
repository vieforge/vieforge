"""Zero-Dependency CycloneDX 1.6 SBOM & Compliance Exporter (MIT, 100% Python stdlib).

Generates a spec-compliant CycloneDX 1.6 JSON Software Bill of Materials (SBOM)
combined with VieForge's clean-room license audit (`core/license_audit.py`), so
engineering teams can attach verifiable compliance evidence without installing heavy
third-party SBOM toolchains.
"""

from __future__ import annotations

import importlib.metadata as ilm
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from core.concurrency import atomic_write_json
from core.license_audit import run_license_audit


def _read_project_meta(project_root: Path) -> tuple[str, str, list[str]]:
    name = project_root.name or "vieforge-project"
    version = "0.0.0"
    runtime_deps: list[str] = []
    pyproject = project_root / "pyproject.toml"
    if pyproject.is_file():
        try:
            import tomllib  # Python 3.11+ stdlib

            data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
            proj = data.get("project") if isinstance(data.get("project"), dict) else {}
            if proj.get("name"):
                name = str(proj["name"])
            if proj.get("version"):
                version = str(proj["version"])
            raw_deps = proj.get("dependencies")
            if isinstance(raw_deps, list):
                runtime_deps = [str(d).strip() for d in raw_deps if str(d).strip()]
        except Exception:
            text = pyproject.read_text(encoding="utf-8", errors="ignore")
            for ln in text.splitlines():
                stripped = ln.strip()
                if stripped.startswith("name = "):
                    name = stripped.split("=", 1)[1].strip().strip('"').strip("'")
                elif stripped.startswith("version = "):
                    version = stripped.split("=", 1)[1].strip().strip('"').strip("'")
            m_deps = re.search(r"(?ms)^dependencies\s*=\s*\[(.*?)\]", text)
            if m_deps:
                runtime_deps = [
                    item.strip().strip('"').strip("'")
                    for item in m_deps.group(1).split(",")
                    if item.strip().strip('"').strip("'")
                ]
    return name, version, runtime_deps


def generate_cyclonedx_sbom(
    project_root: Path,
    *,
    include_installed_packages: bool = False,
    tool_version: str = "0.9.4",
) -> dict[str, Any]:
    """Generate a minimal, spec-compliant CycloneDX 1.6 JSON SBOM with license-audit attestation."""
    root = project_root.expanduser().resolve()
    app_name, app_version, runtime_deps = _read_project_meta(root)
    audit = run_license_audit(project_root=root, check_installed_pkgs=include_installed_packages)
    if runtime_deps:
        preview = ", ".join(runtime_deps[:5]) + ("..." if len(runtime_deps) > 5 else "")
        dep_summary = f"{len(runtime_deps)} declared ({preview})"
    else:
        dep_summary = "0 (100% Python stdlib)"

    components: list[dict[str, Any]] = []
    depends_on: list[str] = []
    if include_installed_packages:
        seen: set[str] = set()
        for dist in sorted(ilm.distributions(), key=lambda d: str(d.metadata["Name"] or "").lower()):
            meta: Any = dist.metadata
            pkg_name = str(meta.get("Name") or "").strip()
            pkg_ver = str(dist.version or "0.0.0").strip()
            if not pkg_name or pkg_name.lower() in seen:
                continue
            seen.add(pkg_name.lower())
            purl = f"pkg:pypi/{pkg_name.lower()}@{pkg_ver}"
            lic = str(meta.get("License") or meta.get("License-Expression") or "UNKNOWN").strip()
            if len(lic) > 80:
                lic = lic[:77] + "..."
            components.append(
                {
                    "type": "library",
                    "bom-ref": purl,
                    "name": pkg_name,
                    "version": pkg_ver,
                    "purl": purl,
                    "licenses": [{"license": {"name": lic}}],
                }
            )
            depends_on.append(purl)

    app_ref = f"pkg:pypi/{app_name.lower()}@{app_version}"
    ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
    return {
        "bomFormat": "CycloneDX",
        "specVersion": "1.6",
        "serialNumber": f"urn:uuid:{uuid.uuid4()}",
        "version": 1,
        "metadata": {
            "timestamp": ts,
            "tools": {
                "components": [
                    {
                        "type": "application",
                        "name": "vieforge-sbom",
                        "version": tool_version,
                    }
                ]
            },
            "component": {
                "type": "application",
                "bom-ref": app_ref,
                "name": app_name,
                "version": app_version,
                "licenses": [{"license": {"id": "MIT"}}],
            },
            "properties": [
                {"name": "vieforge:license_audit_passed", "value": str(audit.passed).lower()},
                {"name": "vieforge:scanned_files", "value": str(audit.scanned_files)},
                {"name": "vieforge:license_findings_count", "value": str(len(audit.findings))},
                {"name": "vieforge:core_runtime_dependencies", "value": dep_summary},
            ],
        },
        "components": components,
        "dependencies": [{"ref": app_ref, "dependsOn": depends_on}],
    }


def write_cyclonedx_sbom(
    project_root: Path,
    output_path: Path,
    *,
    include_installed_packages: bool = False,
    tool_version: str = "0.9.4",
) -> dict[str, Any]:
    """Generate and atomically write a CycloneDX 1.6 SBOM JSON file."""
    sbom = generate_cyclonedx_sbom(
        project_root,
        include_installed_packages=include_installed_packages,
        tool_version=tool_version,
    )
    atomic_write_json(output_path, sbom)
    return sbom
