from __future__ import annotations

from datetime import datetime
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field


class PackageNodeDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    ecosystem: str
    specifier: str | None = None
    resolved_version: str | None = None
    is_direct: bool
    depth: int
    pypi_metadata: dict
    source: str
    vulnerability_count: int = 0
    latest_version: str | None = None
    is_outdated: bool = False
    dependency_scope: str = "runtime"
    dependency_group: str | None = None


class DependencyEdgeDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    parent_node_id: UUID | None = None
    child_node_id: UUID
    parent_name: str | None = None
    child_name: str
    constraint_expr: str
    edge_type: str
    extras: list
    environment_marker: str | None = None


class GraphResponse(BaseModel):
    snapshot_id: UUID
    commit_sha: str
    nodes: list[PackageNodeDTO]
    edges: list[DependencyEdgeDTO]
    stats: dict
    graph_status: str = "available"
    status_message: str = ""
    group_nodes: list[dict] = Field(default_factory=list)
    group_edges: list[dict] = Field(default_factory=list)
    unresolved_details: list[dict] = Field(default_factory=list)


class SnapshotDiffResponse(BaseModel):
    base_snapshot_id: UUID
    target_snapshot_id: UUID
    added: list[dict]
    removed: list[dict]
    upgraded: list[dict]
    downgraded: list[dict]
    unchanged: list[dict] = Field(default_factory=list)
    unchanged_count: int
    edge_changes: dict[str, list[dict]]
    identical: bool = False


class ApiUsageDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    snapshot_id: UUID
    package_name: str
    file_path: str
    line_number: int
    col_offset: int
    symbol_path: str
    usage_kind: str
    snippet: str


class VulnerabilityDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    package_name: str
    advisory_id: str
    aliases: list
    severity: str
    cvss_score: float | None = None
    affected_ranges: list = Field(default_factory=list)
    fixed_versions: list
    summary: str
    risk_category: str = "medium"
    retrieved_at: datetime


class PackageVersionComparison(BaseModel):
    snapshot_id: UUID
    package_name: str
    current_version: str | None = None
    compared_version: str | None = None
    compatibility_status: str = "candidate_unavailable"
    available_versions: list[str] = Field(default_factory=list)
    latest_version: str | None = None
    metadata_error: str | None = None
    api_changes: list[dict] = Field(default_factory=list)
    api_usages: list[ApiUsageDTO] = Field(default_factory=list)
    osv_advisories: list[VulnerabilityDTO] = Field(default_factory=list)
    blast_radius: dict = Field(default_factory=dict)
