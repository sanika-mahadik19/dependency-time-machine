from __future__ import annotations

import re
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.deps import get_current_user, validate_request_origin
from app.core.security import (
    generate_session_token,
    hash_password,
    hash_session_token,
    validate_password_strength,
    verify_password,
)
from app.db.session import get_db
from app.models.auth import User, UserSession
from app.schemas.auth import (
    AuthMessageResponse,
    LoginRequest,
    ProfileUpdateRequest,
    RegisterRequest,
    UserProfileResponse,
)

router = APIRouter()

EMAIL_REGEX = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def _normalize_email(raw_email: str) -> str:
    email = raw_email.strip().lower()
    if not EMAIL_REGEX.fullmatch(email):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please provide a valid email address.",
        )
    return email


def _create_session_cookie(
    *,
    db: Session,
    user: User,
    request: Request,
    response: Response,
) -> None:
    settings = get_settings()
    raw_token = generate_session_token()
    now = datetime.now(UTC)
    expires_at = now + timedelta(hours=max(1, settings.session_ttl_hours))
    user_agent = (request.headers.get("user-agent") or "")[:255] or None
    session = UserSession(
        user_id=user.id,
        token_hash=hash_session_token(raw_token),
        created_at=now,
        expires_at=expires_at,
        last_seen_at=now,
        user_agent=user_agent,
    )
    db.add(session)
    db.commit()

    response.set_cookie(
        key=settings.session_cookie_name,
        value=raw_token,
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
        max_age=max(3600, settings.session_ttl_hours * 3600),
        path="/",
    )


@router.post("/auth/register", response_model=AuthMessageResponse, status_code=status.HTTP_201_CREATED)
def register_user(
    payload: RegisterRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    """Create a new user account and establish an authenticated HttpOnly session."""
    validate_request_origin(request)
    email = _normalize_email(payload.email)
    full_name = payload.full_name.strip()
    if not full_name:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Full name cannot be blank.",
        )
    try:
        validate_password_strength(payload.password)
    except ValueError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(exc),
        ) from exc

    existing = db.scalar(select(User).where(User.email == email))
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account with this email already exists.",
        )

    user = User(
        email=email,
        full_name=full_name,
        password_hash=hash_password(payload.password),
        role="reviewer",
        is_active=True,
    )
    db.add(user)
    db.flush()
    _create_session_cookie(db=db, user=user, request=request, response=response)
    db.refresh(user)
    return AuthMessageResponse(
        message="Account created successfully.",
        user=UserProfileResponse.model_validate(user),
    )


@router.post("/auth/login", response_model=AuthMessageResponse)
def login_user(
    payload: LoginRequest,
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    """Authenticate an existing user and set an HttpOnly session cookie."""
    validate_request_origin(request)
    email = _normalize_email(payload.email)
    user = db.scalar(select(User).where(User.email == email))
    if user is None or not verify_password(payload.password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid email or password.",
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account is disabled.",
        )

    _create_session_cookie(db=db, user=user, request=request, response=response)
    return AuthMessageResponse(
        message="Signed in successfully.",
        user=UserProfileResponse.model_validate(user),
    )


@router.post("/auth/logout", response_model=AuthMessageResponse)
def logout_user(
    request: Request,
    response: Response,
    db: Session = Depends(get_db),
) -> AuthMessageResponse:
    """Revoke the current server-side session and clear the session cookie."""
    validate_request_origin(request)
    settings = get_settings()
    raw_token = request.cookies.get(settings.session_cookie_name)
    if raw_token:
        token_digest = hash_session_token(raw_token)
        session_row = db.scalar(
            select(UserSession).where(UserSession.token_hash == token_digest)
        )
        if session_row is not None and session_row.revoked_at is None:
            session_row.revoked_at = datetime.now(UTC)
            db.commit()

    response.delete_cookie(
        key=settings.session_cookie_name,
        path="/",
        httponly=True,
        secure=settings.cookie_secure,
        samesite=settings.cookie_samesite,
    )
    return AuthMessageResponse(message="Signed out successfully.", user=None)


@router.get("/auth/me", response_model=UserProfileResponse)
def get_me(current_user: User = Depends(get_current_user)) -> UserProfileResponse:
    """Return the currently authenticated user profile."""
    return UserProfileResponse.model_validate(current_user)


@router.patch("/auth/me", response_model=UserProfileResponse)
def update_me(
    payload: ProfileUpdateRequest,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> UserProfileResponse:
    """Update profile name or rotate password for the authenticated user."""
    settings = get_settings()
    if payload.full_name is not None:
        cleaned = payload.full_name.strip()
        if not cleaned:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Full name cannot be blank.",
            )
        current_user.full_name = cleaned

    if payload.new_password is not None:
        if not payload.current_password or not verify_password(
            payload.current_password, current_user.password_hash
        ):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Current password is incorrect.",
            )
        try:
            validate_password_strength(payload.new_password)
        except ValueError as exc:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(exc),
            ) from exc
        current_user.password_hash = hash_password(payload.new_password)

        raw_token = request.cookies.get(settings.session_cookie_name)
        current_digest = hash_session_token(raw_token) if raw_token else ""
        db.execute(
            update(UserSession)
            .where(
                UserSession.user_id == current_user.id,
                UserSession.token_hash != current_digest,
                UserSession.revoked_at.is_(None),
            )
            .values(revoked_at=datetime.now(UTC))
        )

    db.add(current_user)
    db.commit()
    db.refresh(current_user)
    return UserProfileResponse.model_validate(current_user)
