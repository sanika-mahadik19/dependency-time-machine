from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.db.session import get_db
from app.models.governance import Job
from app.schemas.common import JobStatusResponse

router = APIRouter()


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job_status(job_id: UUID, db: Session = Depends(get_db)) -> JobStatusResponse:
    """Poll asynchronous background job state."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job {job_id} not found",
        )
    return JobStatusResponse(
        id=job.id,
        job_type=job.job_type,
        repository_id=job.repository_id,
        scenario_id=job.scenario_id,
        status=job.status,
        progress_pct=job.progress_pct,
        current_step=job.current_step,
        error_message=job.error_message,
        result_ref=job.result_ref,
    )
