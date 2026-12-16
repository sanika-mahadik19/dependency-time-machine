"""Add approval status and reviewer comments

Revision ID: 0002_approval_status
Revises: 0001_initial_schema
"""

from __future__ import annotations

import sqlalchemy as sa

from alembic import op

revision = "0002_approval_status"
down_revision = "0001_initial_schema"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "approvals",
        sa.Column("status", sa.String(length=32), nullable=False, server_default="approved"),
    )
    op.add_column(
        "approvals",
        sa.Column("reviewer_comment", sa.Text(), nullable=False, server_default=""),
    )
    op.alter_column("approvals", "status", server_default=None)
    op.alter_column("approvals", "reviewer_comment", server_default=None)


def downgrade() -> None:
    op.drop_column("approvals", "reviewer_comment")
    op.drop_column("approvals", "status")
