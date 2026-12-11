from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel


class PaginatedResponse[T](BaseModel):
    items: list[T]
    total: int
    limit: int
    offset: int


class EvidenceRef(BaseModel):
    type: Literal[
        "test_run",
        "finding",
        "api_usage",
        "api_change",
        "vulnerability",
        "graph_path",
    ]
    id: UUID
    detail: str


class JobAcceptedResponse(BaseModel):
    job_id: UUID
    status: str = "queued"
    poll_url: str


class JobStatusResponse(BaseModel):
    id: UUID
    job_type: str
    repository_id: UUID | None = None
    scenario_id: UUID | None = None
    status: str
    progress_pct: int
    current_step: str | None = None
    error_message: str | None = None
    result_ref: dict
