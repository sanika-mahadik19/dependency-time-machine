from __future__ import annotations

import logging
import shutil
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.analysis import VulnerabilityRecord
from app.models.governance import Job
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
    db: Session = Depends(get_db),
) -> RepositoryIngestAccepted:
    """Register a repository via local path or Git URL and enqueue initial ingestion."""
    source_uri = validate_repository_source(payload.source_type, payload.source_uri)
    repo, job = create_repository_record(
        db,
        name=payload.name,
        source_type=payload.source_type,
        source_uri=source_uri,
        test_command=payload.test_command,
        python_version=payload.python_version,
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
    db: Session = Depends(get_db),
) -> PaginatedResponse[RepositorySummary]:
    total = db.scalar(select(func.count()).select_from(Repository)) or 0
    rows = db.scalars(
        select(Repository).order_by(Repository.created_at.desc()).limit(limit).offset(offset)
    ).all()
    return PaginatedResponse(
        items=[RepositorySummary.model_validate(r) for r in rows],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/dashboard/summary")
def get_dashboard_summary(db: Session = Depends(get_db)) -> dict:
    """Return aggregate dashboard metrics from persisted repository data."""
    repository_count = db.scalar(select(func.count()).select_from(Repository)) or 0
    snapshot_count = db.scalar(select(func.count()).select_from(Snapshot)) or 0
    pending_simulations = db.scalar(
        select(func.count())
        .select_from(UpgradeScenario)
        .where(UpgradeScenario.status.in_(("pending", "resolving", "simulating")))
    ) or 0
    vulnerability_count = db.scalar(select(func.count()).select_from(VulnerabilityRecord)) or 0
    failed_jobs = db.scalar(
        select(func.count()).select_from(Job).where(Job.status == "failed")
    ) or 0
    recent_scenarios = db.scalars(
        select(UpgradeScenario)
        .order_by(UpgradeScenario.created_at.desc())
        .limit(5)
    ).all()
    return {
        "repository_count": repository_count,
        "snapshot_count": snapshot_count,
        "pending_simulations": pending_simulations,
        "vulnerability_count": vulnerability_count,
        "failed_jobs": failed_jobs,
        "recent_scenarios": [
            {
                "id": str(item.id),
                "repository_id": str(item.repository_id),
                "name": item.name,
                "status": item.status.value if hasattr(item.status, "value") else str(item.status),
                "static_risk_level": (
                    item.static_risk_level.value if item.static_risk_level else None
                ),
                "created_at": item.created_at.isoformat(),
            }
            for item in recent_scenarios
        ],
    }


@router.get("/repositories/{repo_id}", response_model=RepositoryDetail)
def get_repository(repo_id: UUID, db: Session = Depends(get_db)) -> RepositoryDetail:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")
    snaps = db.scalars(
        select(Snapshot)
        .where(Snapshot.repository_id == repo_id)
        .order_by(Snapshot.created_at.desc())
    ).all()
    detail = RepositoryDetail.model_validate(repo)
    detail.snapshots = [SnapshotSummary.model_validate(s) for s in snaps]
    return detail


@router.delete("/repositories/{repo_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_repository(repo_id: UUID, db: Session = Depends(get_db)) -> None:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")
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
    db: Session = Depends(get_db),
) -> JobAcceptedResponse:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")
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
