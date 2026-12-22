from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analyzers.api_compat import match_api_changes
from app.analyzers.graph_builder import (
    build_dependency_graph,
    compute_blast_radius,
    diff_snapshot_graphs,
)
from app.analyzers.pypi_client import compute_outdated_status, fetch_pypi_package_info
from app.analyzers.resolver import ResolutionResult, ResolvedPackage
from app.core.deps import (
    get_current_user,
    require_repository_access,
    require_snapshot_access,
)
from app.db.session import get_db
from app.models.analysis import ApiUsage, VulnerabilityRecord
from app.models.auth import User
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Repository, Snapshot
from app.schemas.common import PaginatedResponse
from app.schemas.repository import SnapshotSummary
from app.schemas.snapshot import (
    ApiUsageDTO,
    DependencyEdgeDTO,
    GraphResponse,
    PackageNodeDTO,
    PackageVersionComparison,
    SnapshotDiffResponse,
    VulnerabilityDTO,
)

router = APIRouter()


def _advisory_links(advisory_id: str, aliases: list[str]) -> list[dict[str, str]]:
    links = [{"label": advisory_id, "url": f"https://osv.dev/vulnerability/{advisory_id}"}]
    for alias in aliases[:4]:
        if alias.startswith("CVE-"):
            links.append({"label": alias, "url": f"https://nvd.nist.gov/vuln/detail/{alias}"})
        elif alias.startswith("GHSA-"):
            links.append({"label": alias, "url": f"https://github.com/advisories/{alias}"})
    return links


def _risk_category_for_severity(sev: str) -> str:
    s = sev.lower()
    if s == "critical":
        return "Critical Risk"
    if s == "high":
        return "High Risk"
    if s == "medium":
        return "Medium Risk"
    return "Low Risk"


@router.get("/vulnerabilities")
def list_portfolio_vulnerabilities(
    severity: str | None = Query(None),
    repo_id: UUID | None = Query(None),
    search: str | None = Query(None),
    sort_by: str = Query("severity", pattern="^(severity|package_name|risk)$"),
    sort_dir: str = Query("desc", pattern="^(asc|desc)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List vulnerability alerts and OSV scan status across latest snapshots of user repositories."""
    repo_stmt = select(Repository)
    if current_user.role != "admin":
        repo_stmt = repo_stmt.where(Repository.owner_id == current_user.id)
    if repo_id is not None:
        require_repository_access(db, repo_id, current_user)
        repo_stmt = repo_stmt.where(Repository.id == repo_id)
    repos = db.scalars(repo_stmt.order_by(Repository.created_at.desc())).all()
    if not repos:
        return {
            "items": [],
            "scan_summary": {
                "total_snapshots_checked": 0,
                "complete_scans": 0,
                "incomplete_or_failed_scans": 0,
                "not_requested_scans": 0,
            },
        }
    repo_ids = [r.id for r in repos]
    repo_map = {r.id: r for r in repos}

    snapshots = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id.in_(repo_ids))
        .order_by(Snapshot.created_at.desc())
    ).all()
    latest_snap_by_repo: dict[UUID, Snapshot] = {}
    for snap in snapshots:
        if snap.repository_id not in latest_snap_by_repo:
            latest_snap_by_repo[snap.repository_id] = snap
    latest_snaps = list(latest_snap_by_repo.values())

    complete_scans = 0
    incomplete_scans = 0
    not_requested_scans = 0
    incomplete_resolution_scans = 0
    for snap in latest_snaps:
        stats = snap.stats or {}
        if stats.get("resolution_success") is False:
            incomplete_resolution_scans += 1
        v_status = str(stats.get("vulnerability_data_status", "not_requested"))
        if v_status == "available":
            complete_scans += 1
        elif v_status in {"unavailable", "partial", "checking"}:
            incomplete_scans += 1
        else:
            not_requested_scans += 1

    scan_summary = {
        "total_snapshots_checked": len(latest_snaps),
        "complete_scans": complete_scans,
        "incomplete_or_failed_scans": incomplete_scans,
        "not_requested_scans": not_requested_scans,
        "incomplete_resolution_scans": incomplete_resolution_scans,
    }
    if not latest_snaps:
        return {"items": [], "scan_summary": scan_summary}
    snap_by_id = {s.id: s for s in latest_snaps}

    nodes = db.scalars(
        select(PackageNode).where(PackageNode.snapshot_id.in_([s.id for s in latest_snaps]))
    ).all()
    if not nodes:
        return {"items": [], "scan_summary": scan_summary}
    node_by_id = {n.id: n for n in nodes}

    vulns = db.scalars(
        select(VulnerabilityRecord)
        .where(VulnerabilityRecord.package_node_id.in_([n.id for n in nodes]))
        .order_by(VulnerabilityRecord.retrieved_at.desc())
    ).all()

    items: list[dict] = []
    severity_filter = severity.strip().lower() if severity else None
    search_filter = search.strip().lower() if search else None
    severity_order = {"critical": 4, "high": 3, "medium": 2, "low": 1, "info": 0}
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if severity_filter and sev != severity_filter:
            continue
        node = node_by_id.get(v.package_node_id) if v.package_node_id else None
        snap = snap_by_id.get(node.snapshot_id) if node else None
        repo = repo_map.get(snap.repository_id) if snap else None
        if search_filter:
            haystack = " ".join(
                [
                    v.package_name or "",
                    v.advisory_id or "",
                    " ".join(v.aliases or []),
                    v.summary or "",
                    repo.name if repo else "",
                ]
            ).lower()
            if search_filter not in haystack:
                continue
        latest_ver, is_outdated = compute_outdated_status(
            node.resolved_version if node else None,
            node.pypi_metadata if node else None,
        )
        links = _advisory_links(v.advisory_id, list(v.aliases or []))
        items.append(
            {
                "id": str(v.id),
                "package_name": v.package_name,
                "resolved_version": node.resolved_version if node else None,
                "latest_version": latest_ver,
                "is_outdated": is_outdated,
                "advisory_id": v.advisory_id,
                "aliases": v.aliases,
                "severity": sev,
                "risk_category": _risk_category_for_severity(sev),
                "cvss_score": float(v.cvss_score) if v.cvss_score is not None else None,
                "affected_ranges": v.affected_ranges,
                "fixed_versions": v.fixed_versions,
                "summary": v.summary,
                "references": links,
                "retrieved_at": v.retrieved_at.isoformat(),
                "snapshot_id": str(snap.id) if snap else None,
                "snapshot_commit_sha": snap.commit_sha if snap else None,
                "repository_id": str(repo.id) if repo else None,
                "repository_name": repo.name if repo else "",
            }
        )

    reverse = sort_dir == "desc"
    if sort_by == "package_name":
        items.sort(key=lambda x: (x["package_name"] or "").lower(), reverse=reverse)
    elif sort_by == "risk":
        items.sort(
            key=lambda x: (
                severity_order.get(x["severity"], 0),
                x["cvss_score"] if x["cvss_score"] is not None else 0.0,
            ),
            reverse=reverse,
        )
    else:
        items.sort(key=lambda x: severity_order.get(x["severity"], 0), reverse=reverse)

    return {"items": items, "scan_summary": scan_summary}


