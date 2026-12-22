from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.analyzers.pypi_client import compute_outdated_status
from app.core.deps import get_current_user, require_repository_access
from app.db.session import get_db
from app.models.analysis import VulnerabilityRecord
from app.models.auth import User
from app.models.governance import Approval, Job
from app.models.graph import PackageNode
from app.models.repository import Repository, Snapshot
from app.models.simulation import UpgradeScenario
from app.schemas.common import JobAcceptedResponse, PaginatedResponse
from app.schemas.repository import (
    RepositoryCreateRequest,
    RepositoryDetail,
    RepositoryIngestAccepted,
    RepositorySummary,
    SnapshotCreateRequest,
    SnapshotSummary,
)
from app.services.repository_service import (
    MAX_UPLOAD_BYTES,
    _safe_extract_zip,
    create_repository_record,
    safe_delete_repository_storage,
    validate_repository_source,
)
from app.workers.celery_app import is_broker_reachable
from app.workers.tasks import ingest_repository_task

router = APIRouter()
logger = logging.getLogger(__name__)


def _dispatch_ingest(job: Job, repo: Repository, commits: list[str] | None = None) -> None:
    if not is_broker_reachable():
        job.status = "failed"
        job.current_step = "dispatch_failed"
        job.error_message = "Celery broker is unavailable; ingestion was not queued."
        job.finished_at = datetime.now(UTC)
        logger.warning("Ingestion job %s was not dispatched because the broker is unavailable", job.id)
        return
    try:
        async_res = ingest_repository_task.delay(str(job.id), str(repo.id), commits)
        job.celery_task_id = async_res.id
    except Exception:
        job.status = "failed"
        job.current_step = "dispatch_failed"
        job.error_message = "Ingestion task could not be enqueued."
        job.finished_at = datetime.now(UTC)
        logger.exception("Failed to enqueue ingestion job %s", job.id)


