from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from redis import Redis
from sqlalchemy import text

from app.config import get_settings
from app.db.session import SessionLocal

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/healthz")
def healthz() -> dict[str, str]:
    """Basic liveness probe."""
    return {"status": "ok"}


@router.get("/readyz")
def readyz() -> JSONResponse:
    """Readiness probe checking PostgreSQL and Redis connectivity."""
    settings = get_settings()
    checks: dict[str, str] = {"db": "error", "redis": "error"}

    try:
        with SessionLocal() as db:
            db.execute(text("SELECT 1"))
        checks["db"] = "ok"
    except Exception as exc:  # pragma: no cover - surfaced in health status
        logger.warning("Readiness DB check failed: %s", exc)

    try:
        redis_client = Redis.from_url(settings.redis_url, socket_connect_timeout=1)
        if redis_client.ping():
            checks["redis"] = "ok"
        redis_client.close()
    except Exception as exc:  # pragma: no cover - surfaced in health status
        logger.warning("Readiness Redis check failed: %s", exc)

    all_ok = all(v == "ok" for v in checks.values())
    code = status.HTTP_200_OK if all_ok else status.HTTP_503_SERVICE_UNAVAILABLE
    payload: dict[str, Any] = {"status": "ok" if all_ok else "degraded", **checks}
    return JSONResponse(status_code=code, content=payload)
