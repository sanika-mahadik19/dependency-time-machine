from __future__ import annotations

import json
import logging
from typing import Any
from uuid import UUID

from fastapi import HTTPException
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers.api_compat import match_api_changes
from app.analyzers.graph_builder import (
    build_dependency_graph,
    compute_blast_radius,
    diff_snapshot_graphs,
)
from app.analyzers.pypi_client import compute_outdated_status
from app.analyzers.resolver import ResolutionResult, ResolvedPackage
from app.core.deps import require_repository_access
from app.llm.sanitizer import sanitize_untrusted_text
from app.models.analysis import ApiUsage, VulnerabilityRecord
from app.models.auth import User
from app.models.governance import Approval
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Repository, Snapshot
from app.models.simulation import UpgradeScenario

logger = logging.getLogger(__name__)

CHAT_TOOLS_SPEC: list[dict[str, Any]] = [
    {
        "type": "function",
        "name": "list_repositories",
        "description": "List Python repositories owned by the signed-in user along with latest snapshot status.",
        "parameters": {"type": "object", "properties": {}, "additionalProperties": False},
    },
    {
        "type": "function",
        "name": "get_repository_summary",
        "description": "Retrieve detailed dependency counts, outdated packages, OSV scan status, and recent scenarios for a repository.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "UUID of the repository"},
            },
            "required": ["repository_id"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "get_vulnerabilities",
        "description": "Retrieve actual OSV vulnerability records and scan completeness status across user repositories or one repository.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "Optional repository UUID"},
                "severity": {
                    "type": "string",
                    "enum": ["critical", "high", "medium", "low"],
                    "description": "Optional severity filter",
                },
            },
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "get_dependencies",
        "description": "List resolved direct and transitive dependencies for a repository's latest snapshot.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "UUID of the repository"},
                "only_outdated": {"type": "boolean", "description": "Return only outdated packages"},
            },
            "required": ["repository_id"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "get_dependency_graph_impact",
        "description": "Analyze blast radius, AST code usages, and static API breaking changes if package_name is upgraded.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "UUID of the repository"},
                "package_name": {"type": "string", "description": "Python package name"},
                "target_version": {"type": "string", "description": "Optional target version string"},
            },
            "required": ["repository_id", "package_name"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "compare_snapshots",
        "description": "Compare two historical snapshots of a repository to explain risk trends (defaults to comparing the two most recent snapshots).",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "UUID of the repository"},
                "base_snapshot_id": {"type": "string", "description": "Optional older snapshot UUID"},
                "target_snapshot_id": {"type": "string", "description": "Optional newer snapshot UUID"},
            },
            "required": ["repository_id"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "get_approval_statuses",
        "description": "Retrieve governance approval decisions and scenarios awaiting human sign-off.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "Optional repository UUID"},
            },
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "propose_upgrade_scenario",
        "description": "Propose creating an upgrade scenario for human confirmation before modifying database state.",
        "parameters": {
            "type": "object",
            "properties": {
                "repository_id": {"type": "string", "description": "UUID of the repository"},
                "package_name": {"type": "string", "description": "Package name to upgrade"},
                "target_specifier": {"type": "string", "description": "Target specifier e.g. ==2.32.3"},
                "scenario_name": {"type": "string", "description": "Optional scenario name"},
            },
            "required": ["repository_id", "package_name", "target_specifier"],
            "additionalProperties": False,
        },
    },
    {
        "type": "function",
        "name": "propose_risk_report",
        "description": "Propose generating a formal Repository or Portfolio Risk Report pending user confirmation.",
        "parameters": {
            "type": "object",
            "properties": {
                "report_type": {"type": "string", "enum": ["repository", "portfolio"]},
                "repository_id": {"type": "string", "description": "Required when report_type is repository"},
            },
            "required": ["report_type"],
            "additionalProperties": False,
        },
    },
]

ALLOWLISTED_CHAT_TOOLS: frozenset[str] = frozenset(
    str(spec["name"]) for spec in CHAT_TOOLS_SPEC if isinstance(spec, dict) and spec.get("name")
)


