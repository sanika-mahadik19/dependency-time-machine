from __future__ import annotations

from fastapi import APIRouter

from app.api.v1.auth import router as auth_router
from app.api.v1.chat import router as chat_router
from app.api.v1.health import router as health_router
from app.api.v1.jobs import router as jobs_router
from app.api.v1.repositories import router as repositories_router
from app.api.v1.scenarios import router as scenarios_router
from app.api.v1.snapshots import router as snapshots_router

api_router = APIRouter()
api_router.include_router(health_router, tags=["health"])
api_router.include_router(auth_router, tags=["auth"])
api_router.include_router(chat_router, tags=["chat"])
api_router.include_router(repositories_router, tags=["repositories"])
api_router.include_router(snapshots_router, tags=["snapshots"])
api_router.include_router(scenarios_router, tags=["scenarios"])
api_router.include_router(jobs_router, tags=["jobs"])