@router.post(
    "/repositories",
    response_model=RepositoryIngestAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
def register_repository(
    payload: RepositoryCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryIngestAccepted:
    """Register a repository via local path or Git URL and enqueue initial ingestion."""
    source_uri = validate_repository_source(payload.source_type, payload.source_uri)
    existing = db.scalar(
        select(Repository).where(
            Repository.owner_id == current_user.id,
            Repository.source_type == payload.source_type,
            Repository.source_uri == source_uri,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Repository is already registered (id={existing.id}). Open it to create new snapshots.",
        )
    repo, job = create_repository_record(
        db,
        name=payload.name,
        source_type=payload.source_type,
        source_uri=source_uri,
        test_command=payload.test_command,
        python_version=payload.python_version,
        owner_id=current_user.id,
    )
    _dispatch_ingest(job, repo, payload.commits or None)
    db.commit()
    return RepositoryIngestAccepted(
        repository=RepositorySummary.model_validate(repo),
        job_id=job.id,
        status=job.status,
        poll_url=f"/api/v1/jobs/{job.id}",
    )


@router.post(
    "/repositories/upload",
    response_model=RepositoryIngestAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_repository_zip(
    name: str = Form(..., min_length=1, max_length=255),
    test_command: str = Form("pytest", min_length=1, max_length=512),
    python_version: str = Form(
        "3.12",
        max_length=16,
        pattern=r"^\d+\.\d+(?:\.\d+)?$",
    ),
    archive: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryIngestAccepted:
    """Upload a zipped Python repository and enqueue ingestion."""
    if not (archive.filename or "").lower().endswith(".zip"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only .zip archives are supported.",
        )

    raw = await archive.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail="Uploaded ZIP exceeds 50 MB limit.",
        )

    repo, job = create_repository_record(
        db,
        name=name,
        source_type="zip_upload",
        source_uri=archive.filename or "upload.zip",
        test_command=test_command,
        python_version=python_version,
        owner_id=current_user.id,
    )
    storage_dir = Path(repo.storage_path)
    zip_path = storage_dir / "upload.zip"
    workspace_dir = storage_dir / "workspace"
    workspace_dir.mkdir(parents=True, exist_ok=True)
    zip_path.write_bytes(raw)
    try:
        _safe_extract_zip(zip_path, workspace_dir)
    except Exception:
        shutil.rmtree(storage_dir, ignore_errors=True)
        db.delete(job)
        db.delete(repo)
        db.commit()
        raise

    _dispatch_ingest(job, repo, None)
    db.commit()
    return RepositoryIngestAccepted(
        repository=RepositorySummary.model_validate(repo),
        job_id=job.id,
        status=job.status,
        poll_url=f"/api/v1/jobs/{job.id}",
    )


@router.get("/repositories", response_model=PaginatedResponse[RepositorySummary])
def list_repositories(
    limit: int = Query(20, ge=1, le=100),
    offset: int = Query(0, ge=0),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> PaginatedResponse[RepositorySummary]:
    base_filter = True if current_user.role == "admin" else (Repository.owner_id == current_user.id)
    total = db.scalar(select(func.count()).select_from(Repository).where(base_filter)) or 0
    rows = db.scalars(
        select(Repository)
        .where(base_filter)
        .order_by(Repository.created_at.desc())
        .limit(limit)
        .offset(offset)
    ).all()
    return PaginatedResponse(
        items=[RepositorySummary.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/dashboard/summary")
def get_dashboard_summary(
    repo_id: UUID | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Return aggregate user-scoped dashboard metrics (optionally filtered to one repo)."""
    if repo_id is not None:
        selected_repo = require_repository_access(db, repo_id, current_user)
        repos = [selected_repo]
    else:
        repo_stmt = select(Repository)
        if current_user.role != "admin":
            repo_stmt = repo_stmt.where(Repository.owner_id == current_user.id)
        repos = db.scalars(repo_stmt.order_by(Repository.created_at.desc())).all()
    repo_ids = [r.id for r in repos]
    repo_names = {r.id: r.name for r in repos}

    if not repo_ids:
        return {
            "repository_count": 0,
            "snapshot_count": 0,
            "total_dependencies": 0,
            "direct_dependencies": 0,
            "transitive_dependencies": 0,
            "vulnerable_dependencies": 0,
            "critical_high_vulnerabilities": 0,
            "outdated_dependencies": 0,
            "pending_simulations": 0,
            "successful_scenarios": 0,
            "pending_approvals": 0,
            "vulnerability_count": 0,
            "failed_jobs": 0,
            "osv_scan_status": "not_requested",
            "risk_distribution": {"critical": 0, "high": 0, "medium": 0, "low": 0, "unknown": 0},
            "risk_breakdown": {
                "denominator": 0,
                "denominator_label": "analyzed dependencies",
                "safe_count": 0,
                "categories": {
                    "critical": {"count": 0, "percentage": 0.0, "packages": []},
                    "high": {"count": 0, "percentage": 0.0, "packages": []},
                    "medium": {"count": 0, "percentage": 0.0, "packages": []},
                    "low": {"count": 0, "percentage": 0.0, "packages": []},
                },
            },
            "recent_scenarios": [],
            "recent_repositories": [],
            "recent_alerts": [],
            "recent_jobs": [],
            "dependency_trends": [],
        }

    snapshots = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id.in_(repo_ids))
        .order_by(Snapshot.created_at.desc())
    ).all()
    snapshot_ids = [s.id for s in snapshots]
    latest_snapshot_by_repo: dict[UUID, Snapshot] = {}
    for snap in snapshots:
        if snap.repository_id not in latest_snapshot_by_repo:
            latest_snapshot_by_repo[snap.repository_id] = snap
    latest_snaps = list(latest_snapshot_by_repo.values())
    latest_snap_ids = [s.id for s in latest_snaps]
    snap_by_id = {s.id: s for s in latest_snaps}

    scan_statuses = {str((s.stats or {}).get("vulnerability_data_status", "unknown")) for s in latest_snaps}
    any_incomplete_resolution = any(
        (s.stats or {}).get("resolution_success") is False for s in latest_snaps
    )
    if not latest_snaps:
        osv_scan_status = "not_requested"
    elif scan_statuses & {"unavailable", "partial", "checking"}:
        osv_scan_status = "incomplete"
    elif "available" in scan_statuses:
        osv_scan_status = "incomplete" if any_incomplete_resolution else "complete"
    else:
        osv_scan_status = "not_requested"

    latest_nodes = (
        db.scalars(select(PackageNode).where(PackageNode.snapshot_id.in_(latest_snap_ids))).all()
        if latest_snap_ids
        else []
    )
    latest_node_ids = [n.id for n in latest_nodes]
    node_by_id = {n.id: n for n in latest_nodes}

    vulns = (
        db.scalars(
            select(VulnerabilityRecord)
            .where(VulnerabilityRecord.package_node_id.in_(latest_node_ids))
            .order_by(VulnerabilityRecord.retrieved_at.desc())
        ).all()
        if latest_node_ids
        else []
    )

    vulns_by_node: dict[UUID, list[VulnerabilityRecord]] = {}
    for v in vulns:
        if v.package_node_id is not None:
            vulns_by_node.setdefault(v.package_node_id, []).append(v)

    direct_dependencies = sum(1 for n in latest_nodes if n.is_direct)
    transitive_dependencies = len(latest_nodes) - direct_dependencies

    outdated_count = 0
    severity_rank = {"critical": 4, "high": 3, "medium": 2, "low": 1}
    risk_buckets: dict[str, list[dict]] = {"critical": [], "high": [], "medium": [], "low": []}
    safe_count = 0

    for node in latest_nodes:
        _, is_outdated = compute_outdated_status(node.resolved_version, node.pypi_metadata)
        if node.is_direct and is_outdated:
            outdated_count += 1
        node_vulns = vulns_by_node.get(node.id, [])
        snap = snap_by_id.get(node.snapshot_id)
        repo_name = repo_names.get(snap.repository_id, "") if snap else ""
        if node_vulns:
            top_sev = max(
                node_vulns,
                key=lambda item: severity_rank.get(
                    (item.severity.value if hasattr(item.severity, "value") else str(item.severity)).lower(),
                    2,
                ),
            )
            sev_key = (top_sev.severity.value if hasattr(top_sev.severity, "value") else str(top_sev.severity)).lower()
            if sev_key not in risk_buckets:
                sev_key = "medium"
            risk_buckets[sev_key].append(
                {
                    "name": node.name,
                    "version": node.resolved_version,
                    "repository_name": repo_name,
                    "risk_level": sev_key,
                    "advisory_ids": [item.advisory_id for item in node_vulns[:4]],
                }
            )
        elif is_outdated:
            risk_buckets["low"].append(
                {
                    "name": node.name,
                    "version": node.resolved_version,
                    "repository_name": repo_name,
                    "risk_level": "low",
                    "advisory_ids": ["Outdated PyPI release"],
                }
            )
        else:
            safe_count += 1

    vuln_node_ids = {v.package_node_id for v in vulns if v.package_node_id is not None}
    risk_distribution = {"critical": 0, "high": 0, "medium": 0, "low": 0, "unknown": 0}
    crit_high_count = 0
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if sev in risk_distribution:
            risk_distribution[sev] += 1
        else:
            risk_distribution["unknown"] += 1
        if sev in {"critical", "high"}:
            crit_high_count += 1

    denominator = len(latest_nodes)
    risk_breakdown = {
        "denominator": denominator,
        "denominator_label": "analyzed resolved packages",
        "safe_count": safe_count,
        "categories": {
            cat: {
                "count": len(items),
                "percentage": round((len(items) / denominator) * 100, 1) if denominator > 0 else 0.0,
                "packages": items[:12],
            }
            for cat, items in risk_buckets.items()
        },
    }

    scenarios = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id.in_(repo_ids))
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    pending_simulations = sum(
        1
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status))
        in {"pending", "resolving", "simulating"}
    )
    completed_scenarios = sum(
        1
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status)) == "completed"
    )
    successful_scenarios = sum(
        1
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status)) == "completed"
        and (
            sc.observed_risk_level.value
            if hasattr(sc.observed_risk_level, "value")
            else str(sc.observed_risk_level or "")
        )
        == "low"
    )
    scenario_ids = [sc.id for sc in scenarios]
    approved_or_rejected_ids = (
        set(
            db.scalars(
                select(Approval.scenario_id).where(Approval.scenario_id.in_(scenario_ids))
            ).all()
        )
        if scenario_ids
        else set()
    )
    pending_approvals = sum(
        1
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status)) == "completed"
        and sc.id not in approved_or_rejected_ids
    )

    failed_jobs = (
        db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.repository_id.in_(repo_ids), Job.status == "failed")
        )
        or 0
    )

    recent_jobs_rows = db.scalars(
        select(Job)
        .where(Job.repository_id.in_(repo_ids))
        .order_by(Job.created_at.desc())
        .limit(6)
    ).all()
    recent_jobs = [
        {
            "id": str(j.id),
            "job_type": j.job_type,
            "repository_id": str(j.repository_id) if j.repository_id else None,
            "repository_name": repo_names.get(j.repository_id, "") if j.repository_id else "",
            "scenario_id": str(j.scenario_id) if j.scenario_id else None,
            "status": j.status,
            "progress_pct": j.progress_pct,
            "current_step": j.current_step,
            "error_message": j.error_message,
            "created_at": j.created_at.isoformat(),
            "finished_at": j.finished_at.isoformat() if j.finished_at else None,
        }
        for j in recent_jobs_rows
    ]

    recent_alerts = []
    for v in vulns[:6]:
        node = node_by_id.get(v.package_node_id) if v.package_node_id else None
        snap = snap_by_id.get(node.snapshot_id) if node else None
        recent_alerts.append(
            {
                "id": str(v.id),
                "advisory_id": v.advisory_id,
                "package_name": v.package_name,
                "severity": v.severity.value if hasattr(v.severity, "value") else str(v.severity),
                "cvss_score": float(v.cvss_score) if v.cvss_score is not None else None,
                "repository_id": str(snap.repository_id) if snap else None,
                "repository_name": repo_names.get(snap.repository_id, "") if snap else "",
                "summary": v.summary,
            }
        )

    recent_repositories = []
    for repo in repos[:8]:
        latest_snap = latest_snapshot_by_repo.get(repo.id)
        stats = latest_snap.stats if latest_snap else {}
        recent_repositories.append(
            {
                "id": str(repo.id),
                "name": repo.name,
                "source_type": repo.source_type,
                "python_version": repo.python_version,
                "latest_snapshot_id": str(latest_snap.id) if latest_snap else None,
                "latest_commit_sha": latest_snap.commit_sha if latest_snap else None,
                "node_count": stats.get("node_count", 0),
                "vulnerability_count": stats.get("vulnerability_count", 0),
                "created_at": repo.created_at.isoformat(),
            }
        )

    dependency_trends = [
        {
            "label": f"{repo_names.get(s.repository_id, 'repo')[:12]}@{s.commit_sha[:7]}",
            "node_count": int(s.stats.get("node_count", 0)),
            "direct_count": int(s.stats.get("direct_count", 0)),
            "vulnerability_count": int(s.stats.get("vulnerability_count", 0)),
            "created_at": s.created_at.isoformat(),
        }
        for s in reversed(snapshots[:10])
    ]

    return {
        "repository_count": len(repos),
        "snapshot_count": len(snapshot_ids),
        "total_dependencies": len(latest_nodes),
        "direct_dependencies": direct_dependencies,
        "transitive_dependencies": transitive_dependencies,
        "vulnerable_dependencies": len(vuln_node_ids),
        "critical_high_vulnerabilities": crit_high_count,
        "outdated_dependencies": outdated_count,
        "pending_simulations": pending_simulations,
        "completed_scenarios": completed_scenarios,
        "successful_scenarios": successful_scenarios,
        "pending_approvals": pending_approvals,
        "vulnerability_count": len(vulns),
        "failed_jobs": failed_jobs,
        "osv_scan_status": osv_scan_status,
        "risk_distribution": risk_distribution,
        "risk_breakdown": risk_breakdown,
        "recent_scenarios": [
            {
                "id": str(item.id),
                "repository_id": str(item.repository_id),
                "repository_name": repo_names.get(item.repository_id, ""),
                "name": item.name,
                "status": item.status.value if hasattr(item.status, "value") else str(item.status),
                "static_risk_level": (
                    item.static_risk_level.value if item.static_risk_level else None
                ),
                "observed_risk_level": (
                    item.observed_risk_level.value if item.observed_risk_level else None
                ),
                "created_at": item.created_at.isoformat(),
            }
            for item in scenarios[:5]
        ],
        "recent_repositories": recent_repositories,
        "recent_alerts": recent_alerts,
        "recent_jobs": recent_jobs,
        "dependency_trends": dependency_trends,
    }


@router.get("/repositories/{repo_id}", response_model=RepositoryDetail)
def get_repository(
    repo_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> RepositoryDetail:
    repo = require_repository_access(db, repo_id, current_user)
    snaps = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id == repo_id)
        .order_by(Snapshot.created_at.desc())
    ).all()
    detail = RepositoryDetail.model_validate(repo)
    detail.snapshots = [SnapshotSummary.model_validate(s) for s in snaps]
    return detail


@router.delete("/repositories/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(
    repo_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> None:
    repo = require_repository_access(db, repo_id, current_user)
    active_jobs = db.scalars(
        select(Job).where(
            Job.repository_id == repo_id,
            Job.status.in_(("queued", "running")),
        )
    ).all()
    if active_jobs:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Repository has queued or running jobs and cannot be deleted.",
        )
    storage_path = Path(repo.storage_path)
    from app.config import get_settings

    root = get_settings().repo_storage_root.resolve()
    candidate = storage_path.resolve(strict=False)
    if candidate == root:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Refusing to delete the repository storage root.",
        )
    try:
        candidate.relative_to(root)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Repository storage path escapes the configured storage root.",
        ) from exc

    db.delete(repo)
    db.commit()
    safe_delete_repository_storage(storage_path)


@router.post(
    "/repositories/{repo_id}/snapshots",
    response_model=JobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def create_snapshots(
    repo_id: UUID,
    payload: SnapshotCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobAcceptedResponse:
    repo = require_repository_access(db, repo_id, current_user)
    job = Job(
        job_type="ingest",
        repository_id=repo.id,
        status="queued",
        progress_pct=0,
        current_step="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    _dispatch_ingest(job, repo, payload.commit_shas)
    db.commit()
    return JobAcceptedResponse(
        job_id=job.id,
        status=job.status,
        poll_url=f"/api/v1/jobs/{job.id}",
    )