def _user_repos(db: Session, current_user: User, repo_id: UUID | None = None) -> list[Repository]:
    if repo_id is not None:
        return [require_repository_access(db, repo_id, current_user)]
    stmt = select(Repository)
    if current_user.role != "admin":
        stmt = stmt.where(Repository.owner_id == current_user.id)
    return list(db.scalars(stmt.order_by(Repository.created_at.desc())).all())


def _latest_snapshot(db: Session, repo_id: UUID) -> Snapshot | None:
    return db.scalar(
        select(Snapshot)
        .where(Snapshot.repository_id == repo_id)
        .order_by(Snapshot.created_at.desc())
        .limit(1)
    )


def _tool_list_repositories(db: Session, current_user: User, _args: dict[str, Any]) -> dict[str, Any]:
    repos = _user_repos(db, current_user)
    items = []
    for r in repos[:25]:
        snap = _latest_snapshot(db, r.id)
        stats = snap.stats if snap else {}
        items.append(
            {
                "id": str(r.id),
                "name": sanitize_untrusted_text(r.name, max_chars=120),
                "source_type": r.source_type,
                "python_version": r.python_version,
                "latest_snapshot_id": str(snap.id) if snap else None,
                "latest_commit": snap.commit_sha[:10] if snap else None,
                "total_dependencies": stats.get("node_count", 0),
                "vulnerability_count": stats.get("vulnerability_count", 0),
                "osv_scan_status": stats.get("vulnerability_data_status", "not_requested"),
            }
        )
    return {"repository_count": len(repos), "repositories": items}


def _tool_get_repository_summary(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    repo_id = UUID(str(args["repository_id"]))
    repo = require_repository_access(db, repo_id, current_user)
    snap = _latest_snapshot(db, repo.id)
    if snap is None:
        return {
            "repository_id": str(repo.id),
            "name": sanitize_untrusted_text(repo.name, max_chars=120),
            "has_snapshots": False,
            "message": "Repository is registered but has no completed snapshot yet.",
        }

    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all())
    outdated = []
    for n in nodes:
        latest_ver, is_outdated = compute_outdated_status(n.resolved_version, n.pypi_metadata)
        if n.is_direct and is_outdated:
            outdated.append({"name": n.name, "current": n.resolved_version, "latest": latest_ver})

    node_ids = [n.id for n in nodes]
    vulns = (
        list(db.scalars(select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(node_ids))).all())
        if node_ids
        else []
    )
    sev_counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if sev in sev_counts:
            sev_counts[sev] += 1

    scenarios = list(
        db.scalars(
            select(UpgradeScenario)
            .where(UpgradeScenario.repository_id == repo.id)
            .order_by(UpgradeScenario.created_at.desc())
            .limit(5)
        ).all()
    )
    return {
        "repository_id": str(repo.id),
        "name": sanitize_untrusted_text(repo.name, max_chars=120),
        "source_type": repo.source_type,
        "python_version": repo.python_version,
        "latest_snapshot_id": str(snap.id),
        "commit_sha": snap.commit_sha,
        "manifests": list((snap.manifest_hashes or {}).keys()),
        "total_dependencies": len(nodes),
        "direct_dependencies": sum(1 for n in nodes if n.is_direct),
        "transitive_dependencies": sum(1 for n in nodes if not n.is_direct),
        "outdated_direct_count": len(outdated),
        "outdated_direct_sample": outdated[:10],
        "vulnerability_count": len(vulns),
        "severity_counts": sev_counts,
        "osv_scan_status": (snap.stats or {}).get("vulnerability_data_status", "not_requested"),
        "recent_scenarios": [
            {
                "id": str(s.id),
                "name": sanitize_untrusted_text(s.name, max_chars=120),
                "status": s.status.value if hasattr(s.status, "value") else str(s.status),
                "static_risk_level": s.static_risk_level.value if s.static_risk_level else None,
                "observed_risk_level": s.observed_risk_level.value if s.observed_risk_level else None,
            }
            for s in scenarios
        ],
    }


