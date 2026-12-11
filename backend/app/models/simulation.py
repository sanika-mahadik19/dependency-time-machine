from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin
from app.models.repository import (
    EvidenceType,
    JSONType,
    RiskLevel,
    ScenarioStatus,
    evidence_type_enum,
    risk_level_enum,
    scenario_status_enum,
)


class UpgradeScenario(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "upgrade_scenarios"

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    base_snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    target_packages: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    status: Mapped[ScenarioStatus] = mapped_column(
        scenario_status_enum,
        default=ScenarioStatus.PENDING,
        nullable=False,
    )
    resolution_result: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    static_risk_level: Mapped[RiskLevel | None] = mapped_column(risk_level_enum, nullable=True)
    static_risk_score: Mapped[int | None] = mapped_column(Integer, nullable=True)
    static_risk_reasons: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    observed_risk_level: Mapped[RiskLevel | None] = mapped_column(risk_level_enum, nullable=True)
    observed_risk_reasons: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    test_selection_mode: Mapped[str] = mapped_column(String(32), default="full", nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    repository: Mapped[Repository] = relationship(back_populates="scenarios")  # noqa: F821
    test_runs: Mapped[list[TestRun]] = relationship(
        back_populates="scenario",
        cascade="all, delete-orphan",
    )
    findings: Mapped[list[Finding]] = relationship(  # noqa: F821
        back_populates="scenario",
        cascade="all, delete-orphan",
    )
    recommendations: Mapped[list[Recommendation]] = relationship(
        back_populates="scenario",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_scenarios_repo_created", "repository_id", "created_at"),
        Index("ix_scenarios_base_snapshot", "base_snapshot_id"),
    )


class TestRun(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "test_runs"

    scenario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
        nullable=False,
    )
    run_role: Mapped[str] = mapped_column(String(32), nullable=False)
    container_image: Mapped[str] = mapped_column(String(255), nullable=False)
    command: Mapped[str] = mapped_column(Text, nullable=False)
    env_metadata: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    exit_code: Mapped[int] = mapped_column(Integer, nullable=False)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False)
    total_tests: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    passed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    failed_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    error_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    unexecuted_tests: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    test_cases: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    coverage_summary: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    logs_excerpt: Mapped[str] = mapped_column(Text, default="", nullable=False)

    scenario: Mapped[UpgradeScenario] = relationship(back_populates="test_runs")

    __table_args__ = (Index("ix_test_runs_scenario_role", "scenario_id", "run_role"),)


class Recommendation(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "recommendations"

    scenario_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
        nullable=False,
    )
    rank: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    plan_type: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_plan: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    evidence_type: Mapped[EvidenceType] = mapped_column(evidence_type_enum, nullable=False)
    validation_status: Mapped[str] = mapped_column(
        String(32),
        default="unverified",
        nullable=False,
    )
    validation_test_run_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("test_runs.id", ondelete="SET NULL"),
        nullable=True,
    )
    rationale: Mapped[str] = mapped_column(Text, nullable=False)
    trade_offs: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)

    scenario: Mapped[UpgradeScenario] = relationship(back_populates="recommendations")
