"""Add generated_reports table for persisted repository and portfolio reports

Revision ID: 0004_generated_reports
Revises: 0003_users_sessions
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0004_generated_reports"
down_revision = "0003_users_sessions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "generated_reports",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True, nullable=False),
        sa.Column(
            "owner_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("users.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("report_type", sa.String(length=32), nullable=False),
        sa.Column(
            "repository_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("repositories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("title", sa.String(length=255), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False, server_default="completed"),
        sa.Column("payload_hash", sa.String(length=64), nullable=False),
        sa.Column("markdown", sa.Text(), nullable=False),
        sa.Column(
            "report_data",
            postgresql.JSONB(astext_type=sa.Text()),
            nullable=False,
            server_default=sa.text("'{}'::jsonb"),
        ),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.text("CURRENT_TIMESTAMP"),
        ),
    )
    op.create_index("ix_generated_reports_owner_id", "generated_reports", ["owner_id"])
    op.create_index("ix_generated_reports_repository_id", "generated_reports", ["repository_id"])
    op.alter_column("generated_reports", "status", server_default=None)
    op.alter_column("generated_reports", "report_data", server_default=None)


def downgrade() -> None:
    op.drop_index("ix_generated_reports_repository_id", table_name="generated_reports")
    op.drop_index("ix_generated_reports_owner_id", table_name="generated_reports")
    op.drop_table("generated_reports")