def _tool_get_vulnerabilities(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    raw_repo = args.get("repository_id")
    repo_id = UUID(str(raw_repo)) if raw_repo else None
    sev_filter = str(args.get("severity") or "").strip().lower() or None

    repos = _user_repos(db, current_user, repo_id)
    if not repos:
        return {"items": [], "scan_summary": {"complete": 0, "incomplete_or_unavailable": 0}}

    repo_map = {r.id: r for r in repos}
    latest_snaps = [s for r in repos if (s := _latest_snapshot(db, r.id)) is not None]
    complete = sum(
        1 for s in latest_snaps if (s.stats or {}).get("vulnerability_data_status") == "available"
    )
    incomplete = len(latest_snaps) - complete
    snap_map = {s.id: s for s in latest_snaps}

    nodes = (
        list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id.in_(list(snap_map.keys())))).all())
        if snap_map
        else []
    )
    node_map = {n.id: n for n in nodes}
    vulns = (
        list(
            db.scalars(
                select(VulnerabilityRecord)
                .where(VulnerabilityRecord.package_node_id.in_(list(node_map.keys())))
                .order_by(VulnerabilityRecord.retrieved_at.desc())
            ).all()
        )
        if node_map
        else []
    )

    items = []
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if sev_filter and sev != sev_filter:
            continue
        node = node_map.get(v.package_node_id) if v.package_node_id else None
        snap = snap_map.get(node.snapshot_id) if node else None
        repo = repo_map.get(snap.repository_id) if snap else None
        items.append(
            {
                "advisory_id": v.advisory_id,
                "package_name": v.package_name,
                "installed_version": node.resolved_version if node else None,
                "severity": sev,
                "cvss_score": float(v.cvss_score) if v.cvss_score is not None else None,
                "fixed_versions": v.fixed_versions,
                "summary": sanitize_untrusted_text(v.summary, max_chars=300),
                "repository_name": sanitize_untrusted_text(repo.name, max_chars=80) if repo else "",
            }
        )
        if len(items) >= 25:
            break

    return {
        "total_matching": len(items),
        "items": items,
        "scan_summary": {
            "snapshots_checked": len(latest_snaps),
            "complete_scans": complete,
            "incomplete_or_not_requested_scans": incomplete,
        },
    }


def _tool_get_dependencies(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    repo_id = UUID(str(args["repository_id"]))
    only_outdated = bool(args.get("only_outdated", False))
    repo = require_repository_access(db, repo_id, current_user)
    snap = _latest_snapshot(db, repo.id)
    if snap is None:
        return {"repository_name": repo.name, "packages": [], "message": "No snapshots yet."}

    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all())
    packages = []
    for n in nodes:
        latest_ver, is_outdated = compute_outdated_status(n.resolved_version, n.pypi_metadata)
        if only_outdated and not is_outdated:
            continue
        packages.append(
            {
                "name": n.name,
                "resolved_version": n.resolved_version,
                "latest_version": latest_ver,
                "is_outdated": is_outdated,
                "is_direct": n.is_direct,
                "depth": n.depth,
            }
        )
    packages.sort(key=lambda item: (not item["is_direct"], item["name"]))
    return {
        "repository_name": sanitize_untrusted_text(repo.name, max_chars=80),
        "snapshot_id": str(snap.id),
        "total_count": len(packages),
        "packages": packages[:40],
    }


