from __future__ import annotations

import uuid

from sqlalchemy import Boolean, ForeignKey, Index, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, UUIDPrimaryKeyMixin
from app.models.repository import JSONType


class PackageNode(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "package_nodes"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"),
        nullable=False,
    )
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    ecosystem: Mapped[str] = mapped_column(String(32), default="pypi", nullable=False)
    specifier: Mapped[str | None] = mapped_column(String(255), nullable=True)
    resolved_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    is_direct: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    depth: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    pypi_metadata: Mapped[dict] = mapped_column(JSONType, default=dict, nullable=False)
    source: Mapped[str] = mapped_column(String(64), default="pypi", nullable=False)

    snapshot: Mapped[Snapshot] = relationship(back_populates="package_nodes")  # noqa: F821
    vulnerabilities: Mapped[list[VulnerabilityRecord]] = relationship(  # noqa: F821
        back_populates="package_node",
        cascade="all, delete-orphan",
    )

    __table_args__ = (
        UniqueConstraint("snapshot_id", "name", name="uq_package_nodes_snapshot_name"),
        Index("ix_package_nodes_name", "name"),
    )


class DependencyEdge(UUIDPrimaryKeyMixin, Base):
    __tablename__ = "dependency_edges"

    snapshot_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("snapshots.id", ondelete="CASCADE"),
        nullable=False,
    )
    parent_node_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("package_nodes.id", ondelete="CASCADE"),
        nullable=True,
    )
    child_node_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("package_nodes.id", ondelete="CASCADE"),
        nullable=False,
    )
    constraint_expr: Mapped[str] = mapped_column(String(255), default="", nullable=False)
    edge_type: Mapped[str] = mapped_column(String(32), nullable=False)
    extras: Mapped[list] = mapped_column(JSONType, default=list, nullable=False)
    environment_marker: Mapped[str | None] = mapped_column(String(255), nullable=True)

    snapshot: Mapped[Snapshot] = relationship(back_populates="dependency_edges")  # noqa: F821

    __table_args__ = (
        Index("ix_dep_edges_snapshot", "snapshot_id"),
        Index("ix_dep_edges_parent", "parent_node_id"),
        Index("ix_dep_edges_child", "child_node_id"),
    )
