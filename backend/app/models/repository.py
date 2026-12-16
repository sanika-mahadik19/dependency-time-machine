from __future__ import annotations

import enum
import uuid
from datetime import datetime
from typing import TYPE_CHECKING

from sqlalchemy import BigInteger, DateTime, ForeignKey, Index, String, Text, UniqueConstraint
from sqlalchemy import Enum as SQLEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship
from sqlalchemy.types import JSON

from app.db.base import Base, TimestampMixin, UUIDPrimaryKeyMixin, utcnow

if TYPE_CHECKING:
    from app.models.analysis import ApiUsage
    from app.models.graph import DependencyEdge, PackageNode
    from app.models.simulation import UpgradeScenario

JSONType = JSONB().with_variant(JSON(), "sqlite")


class EvidenceType(enum.StrEnum):
    OBSERVED = "observed"
    STATIC = "static"
    INFERRED = "inferred"


class Severity(enum.StrEnum):
    INFO = "info"
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class RiskLevel(enum.StrEnum):
    LOW = "low"
    MEDIUM = "medium"
    HIGH = "high"
    CRITICAL = "critical"


class ScenarioStatus(enum.StrEnum):
    PENDING = "pending"
    RESOLVING = "resolving"
    SIMULATING = "simulating"
    COMPLETED = "completed"
    FAILED = "failed"
    CANCELLED = "cancelled"


evidence_type_enum = SQLEnum(
    EvidenceType,
    name="evidence_type_enum",
    values_callable=lambda obj: [e.value for e in obj],
)
severity_enum = SQLEnum(
    Severity,
    name="severity_enum",
    values_callable=lambda obj: [e.value for e in obj],
)
risk_level_enum = SQLEnum(
    RiskLevel,
    name="risk_level_enum",
    values_callable=lambda obj: [e.value for e in obj],
)
scenario_status_enum = SQLEnum(
    ScenarioStatus,
    name="scenario_status_enum",
    values_callable=lambda obj: [e.value for e in obj],
)


class Repository(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "repositories"

    owner_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    slug: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    ecosystem: Mapped[str] = mapped_column(String(32), default="python", nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    source_uri: Mapped[str] = mapped_column(Text, nullable=False)
    storage_path: Mapped[str] = mapped_column(Text, nullable=False)
    default_branch: Mapped[str] = mapped_column(String(128), default="main", nullable=False)
    github_installation_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    github_repo_full_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    test_command: Mapped[str] = mapped_column(String(512), default="pytest", nullable=False)
    python_version: Mapped[str] = mapped_column(String(16), default="3.12", nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=utcnow,
        onupdate=utcnow,
        nullable=False,
    )

    snapshots: Mapped[list[Snapshot]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )
    scenarios: Mapped[list[UpgradeScenario]] = relationship(
        back_populates="repository",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        Index("ix_repositories_slug", "slug"),
        Index("ix_repositories_github_repo", "github_repo_full_name"),
    )


class Snapshot(UUIDPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "snapshots"

    repository_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("repositories.id", ondelete="CASCADE"),
        nullable=False,
    )
    commit_sha: Mapped[str] = mapped_column(String(64), nullable=False)
    commit_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    manifest_hashes: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    lockfile_data: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    analyzer_version: Mapped[str] = mapped_column(String(32), default="dtm-0.1.0", nullable=False)
    status: Mapped[str] = mapped_column(String(32), default="ready", nullable=False)
    stats: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)

    repository: Mapped[Repository] = relationship(back_populates="snapshots")
    package_nodes: Mapped[list[PackageNode]] = relationship(
        back_populates="snapshot",
        cascade="all, delete-orphan",
    )
    dependency_edges: Mapped[list[DependencyEdge]] = relationship(
        back_populates="snapshot",
        cascade="all, delete-orphan",
    )
    api_usages: Mapped[list[ApiUsage]] = relationship(
        back_populates="snapshot",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint(
            "repository_id",
            "commit_sha",
            "analyzer_version",
            name="uq_snapshots_repo_commit",
        ),
        Index("ix_snapshots_repo_created", "repository_id", "committed_at"),
    )