def _tool_get_dependency_graph_impact(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    repo_id = UUID(str(args["repository_id"]))
    norm_pkg = canonicalize_name(str(args["package_name"]))
    target_version = str(args.get("target_version") or "").strip() or None
    repo = require_repository_access(db, repo_id, current_user)
    snap = _latest_snapshot(db, repo.id)
    if snap is None:
        return {"error": "Repository has no snapshots yet."}

    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all())
    node = next((n for n in nodes if n.name == norm_pkg), None)
    if node is None:
        return {"error": f"Package '{norm_pkg}' is not in latest snapshot."}

    edges = list(db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snap.id)).all())
    id_to_name = {n.id: n.name for n in nodes}
    res = ResolutionResult(
        success=True,
        packages={
            n.name: ResolvedPackage(
                name=n.name,
                version=n.resolved_version,
                is_direct=n.is_direct,
                specifier=n.specifier or "",
            )
            for n in nodes
        },
        edges=[
            (
                id_to_name.get(e.parent_node_id) if e.parent_node_id else None,
                id_to_name[e.child_node_id],
                e.constraint_expr,
            )
            for e in edges
            if e.child_node_id in id_to_name
        ],
    )
    blast = compute_blast_radius(build_dependency_graph(res).graph, [norm_pkg])
    latest_ver, is_outdated = compute_outdated_status(node.resolved_version, node.pypi_metadata)
    compare_to = target_version or latest_ver

    usages = list(
        db.scalars(
            select(ApiUsage).where(
                ApiUsage.snapshot_id == snap.id,
                ApiUsage.package_name == norm_pkg,
            )
        ).all()
    )
    usage_dicts = [
        {
            "id": str(u.id),
            "package_name": u.package_name,
            "file_path": u.file_path,
            "line_number": u.line_number,
            "symbol_path": u.symbol_path,
            "snippet": sanitize_untrusted_text(u.snippet, max_chars=200),
        }
        for u in usages
    ]
    matched = match_api_changes(usage_dicts, norm_pkg, node.resolved_version, compare_to)
    vulns = list(
        db.scalars(
            select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id == node.id)
        ).all()
    )

    return {
        "package_name": norm_pkg,
        "current_version": node.resolved_version,
        "latest_version": latest_ver,
        "is_outdated": is_outdated,
        "is_direct": node.is_direct,
        "direct_dependents": blast.get("direct_dependents", []),
        "upstream_packages": blast.get("upstream_packages", []),
        "ast_usage_count": len(usages),
        "ast_usage_files": sorted({u.file_path for u in usages})[:10],
        "potential_breaking_api_matches": [
            {
                "symbol": m["change"].symbol_path,
                "change_type": m["change"].change_type,
                "introduced_in": m["change"].introduced_in_version,
                "file": f"{m['usage']['file_path']}:{m['usage']['line_number']}",
                "details": sanitize_untrusted_text(m["change"].details, max_chars=240),
            }
            for m in matched[:10]
        ],
        "current_advisories": [
            {
                "advisory_id": v.advisory_id,
                "severity": v.severity.value if hasattr(v.severity, "value") else str(v.severity),
                "fixed_versions": v.fixed_versions,
            }
            for v in vulns
        ],
    }


def _tool_compare_snapshots(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    repo_id = UUID(str(args["repository_id"]))
    repo = require_repository_access(db, repo_id, current_user)
    snapshots = list(
        db.scalars(
            select(Snapshot)
            .where(Snapshot.repository_id == repo.id)
            .order_by(Snapshot.created_at.desc())
            .limit(10)
        ).all()
    )
    if len(snapshots) < 2 and not (args.get("base_snapshot_id") and args.get("target_snapshot_id")):
        return {
            "repository_name": sanitize_untrusted_text(repo.name, max_chars=80),
            "snapshot_count": len(snapshots),
            "comparable": False,
            "message": "Only one snapshot exists so far; create a second snapshot or commit to compare trends over time.",
        }

    target_id = UUID(str(args["target_snapshot_id"])) if args.get("target_snapshot_id") else snapshots[0].id
    base_id = UUID(str(args["base_snapshot_id"])) if args.get("base_snapshot_id") else snapshots[1].id

    def _load(snap_id: UUID):
        nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap_id)).all()
        id_to_name = {n.id: n.name for n in nodes}
        node_map = {n.name: {"resolved_version": n.resolved_version} for n in nodes}
        edges = db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snap_id)).all()
        edge_set = {
            (id_to_name.get(e.parent_node_id) if e.parent_node_id else None, id_to_name[e.child_node_id], e.constraint_expr)
            for e in edges
            if e.child_node_id in id_to_name
        }
        return node_map, edge_set

    b_snap = db.get(Snapshot, base_id)
    t_snap = db.get(Snapshot, target_id)
    if not b_snap or not t_snap or b_snap.repository_id != repo.id or t_snap.repository_id != repo.id:
        return {"error": "Snapshots must belong to the requested repository."}

    b_nodes, b_edges = _load(base_id)
    t_nodes, t_edges = _load(target_id)
    diff = diff_snapshot_graphs(b_nodes, t_nodes, b_edges, t_edges)
    b_vulns = int((b_snap.stats or {}).get("vulnerability_count", 0))
    t_vulns = int((t_snap.stats or {}).get("vulnerability_count", 0))
    return {
        "comparable": True,
        "base_commit": b_snap.commit_sha[:10],
        "target_commit": t_snap.commit_sha[:10],
        "base_vulnerability_count": b_vulns,
        "target_vulnerability_count": t_vulns,
        "added": diff.added[:15],
        "removed": diff.removed[:15],
        "upgraded": diff.upgraded[:15],
        "downgraded": diff.downgraded[:15],
        "unchanged_count": diff.unchanged_count,
    }


