from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, require_job_access
from app.db.session import get_db
from app.models.auth import User
from app.schemas.common import JobStatusResponse

router = APIRouter()


@router.get("/jobs/{job_id}", response_model=JobStatusResponse)
def get_job_status(
    job_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobStatusResponse:
    """Poll asynchronous background job state."""
    job = require_job_access(db, job_id, current_user)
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
