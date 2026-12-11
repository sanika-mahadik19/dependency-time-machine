from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, Field


class GroundedClaim(BaseModel):
    statement: str = Field(max_length=500)
    cited_evidence_ids: list[UUID] = Field(min_length=1)
    confidence_note: str = Field(max_length=250)


class MinimalFixHint(BaseModel):
    target_file_or_manifest: str = Field(max_length=300)
    description: str = Field(max_length=500)
    proposed_diff_or_pin: str = Field(max_length=1500)
    cited_evidence_ids: list[UUID] = Field(min_length=1)


class FailureReportLLMOutput(BaseModel):
    root_cause_summary: str = Field(max_length=1000)
    claims: list[GroundedClaim] = Field(min_length=1, max_length=10)
    suggested_next_steps: list[str] = Field(min_length=1, max_length=6)
    minimal_fix_hints: list[MinimalFixHint] = Field(default_factory=list, max_length=3)
    limitations_and_uncertainty: str = Field(max_length=500)