@router.get(
    "/repositories/{repo_id}/snapshots",
    response_model=PaginatedResponse[SnapshotSummary],
)
def list_snapshots(
    repo_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SnapshotSummary]:
    require_repository_access(db, repo_id, current_user)
    total = (
        db.scalar(
            select(func.count()).select_from(Snapshot).where(Snapshot.repository_id == repo_id)
        )
        or 0
    )
    rows = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id == repo_id)
        .order_by(Snapshot.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PaginatedResponse(
        items=[SnapshotSummary.model_validate(s) for s in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/snapshots/diff", response_model=SnapshotDiffResponse)
def diff_snapshots(
    base_snapshot_id: UUID,
    target_snapshot_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> SnapshotDiffResponse:
    require_snapshot_access(db, base_snapshot_id, current_user)
    require_snapshot_access(db, target_snapshot_id, current_user)

    def _load(
        snap_id: UUID,
    ) -> tuple[dict[str, dict], set[tuple[str | None, str, str]], dict[str, dict]]:
        nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap_id)).all()
        id_to_name = {n.id: n.name for n in nodes}
        node_ids = [n.id for n in nodes]
        vulns_by_node: dict[UUID, list[str]] = {}
        if node_ids:
            for vr in db.scalars(
                select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(node_ids))
            ).all():
                if vr.package_node_id:
                    vulns_by_node.setdefault(vr.package_node_id, []).append(vr.advisory_id)
        node_map = {n.name: {"resolved_version": n.resolved_version} for n in nodes}
        meta_map = {
            n.name: {
                "is_direct": n.is_direct,
                "version": n.resolved_version,
                "advisories": vulns_by_node.get(n.id, []),
            }
            for n in nodes
        }
        edges = db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snap_id)).all()
        edge_set = {
            (
                id_to_name.get(e.parent_node_id) if e.parent_node_id else None,
                id_to_name[e.child_node_id],
                e.constraint_expr,
            )
            for e in edges
            if e.child_node_id in id_to_name
        }
        return node_map, edge_set, meta_map

    b_nodes, b_edges, b_meta = _load(base_snapshot_id)
    t_nodes, t_edges, t_meta = _load(target_snapshot_id)
    diff = diff_snapshot_graphs(b_nodes, t_nodes, b_edges, t_edges)

    def _enrich(items: list[dict], source: dict[str, dict]) -> list[dict]:
        enriched = []
        for item in items:
            name = item.get("name", "")
            meta = source.get(name) or t_meta.get(name) or b_meta.get(name) or {}
            enriched.append(
                {
                    **item,
                    "is_direct": meta.get("is_direct", False),
                    "advisories": meta.get("advisories", []),
                }
            )
        return enriched

    unchanged_items = [
        {
            "name": name,
            "version": b_nodes[name]["resolved_version"],
            "is_direct": t_meta.get(name, b_meta.get(name, {})).get("is_direct", False),
            "advisories": t_meta.get(name, b_meta.get(name, {})).get("advisories", []),
        }
        for name in sorted(b_nodes.keys() & t_nodes.keys())
        if b_nodes[name]["resolved_version"] == t_nodes[name]["resolved_version"]
    ]
    is_identical = (
        base_snapshot_id == target_snapshot_id
        or (not diff.added and not diff.removed and not diff.upgraded and not diff.downgraded)
    )
    return SnapshotDiffResponse(
        base_snapshot_id=base_snapshot_id,
        target_snapshot_id=target_snapshot_id,
        added=_enrich(diff.added, t_meta),
        removed=_enrich(diff.removed, b_meta),
        upgraded=_enrich(diff.upgraded, t_meta),
        downgraded=_enrich(diff.downgraded, t_meta),
        unchanged=unchanged_items,
        unchanged_count=diff.unchanged_count,
        edge_changes=diff.edge_changes,
        identical=is_identical,
    )