def _tool_get_approval_statuses(
    db: Session, current_user: User, args: dict[str, Any]
) -> dict[str, Any]:
    raw_repo = args.get("repository_id")
    repos = _user_repos(db, current_user, UUID(str(raw_repo)) if raw_repo else None)
    if not repos:
        return {"pending_count": 0, "decisions": []}
    repo_ids = [r.id for r in repos]
    repo_names = {r.id: r.name for r in repos}
    scenarios = list(
        db.scalars(
            select(UpgradeScenario)
            .where(UpgradeScenario.repository_id.in_(repo_ids))
            .order_by(UpgradeScenario.created_at.desc())
        ).all()
    )
    sc_ids = [s.id for s in scenarios]
    decisions = (
        list(
            db.scalars(
                select(Approval)
                .where(Approval.scenario_id.in_(sc_ids))
                .order_by(Approval.approved_at.desc())
            ).all()
        )
        if sc_ids
        else []
    )
    decided_ids = {d.scenario_id for d in decisions}
    pending = [
        {
            "scenario_id": str(s.id),
            "name": sanitize_untrusted_text(s.name, max_chars=120),
            "repository_name": sanitize_untrusted_text(repo_names.get(s.repository_id, ""), max_chars=80),
            "status": s.status.value if hasattr(s.status, "value") else str(s.status),
        }
        for s in scenarios
        if s.id not in decided_ids
    ]
    return {
        "pending_approvals": pending[:10],
        "recent_decisions": [
            {
                "scenario_id": str(d.scenario_id),
                "status": d.status,
                "approved_by": d.approved_by,
                "comment": sanitize_untrusted_text(d.reviewer_comment, max_chars=200),
                "approved_at": d.approved_at.isoformat(),
            }
            for d in decisions[:10]
        ],
    }


def _tool_propose_upgrade_scenario(
    db: Session,
    current_user: User,
    args: dict[str, Any],
    pending_actions: list[dict[str, Any]],
) -> dict[str, Any]:
    repo_id = UUID(str(args["repository_id"]))
    repo = require_repository_access(db, repo_id, current_user)
    snap = _latest_snapshot(db, repo.id)
    if snap is None:
        return {"error": "Cannot create upgrade scenario before repository has an ingested snapshot."}

    pkg_raw = str(args["package_name"]).strip()
    spec_raw = str(args["target_specifier"]).strip()
    if spec_raw and spec_raw[0].isdigit():
        spec_raw = f"=={spec_raw}"
    try:
        req = Requirement(f"{pkg_raw}{spec_raw}")
    except InvalidRequirement:
        return {"error": f"Invalid package constraint '{pkg_raw}{spec_raw}'."}

    norm_pkg = canonicalize_name(req.name)
    norm_spec = str(req.specifier)
    sc_name = sanitize_untrusted_text(
        str(args.get("scenario_name") or f"Upgrade {norm_pkg} {norm_spec}"),
        max_chars=120,
    )
    action = {
        "action_type": "create_scenario",
        "title": f"Create Upgrade Scenario: {norm_pkg} {norm_spec}",
        "description": f"Run static compatibility and dependency resolution on {repo.name} ({snap.commit_sha[:8]}).",
        "params": {
            "repository_id": str(repo.id),
            "base_snapshot_id": str(snap.id),
            "package_name": norm_pkg,
            "target_specifier": norm_spec,
            "scenario_name": sc_name,
        },
    }
    pending_actions.append(action)
    return {
        "requires_confirmation": True,
        "proposed_action": action,
        "note": "Present this action card to the user for explicit confirmation.",
    }


