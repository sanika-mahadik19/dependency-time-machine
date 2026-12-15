from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from packaging.utils import canonicalize_name
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analyzers.api_compat import match_api_changes
from app.analyzers.graph_builder import (
    build_dependency_graph,
    compute_blast_radius,
    diff_snapshot_graphs,
)
from app.analyzers.pypi_client import fetch_pypi_package_info
from app.analyzers.resolver import ResolutionResult, ResolvedPackage
from app.db.session import get_db
from app.models.analysis import ApiUsage, VulnerabilityRecord
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Snapshot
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


@router.get(
    "/repositories/{repo_id}/snapshots",
    response_model=PaginatedResponse[SnapshotSummary],
)
def list_snapshots(
    repo_id: UUID,
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
) -> PaginatedResponse[SnapshotSummary]:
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
    db: Session = Depends(get_db),
) -> SnapshotDiffResponse:
    base_snap = db.get(Snapshot, base_snapshot_id)
    target_snap = db.get(Snapshot, target_snapshot_id)
    if base_snap is None or target_snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found")

    def _load(snap_id: UUID) -> tuple[dict[str, dict], set[tuple[str | None, str, str]]]:
        nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap_id)).all()
        id_to_name = {n.id: n.name for n in nodes}
        node_map = {n.name: {"resolved_version": n.resolved_version} for n in nodes}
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
        return node_map, edge_set

    b_nodes, b_edges = _load(base_snapshot_id)
    t_nodes, t_edges = _load(target_snapshot_id)
    diff = diff_snapshot_graphs(b_nodes, t_nodes, b_edges, t_edges)
    return SnapshotDiffResponse(
        base_snapshot_id=base_snapshot_id,
        target_snapshot_id=target_snapshot_id,
        added=diff.added,
        removed=diff.removed,
        upgraded=diff.upgraded,
        downgraded=diff.downgraded,
        unchanged_count=diff.unchanged_count,
        edge_changes=diff.edge_changes,
    )


@router.get("/snapshots/{snapshot_id}/graph", response_model=GraphResponse)
def get_snapshot_graph(
    snapshot_id: UUID,
    depth: int | None = Query(None, ge=1, le=10),
    package: str | None = Query(None),
    include_vulns: bool = Query(True),
    db: Session = Depends(get_db),
) -> GraphResponse:
    snap = db.get(Snapshot, snapshot_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found")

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

    node_dtos = [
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
        )
        for n in nodes
    ]

    return GraphResponse(
        snapshot_id=snapshot_id,
        commit_sha=snap.commit_sha,
        nodes=node_dtos,
        edges=filtered_edges,
        stats=snap.stats,
    )


@router.get("/snapshots/{snapshot_id}/usages", response_model=list[ApiUsageDTO])
def list_snapshot_usages(
    snapshot_id: UUID,
    package_name: str | None = Query(None),
    db: Session = Depends(get_db),
) -> list[ApiUsageDTO]:
    stmt = select(ApiUsage).where(ApiUsage.snapshot_id == snapshot_id)
    if package_name:
        stmt = stmt.where(ApiUsage.package_name == canonicalize_name(package_name))
    rows = db.scalars(stmt.order_by(ApiUsage.file_path, ApiUsage.line_number)).all()
    return [ApiUsageDTO.model_validate(r) for r in rows]


@router.get(
    "/snapshots/{snapshot_id}/packages/{package_name}/versions",
    response_model=PackageVersionComparison,
)
def compare_package_versions(
    snapshot_id: UUID,
    package_name: str,
    target_version: str | None = Query(None),
    db: Session = Depends(get_db),
) -> PackageVersionComparison:
    snap = db.get(Snapshot, snapshot_id)
    if snap is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Snapshot not found")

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
