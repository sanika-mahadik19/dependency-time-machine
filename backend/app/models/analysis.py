from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import DateTime, ForeignKey, Index, Integer, Numeric, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow
from app.models.repository import (
    EvidenceType,
    JSONType,
    Severity,
    evidence_type_enum,
    severity_enum,
)


class ApiChange(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "api_changes"

    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    symbol_path: Mapped[str] = mapped_column(String(512), nullable=False)
    change_type: Mapped[str] = mapped_column(String(32), nullable=False)
    introduced_in_version: Mapped[str] = mapped_column(String(64), nullable=False)
    removed_in_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    replacement_symbol: Mapped[str | None] = mapped_column(String(512), nullable=True)
    details: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)

    __table_args__ = (Index("ix_api_changes_pkg_sym", "package_name", "symbol_path"),)


class ApiUsage(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "api_usages"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"),
        nullable=False,
    )
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    line_number: Mapped[int] = mapped_column(Integer, nullable=False)
    col_offset: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    symbol_path: Mapped[str] = mapped_column(String(512), nullable=False)
    usage_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    snippet: Mapped[str] = mapped_column(Text, default="", nullable=False)

    snapshot: Mapped[Snapshot] = relationship(back_populates="api_usages")  # noqa: F821

    __table_args__ = (Index("ix_api_usages_snap_pkg", "snapshot_id", "package_name"),)


class VulnerabilityRecord(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "vulnerability_records"

    package_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("package_nodes.id", ondelete="CASCADE"),
        nullable=True,
    )
    package_name: Mapped[str] = mapped_column(String(255), nullable=False)
    advisory_id: Mapped[str] = mapped_column(String(64), nullable=False)
    aliases: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    severity: Mapped[Severity] = mapped_column(severity_enum, nullable=False)
    cvss_score: Mapped[Decimal | None] = mapped_column(Numeric(4, 1), nullable=True)
    affected_ranges: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    fixed_versions: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    summary: Mapped[str] = mapped_column(Text, default="", nullable=False)
    source: Mapped[str] = mapped_column(String(32), default="osv", nullable=False)
    retrieved_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        nullable=False,
    )

    package_node: Mapped[PackageNode | None] = relationship(  # noqa: F821
        back_populates="vulnerabilities"
    )

    __table_args__ = (
        Index("ix_vuln_pkg_advisory", "package_name", "advisory_id"),
        Index("ix_vuln_node", "package_node_id"),
    )


class Finding(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "findings"

    snapshot_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"),
        nullable=True,
    )
    scenario_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
        nullable=True,
    )
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    severity: Mapped[Severity] = mapped_column(severity_enum, nullable=False)
    evidence_type: Mapped[EvidenceType] = mapped_column(evidence_type_enum, nullable=False)
    title: Mapped[str] = mapped_column(String(512), nullable=False)
    explanation: Mapped[str] = mapped_column(Text, nullable=False)
    affected_paths: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    evidence_refs: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    uncertainty: Mapped[str | None] = mapped_column(Text, nullable=True)

    scenario: Mapped[UpgradeScenario | None] = relationship(  # noqa: F821
        back_populates="findings"
    )

    __table_args__ = (
        Index("ix_findings_scenario", "scenario_id", "evidence_type", "severity"),
        Index("ix_findings_snapshot", "snapshot_id"),
    )
