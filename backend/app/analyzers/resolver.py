from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

from app.analyzers.manifest_parser import ParsedRequirement


@dataclass
class ResolvedPackage:
    """A resolved package version and its declared transitive dependencies."""

    name: str
    version: str | None
    requires_dist: list[str] = field(default_factory=list)
    is_direct: bool = False
    specifier: str = ""
    source: str = "pypi"


@dataclass
class ResolutionResult:
    """Output of dry-run package resolution."""

    success: bool
    packages: dict[str, ResolvedPackage] = field(default_factory=dict)
    edges: list[tuple[str | None, str, str]] = field(default_factory=list)  # (parent, child, expr)
    conflicts: list[str] = field(default_factory=list)
    raw_stderr: str = ""


def _build_direct_only_fallback(
    requirements: list[ParsedRequirement],
    stderr: str,
) -> ResolutionResult:
    """Extract pinned direct versions even when offline or pip dry-run cannot reach PyPI."""
    packages: dict[str, ResolvedPackage] = {}
    edges: list[tuple[str | None, str, str]] = []
    for req in requirements:
        if req.is_optional:
            continue
        pinned = None
        if req.specifier.startswith("=="):
            pinned = req.specifier[2:].split(",")[0].strip()
        if req.name not in packages:
            packages[req.name] = ResolvedPackage(
                name=req.name,
                version=pinned,
                is_direct=True,
                specifier=req.specifier,
                source="manifest_only",
            )
            edges.append((None, req.name, req.specifier))
    return ResolutionResult(
        success=False,
        packages=packages,
        edges=edges,
        conflicts=[stderr.strip()] if stderr.strip() else [],
        raw_stderr=stderr,
    )


def parse_pip_report_json(
    report_payload: dict,
    direct_reqs: list[ParsedRequirement],
) -> ResolutionResult:
    """Convert `pip install --dry-run --report -` JSON output into ResolvedPackages + edges."""
    direct_map = {r.name: r for r in direct_reqs if not r.is_optional}
    packages: dict[str, ResolvedPackage] = {}
    edges: list[tuple[str | None, str, str]] = []

    for item in report_payload.get("install", []):
        meta = item.get("metadata", {})
        raw_name = meta.get("name")
        if not raw_name:
            continue
        name = canonicalize_name(raw_name)
        version = meta.get("version")
        requires_dist = [str(r) for r in meta.get("requires_dist", []) or []]
        direct_req = direct_map.get(name)
        packages[name] = ResolvedPackage(
            name=name,
            version=str(version) if version else None,
            requires_dist=requires_dist,
            is_direct=direct_req is not None,
            specifier=direct_req.specifier if direct_req else "",
            source="pypi",
        )

    for req in direct_map.values():
        if req.name not in packages:
            packages[req.name] = ResolvedPackage(
                name=req.name,
                version=None,
                is_direct=True,
                specifier=req.specifier,
                source="manifest_only",
            )
        edges.append((None, req.name, req.specifier))

    for parent_name, pkg in packages.items():
        for raw_dep in pkg.requires_dist:
            try:
                dep = Requirement(raw_dep)
            except Exception:
                continue
            if dep.marker and not dep.marker.evaluate():
                continue
            child_name = canonicalize_name(dep.name)
            if child_name in packages:
                edges.append((parent_name, child_name, str(dep.specifier)))

    return ResolutionResult(success=True, packages=packages, edges=edges)


def resolve_requirements(
    requirements: list[ParsedRequirement],
    *,
    allow_network: bool = True,
    timeout_seconds: int = 90,
) -> ResolutionResult:
    """Resolve direct + transitive dependencies via `pip install --dry-run --report -`."""
    non_optional = [r for r in requirements if not r.is_optional]
    if not non_optional:
        return ResolutionResult(success=True)

    if not allow_network:
        return _build_direct_only_fallback(non_optional, "Network resolution disabled")

    lines = [
        f"{r.name}{'[' + ','.join(r.extras) + ']' if r.extras else ''}{r.specifier}"
        for r in non_optional
    ]

    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False, encoding="utf-8") as tmp:
        tmp.write("\n".join(lines) + "\n")
        req_path = Path(tmp.name)

    try:
        proc = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip",
                "install",
                "--dry-run",
                "--ignore-installed",
                "--report",
                "-",
                "-r",
                str(req_path),
            ],
            capture_output=True,
            text=True,
            timeout=timeout_seconds,
            check=False,
        )
    except Exception as exc:
        return _build_direct_only_fallback(non_optional, str(exc))
    finally:
        req_path.unlink(missing_ok=True)

    if proc.returncode != 0:
        return _build_direct_only_fallback(non_optional, proc.stderr or proc.stdout)

    try:
        payload = json.loads(proc.stdout)
    except json.JSONDecodeError as exc:
        return _build_direct_only_fallback(non_optional, f"Failed to parse pip report: {exc}")

    return parse_pip_report_json(payload, non_optional)
