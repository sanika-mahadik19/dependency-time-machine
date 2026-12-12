from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class RepositoryCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=255)
    source_type: Literal["local_path", "git_url"]
    source_uri: str = Field(min_length=1, max_length=2048)
    commits: list[str] = Field(default_factory=list, max_length=10)
    test_command: str = Field(default="pytest", min_length=1, max_length=512)
    python_version: str = Field(
        default="3.12",
        max_length=16,
        pattern=r"^\d+\.\d+(?:\.\d+)?$",
    )


class RepositorySummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    slug: str
    ecosystem: str
    source_type: str
    default_branch: str
    test_command: str
    python_version: str
    created_at: datetime


class SnapshotSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    commit_sha: str
    commit_message: str | None = None
    committed_at: datetime | None = None
    manifest_hashes: dict
    analyzer_version: str
    status: str
    stats: dict
    created_at: datetime


class RepositoryDetail(RepositorySummary):
    source_uri: str
    snapshots: list[SnapshotSummary] = Field(default_factory=list)


class RepositoryIngestAccepted(BaseModel):
    repository: RepositorySummary
    job_id: UUID
    status: str
    poll_url: str


class SnapshotCreateRequest(BaseModel):
    commit_shas: list[str] = Field(min_length=1, max_length=10)
