from __future__ import annotations

from datetime import datetime
from typing import Any, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.schemas.common import EvidenceRef


class RiskReasonDTO(BaseModel):
    rule_id: str
    signal_name: str
    points: int
    evidence_type: Literal["observed", "static", "inferred"]
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    summary: str


class FindingDTO(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    category: str
    severity: Literal["info", "low", "medium", "high", "critical"]
    evidence_type: Literal["observed", "static", "inferred"]
    title: str
    explanation: str
    affected_paths: list[str] = Field(default_factory=list)
    evidence_refs: list[EvidenceRef] = Field(default_factory=list)
    uncertainty: str | None = None


class ScenarioCreateRequest(BaseModel):
    base_snapshot_id: UUID
    name: str = Field(min_length=1, max_length=255)
    target_packages: dict[str, str] = Field(min_length=1)
    test_selection_mode: Literal["full", "targeted"] = "full"


class ScenarioRunRequest(BaseModel):
    run_baseline: bool = True
    enable_llm_investigation: bool = True


class ScenarioSummary(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    repository_id: UUID
    base_snapshot_id: UUID
    name: str
    target_packages: dict[str, str]
    status: str
    static_risk_level: str | None = None
    static_risk_score: int | None = None
    observed_risk_level: str | None = None
    test_selection_mode: str
    created_at: datetime
    completed_at: datetime | None = None


class ScenarioDetail(ScenarioSummary):
    resolution_result: dict[str, Any] = Field(default_factory=dict)
    static_risk_reasons: list[RiskReasonDTO] = Field(default_factory=list)
    observed_risk_reasons: list[RiskReasonDTO] = Field(default_factory=list)