@router.get("/snapshots/{snapshot_id}/graph", response_model=GraphResponse)
def get_snapshot_graph(
    snapshot_id: UUID,
    depth: int | None = Query(None, ge=1, le=10),
    package: str | None = Query(None),
    include_vulns: bool = Query(True),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> GraphResponse:
    snap = require_snapshot_access(db, snapshot_id, current_user)

    nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snapshot_id)).all()
    if depth is not None:
        nodes = [n for n in nodes if n.depth <= depth]
    if package:
        norm_pkg = canonicalize_name(package)
        nodes = [n for n in nodes if norm_pkg in n.name]

    node_ids = {n.id for n in nodes}
    id_to_name = {n.id: n.name for n in nodes}

    vuln_counts: dict[UUID, int] = {}
    if include_vulns and node_ids:
        vuln_rows = db.execute(
            select(VulnerabilityRecord.package_node_id, func.count())
            .where(VulnerabilityRecord.package_node_id.in_(node_ids))
            .group_by(VulnerabilityRecord.package_node_id)
        ).all()
        vuln_counts = {nid: int(cnt) for nid, cnt in vuln_rows if nid is not None}

    edges = db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snapshot_id)).all()
    filtered_edges = [
        DependencyEdgeDTO(
            id=e.id,
            parent_node_id=e.parent_node_id,
            child_node_id=e.child_node_id,
            parent_name=id_to_name.get(e.parent_node_id) if e.parent_node_id else None,
            child_name=id_to_name[e.child_node_id],
            constraint_expr=e.constraint_expr,
            edge_type=e.edge_type,
            extras=e.extras,
            environment_marker=e.environment_marker,
        )
        for e in edges
        if e.child_node_id in node_ids
        and (e.parent_node_id is None or e.parent_node_id in node_ids)
    ]

    node_dtos = []
    for n in nodes:
        latest_ver, is_outdated = compute_outdated_status(n.resolved_version, n.pypi_metadata)
        node_dtos.append(
            PackageNodeDTO(
                id=n.id,
                name=n.name,
                ecosystem=n.ecosystem,
                specifier=n.specifier,
                resolved_version=n.resolved_version,
                is_direct=n.is_direct,
                depth=n.depth,
                pypi_metadata=n.pypi_metadata,
                source=n.source,
                vulnerability_count=vuln_counts.get(n.id, 0),
                latest_version=latest_ver,
                is_outdated=is_outdated,
            )
        )

    stats = snap.stats or {}
    lock_data = snap.lockfile_data or {}
    raw_group_graph = lock_data.get("group_graph") if isinstance(lock_data, dict) else {}
    group_nodes = list(raw_group_graph.get("nodes", [])) if isinstance(raw_group_graph, dict) else []
    group_edges = list(raw_group_graph.get("edges", [])) if isinstance(raw_group_graph, dict) else []
    if depth is not None and group_nodes:
        group_nodes = [gn for gn in group_nodes if int(gn.get("depth", 1)) <= depth]
    if package and group_nodes:
        norm_pkg = canonicalize_name(package)
        group_nodes = [gn for gn in group_nodes if norm_pkg in str(gn.get("name", ""))]
    kept_grp_ids = {str(gn.get("id")) for gn in group_nodes}
    group_edges = [
        ge
        for ge in group_edges
        if str(ge.get("child_node_id")) in kept_grp_ids
        and (ge.get("parent_node_id") is None or str(ge.get("parent_node_id")) in kept_grp_ids)
    ]

    unresolved_pkgs = list(stats.get("unresolved_packages") or [])
    failure_reasons = list(stats.get("resolution_failures") or [])
    unsupported_manifests = list(stats.get("unsupported_manifests") or [])
    manifest_warnings = list(stats.get("manifest_warnings") or [])
    res_ok = stats.get("resolution_success")
    unresolved_details = [
        {"package_name": str(pkg), "reason": failure_reasons[0] if failure_reasons else "Resolution incomplete"}
        for pkg in unresolved_pkgs
    ]

    if node_dtos:
        if res_ok is False:
            graph_status = "partially_available"
            incomplete_reasons = []
            if unresolved_pkgs:
                count = len(unresolved_pkgs)
                incomplete_reasons.append(f"{count} unresolved package{'s' if count != 1 else ''}")
            if manifest_warnings:
                count = len(manifest_warnings)
                incomplete_reasons.append(f"{count} manifest warning{'s' if count != 1 else ''}")
            if unsupported_manifests:
                count = len(unsupported_manifests)
                incomplete_reasons.append(
                    f"{count} unsupported manifest entr{'ies' if count != 1 else 'y'}"
                )
            reason_summary = ", ".join(incomplete_reasons) or "dependency resolution incomplete"
            status_message = (
                f"Graph partially available — {len(node_dtos)} dependencies resolved; "
                f"{reason_summary}."
            )
        else:
            graph_status = "available"
            status_message = (
                f"Graph available — {len(node_dtos)} resolved dependencies"
                + (f" (+ {len(group_nodes)} optional/dev dependencies)." if group_nodes else ".")
            )
    elif group_nodes:
        graph_status = "dev_groups_only"
        status_message = (
            f"No mandatory runtime dependencies declared; {len(group_nodes)} resolved "
            "development/optional group dependencies are available."
        )
    elif unsupported_manifests:
        graph_status = "manifest_unsupported"
        status_message = (
            f"Manifest support incomplete — {len(unsupported_manifests)} unsupported "
            "or ambiguous manifest entries."
        )
    elif res_ok is False:
        graph_status = "resolution_incomplete"
        status_message = (
            f"Dependency resolution incomplete: {len(unresolved_pkgs)} dependencies could not be resolved."
            if unresolved_pkgs
            else (failure_reasons[0] if failure_reasons else "Dependency resolution did not complete.")
        )
    else:
        graph_status = "no_dependencies"
        status_message = "No dependency relationships found in the repository manifests."

    return GraphResponse(
        snapshot_id=snapshot_id,
        commit_sha=snap.commit_sha,
        nodes=node_dtos,
        edges=filtered_edges,
        stats=stats,
        graph_status=graph_status,
        status_message=status_message,
        group_nodes=group_nodes,
        group_edges=group_edges,
        unresolved_details=unresolved_details,
    )