def _tool_propose_risk_report(
    db: Session,
    current_user: User,
    args: dict[str, Any],
    pending_actions: list[dict[str, Any]],
) -> dict[str, Any]:
    report_type = str(args.get("report_type") or "portfolio")
    if report_type not in {"repository", "portfolio"}:
        return {"error": "report_type must be 'repository' or 'portfolio'."}

    repo_id_str: str | None = None
    label = "Portfolio Risk Report (All Repositories)"
    if report_type == "repository":
        raw_repo = args.get("repository_id")
        if not raw_repo:
            return {"error": "repository_id is required for a repository risk report."}
        repo = require_repository_access(db, UUID(str(raw_repo)), current_user)
        if _latest_snapshot(db, repo.id) is None:
            return {"error": "Repository has no ingested snapshots yet."}
        repo_id_str = str(repo.id)
        label = f"Repository Risk Report: {sanitize_untrusted_text(repo.name, max_chars=80)}"

    action = {
        "action_type": "generate_report",
        "title": f"Generate {label}",
        "description": "Compile real snapshot, OSV vulnerability, outdated dependency, and scenario evidence into a downloadable PDF/Markdown report.",
        "params": {
            "report_type": report_type,
            "repository_id": repo_id_str,
        },
    }
    pending_actions.append(action)
    return {
        "requires_confirmation": True,
        "proposed_action": action,
        "note": "Present this action card to the user for explicit confirmation.",
    }


def execute_chat_tool(
    db: Session,
    current_user: User,
    tool_name: str,
    arguments: dict[str, Any],
    pending_actions: list[dict[str, Any]],
) -> str:
    """Validate and execute one allowlisted backend tool strictly scoped to `current_user`."""
    safe_tool_name = sanitize_untrusted_text(str(tool_name or ""), max_chars=80)
    if not isinstance(tool_name, str) or tool_name not in ALLOWLISTED_CHAT_TOOLS:
        return json.dumps({"error": f"Unknown tool: {safe_tool_name}"})
    if not isinstance(arguments, dict):
        return json.dumps({"error": "Tool arguments must be a JSON object."})

    try:
        if tool_name == "list_repositories":
            out = _tool_list_repositories(db, current_user, arguments)
        elif tool_name == "get_repository_summary":
            out = _tool_get_repository_summary(db, current_user, arguments)
        elif tool_name == "get_vulnerabilities":
            out = _tool_get_vulnerabilities(db, current_user, arguments)
        elif tool_name == "get_dependencies":
            out = _tool_get_dependencies(db, current_user, arguments)
        elif tool_name == "get_dependency_graph_impact":
            out = _tool_get_dependency_graph_impact(db, current_user, arguments)
        elif tool_name == "compare_snapshots":
            out = _tool_compare_snapshots(db, current_user, arguments)
        elif tool_name == "get_approval_statuses":
            out = _tool_get_approval_statuses(db, current_user, arguments)
        elif tool_name == "propose_upgrade_scenario":
            out = _tool_propose_upgrade_scenario(db, current_user, arguments, pending_actions)
        elif tool_name == "propose_risk_report":
            out = _tool_propose_risk_report(db, current_user, arguments, pending_actions)
        else:
            out = {"error": f"Unknown tool: {safe_tool_name}"}
    except HTTPException as exc:
        logger.warning(
            "Chat tool %s denied/failed (HTTP %s).",
            safe_tool_name,
            exc.status_code,
        )
        if exc.status_code == 403:
            out = {"error": "Access denied to the requested repository or resource."}
        elif exc.status_code == 404:
            out = {"error": "The requested repository or resource was not found."}
        else:
            out = {"error": "The requested tool could not complete the operation."}
    except KeyError:
        logger.warning("Chat tool %s missing required argument.", safe_tool_name)
        out = {"error": "Missing required tool parameter."}
    except ValueError:
        logger.warning("Chat tool %s received invalid parameter value.", safe_tool_name)
        out = {"error": "Invalid parameter or identifier format."}
    except Exception as exc:
        logger.warning(
            "Chat tool %s failed with an unexpected internal error (%s).",
            safe_tool_name,
            type(exc).__name__,
        )
        out = {"error": "The requested tool encountered an internal error."}

    return json.dumps(out, default=str)
