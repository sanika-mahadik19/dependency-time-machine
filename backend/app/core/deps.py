from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.security import hash_session_token
from app.db.session import get_db
from app.models.auth import User, UserSession
from app.models.governance import Job
from app.models.repository import Repository, Snapshot
from app.models.simulation import UpgradeScenario

UNSAFE_HTTP_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _as_utc(dt: datetime) -> datetime:
    if dt.tzinfo is None:
        return dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def validate_request_origin(request: Request) -> None:
    """Reject cross-origin cookie-bearing state changes when Origin header is untrusted."""
    if request.method.upper() not in UNSAFE_HTTP_METHODS:
        return
    origin = (request.headers.get("origin") or "").strip().rstrip("/")
    if not origin:
        return
    allowed = {value.strip().rstrip("/") for value in get_settings().cors_origins if value.strip()}
    if origin not in allowed:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Cross-origin state-changing request rejected.",
        )


def get_current_user(request: Request, db: Session = Depends(get_db)) -> User:
    """Resolve and validate the authenticated user from the HttpOnly session cookie."""
    validate_request_origin(request)
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required.",
        )

    token_digest = hash_session_token(raw_token)
    session_row = db.scalar(
        select(UserSession).where(UserSession.token_hash == token_digest)
    )
    now = datetime.now(UTC)
    if (
        session_row is None
        or session_row.revoked_at is not None
        or _as_utc(session_row.expires_at) <= now
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Session is invalid or has expired.",
        )

    user = db.get(User, session_row.user_id)
    if user is None or not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="User account is inactive or unavailable.",
        )
    return user


def require_repository_access(
    db: Session,
    repo_id: UUID,
    current_user: User,
) -> Repository:
    """Ensure the repository exists and is owned by the current user (or admin)."""
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Repository not found",
        )
    if current_user.role != "admin" and repo.owner_id != current_user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this repository.",
        )
    return repo


def require_snapshot_access(
    db: Session,
    snapshot_id: UUID,
    current_user: User,
) -> Snapshot:
    """Ensure the snapshot exists and belongs to a repository the current user can access."""
    snap = db.get(Snapshot, snapshot_id)
    if snap is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Snapshot not found",
        )
    require_repository_access(db, snap.repository_id, current_user)
    return snap


def require_scenario_access(
    db: Session,
    scenario_id: UUID,
    current_user: User,
) -> UpgradeScenario:
    """Ensure the upgrade scenario exists and belongs to a repository the current user can access."""
    scenario = db.get(UpgradeScenario, scenario_id)
    if scenario is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Scenario not found",
        )
    require_repository_access(db, scenario.repository_id, current_user)
    return scenario


def require_job_access(
    db: Session,
    job_id: UUID,
    current_user: User,
) -> Job:
    """Ensure the background job belongs to a repository owned by the current user."""
    job = db.get(Job, job_id)
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Job {job_id} not found",
        )
    if job.repository_id is not None:
        require_repository_access(db, job.repository_id, current_user)
    elif job.scenario_id is not None:
        require_scenario_access(db, job.scenario_id, current_user)
    elif current_user.role != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="You do not have access to this job.",
        )
    return job