@router.get("/snapshots/{snapshot_id}/usages", response_model=list[ApiUsageDTO])
def list_snapshot_usages(
    snapshot_id: UUID,
    package_name: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ApiUsageDTO]:
    require_snapshot_access(db, snapshot_id, current_user)
    stmt = select(ApiUsage).where(ApiUsage.snapshot_id == snapshot_id)
    if package_name:
        stmt = stmt.where(ApiUsage.package_name == canonicalize_name(package_name))
    rows = db.scalars(stmt.order_by(ApiUsage.file_path, ApiUsage.line_number)).all()
    return [ApiUsageDTO.model_validate(r) for r in rows]


@router.get("/snapshots/{snapshot_id}/vulnerabilities", response_model=list[VulnerabilityDTO])
def list_snapshot_vulnerabilities(
    snapshot_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[VulnerabilityDTO]:
    require_snapshot_access(db, snapshot_id, current_user)
    node_ids = db.scalars(select(PackageNode.id).where(PackageNode.snapshot_id == snapshot_id)).all()
    if not node_ids:
        return []
    vulns = db.scalars(
        select(VulnerabilityRecord)
        .where(VulnerabilityRecord.package_node_id.in_(node_ids))
        .order_by(VulnerabilityRecord.package_name, VulnerabilityRecord.advisory_id)
    ).all()
    return [
        VulnerabilityDTO(
            id=v.id,
            package_name=v.package_name,
            advisory_id=v.advisory_id,
            aliases=v.aliases,
            severity=v.severity.value if hasattr(v.severity, "value") else str(v.severity),
            cvss_score=float(v.cvss_score) if v.cvss_score is not None else None,
            affected_ranges=v.affected_ranges,
            fixed_versions=v.fixed_versions,
            summary=v.summary,
            risk_category=_risk_category_for_severity(
                v.severity.value if hasattr(v.severity, "value") else str(v.severity)
            ),
            retrieved_at=v.retrieved_at,
        )
        for v in vulns
    ]


@router.get(
    "/snapshots/{snapshot_id}/packages/{package_name}/versions",
    response_model=PackageVersionComparison,
)
def compare_package_versions(
    snapshot_id: UUID,
    package_name: str,
    target_version: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PackageVersionComparison:
    require_snapshot_access(db, snapshot_id, current_user)
    if target_version is not None:
        target_version = target_version.strip()
        try:
            Version(target_version)
        except InvalidVersion as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid target version: {target_version!r}",
            ) from exc

    norm_pkg = canonicalize_name(package_name)
    nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snapshot_id)).all()
    node = next((n for n in nodes if n.name == norm_pkg), None)
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Package '{norm_pkg}' not found in snapshot",
        )

    pypi_info = dict(node.pypi_metadata or {})
    if not pypi_info.get("available_versions"):
        pypi_info = fetch_pypi_package_info(norm_pkg)

    latest = pypi_info.get("latest_version")
    compare_to = target_version or latest
    compatibility_status = "compared" if compare_to else "candidate_unavailable"
    if compare_to:
        try:
            Version(str(compare_to))
        except InvalidVersion:
            compare_to = None
            compatibility_status = "candidate_unavailable"

    usages = db.scalars(
        select(ApiUsage).where(
            ApiUsage.snapshot_id == snapshot_id,
            ApiUsage.package_name == norm_pkg,
        )
    ).all()
    usage_dicts = [
        {
            "id": str(u.id),
            "package_name": u.package_name,
            "file_path": u.file_path,
            "line_number": u.line_number,
            "symbol_path": u.symbol_path,
            "snippet": u.snippet,
        }
        for u in usages
    ]
    matched = match_api_changes(
        usage_dicts,
        norm_pkg,
        node.resolved_version,
        compare_to,
    )
    api_change_items = [
        {
            "symbol_path": m["change"].symbol_path,
            "change_type": m["change"].change_type,
            "introduced_in_version": m["change"].introduced_in_version,
            "replacement_symbol": m["change"].replacement_symbol,
            "details": m["change"].details,
            "file_path": m["usage"]["file_path"],
            "line_number": m["usage"]["line_number"],
        }
        for m in matched
    ]

    vulns = db.scalars(
        select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id == node.id)
    ).all()

    # Reconstruct NetworkX graph for blast radius
    id_to_name = {n.id: n.name for n in nodes}
    edges = db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snapshot_id)).all()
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

    return PackageVersionComparison(
        snapshot_id=snapshot_id,
        package_name=norm_pkg,
        current_version=node.resolved_version,
        compared_version=str(compare_to) if compare_to else None,
        compatibility_status=compatibility_status,
        available_versions=pypi_info.get("available_versions", []),
        latest_version=latest,
        metadata_error=pypi_info.get("error"),
        api_changes=api_change_items,
        api_usages=[ApiUsageDTO.model_validate(u) for u in usages],
        osv_advisories=[
            VulnerabilityDTO(
                id=v.id,
                package_name=v.package_name,
                advisory_id=v.advisory_id,
                aliases=v.aliases,
                severity=v.severity.value if hasattr(v.severity, "value") else str(v.severity),
                cvss_score=float(v.cvss_score) if v.cvss_score is not None else None,
                fixed_versions=v.fixed_versions,
                summary=v.summary,
                retrieved_at=v.retrieved_at,
            )
            for v in vulns
        ],
        blast_radius=blast,
    )
