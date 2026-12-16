"""Initial schema for Dependency Time Machine

Revision ID: 0001_initial_schema
Revises:
Create Date: 2026-12-11
"""

from __future__ import annotations

import sqlalchemy as sa
from sqlalchemy.dialects import postgresql

from alembic import op

revision = "0001_initial_schema"
down_revision = None
branch_labels = None
depends_on = None

evidence_type_enum = postgresql.ENUM(
    "observed", "static", "inferred", name="evidence_type_enum", create_type=False
)
severity_enum = postgresql.ENUM(
    "info", "low", "medium", "high", "critical", name="severity_enum", create_type=False
)
risk_level_enum = postgresql.ENUM(
    "low", "medium", "high", "critical", name="risk_level_enum", create_type=False
)
scenario_status_enum = postgresql.ENUM(
    "pending",
    "resolving",
    "simulating",
    "completed",
    "failed",
    "cancelled",
    name="scenario_status_enum",
    create_type=False,
)


def upgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"
    json_type = postgresql.JSONB(astext_type=sa.Text()) if is_pg else sa.JSON()
    uuid_type = postgresql.UUID(as_uuid=True) if is_pg else sa.Uuid(as_uuid=True)

    if is_pg:
        evidence_type_enum.create(bind, checkfirst=True)
        severity_enum.create(bind, checkfirst=True)
        risk_level_enum.create(bind, checkfirst=True)
        scenario_status_enum.create(bind, checkfirst=True)

    op.create_table(
        "repositories",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("slug", sa.String(255), nullable=False, unique=True),
        sa.Column("ecosystem", sa.String(32), nullable=False, server_default="python"),
        sa.Column("source_type", sa.String(32), nullable=False),
        sa.Column("source_uri", sa.Text(), nullable=False),
        sa.Column("storage_path", sa.Text(), nullable=False),
        sa.Column("default_branch", sa.String(128), nullable=False, server_default="main"),
        sa.Column("github_installation_id", sa.BigInteger(), nullable=True),
        sa.Column("github_repo_full_name", sa.String(255), nullable=True),
        sa.Column("test_command", sa.String(512), nullable=False, server_default="pytest"),
        sa.Column("python_version", sa.String(16), nullable=False, server_default="3.12"),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_repositories_slug", "repositories", ["slug"])
    op.create_index("ix_repositories_github_repo", "repositories", ["github_repo_full_name"])

    op.create_table(
        "api_changes",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("package_name", sa.String(255), nullable=False),
        sa.Column("symbol_path", sa.String(512), nullable=False),
        sa.Column("change_type", sa.String(32), nullable=False),
        sa.Column("introduced_in_version", sa.String(64), nullable=False),
        sa.Column("removed_in_version", sa.String(64), nullable=True),
        sa.Column("replacement_symbol", sa.String(512), nullable=True),
        sa.Column("details", sa.Text(), nullable=False),
        sa.Column("source_url", sa.Text(), nullable=True),
    )
    op.create_index("ix_api_changes_pkg_sym", "api_changes", ["package_name", "symbol_path"])

    op.create_table(
        "snapshots",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "repository_id",
            uuid_type,
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("commit_sha", sa.String(64), nullable=False),
        sa.Column("commit_message", sa.Text(), nullable=True),
        sa.Column("committed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("manifest_hashes", json_type, nullable=False),
        sa.Column("lockfile_data", json_type, nullable=False),
        sa.Column("analyzer_version", sa.String(32), nullable=False),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("stats", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.UniqueConstraint(
            "repository_id", "commit_sha", "analyzer_version", name="uq_snapshots_repo_commit"
        ),
    )
    op.create_index(
        "ix_snapshots_repo_created", "snapshots", ["repository_id", "committed_at"]
    )

    op.create_table(
        "eval_cases",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("project_group", sa.String(255), nullable=False),
        sa.Column("split", sa.String(16), nullable=False),
        sa.Column(
            "repository_id",
            uuid_type,
            sa.ForeignKey("repositories.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("repo_url", sa.Text(), nullable=False),
        sa.Column("base_commit", sa.String(64), nullable=False),
        sa.Column("package_name", sa.String(255), nullable=False),
        sa.Column("from_version", sa.String(64), nullable=False),
        sa.Column("to_version", sa.String(64), nullable=False),
        sa.Column("actual_outcome", sa.String(32), nullable=False),
        sa.Column("actual_affected_files", json_type, nullable=False),
        sa.Column("notes", sa.Text(), nullable=False),
    )

    op.create_table(
        "package_nodes",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "snapshot_id",
            uuid_type,
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("ecosystem", sa.String(32), nullable=False),
        sa.Column("specifier", sa.String(255), nullable=True),
        sa.Column("resolved_version", sa.String(64), nullable=True),
        sa.Column("is_direct", sa.Boolean(), nullable=False),
        sa.Column("depth", sa.Integer(), nullable=False),
        sa.Column("pypi_metadata", json_type, nullable=False),
        sa.Column("source", sa.String(64), nullable=False),
        sa.UniqueConstraint("snapshot_id", "name", name="uq_package_nodes_snapshot_name"),
    )
    op.create_index("ix_package_nodes_name", "package_nodes", ["name"])

    op.create_table(
        "api_usages",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "snapshot_id",
            uuid_type,
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("package_name", sa.String(255), nullable=False),
        sa.Column("file_path", sa.Text(), nullable=False),
        sa.Column("line_number", sa.Integer(), nullable=False),
        sa.Column("col_offset", sa.Integer(), nullable=False),
        sa.Column("symbol_path", sa.String(512), nullable=False),
        sa.Column("usage_kind", sa.String(32), nullable=False),
        sa.Column("snippet", sa.Text(), nullable=False),
    )
    op.create_index("ix_api_usages_snap_pkg", "api_usages", ["snapshot_id", "package_name"])

    op.create_table(
        "upgrade_scenarios",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "repository_id",
            uuid_type,
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "base_snapshot_id",
            uuid_type,
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("name", sa.String(255), nullable=False),
        sa.Column("target_packages", json_type, nullable=False),
        sa.Column("status", scenario_status_enum if is_pg else sa.String(32), nullable=False),
        sa.Column("resolution_result", json_type, nullable=False),
        sa.Column(
            "static_risk_level", risk_level_enum if is_pg else sa.String(32), nullable=True
        ),
        sa.Column("static_risk_score", sa.Integer(), nullable=True),
        sa.Column("static_risk_reasons", json_type, nullable=False),
        sa.Column(
            "observed_risk_level", risk_level_enum if is_pg else sa.String(32), nullable=True
        ),
        sa.Column("observed_risk_reasons", json_type, nullable=False),
        sa.Column("test_selection_mode", sa.String(32), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_index(
        "ix_scenarios_repo_created", "upgrade_scenarios", ["repository_id", "created_at"]
    )
    op.create_index("ix_scenarios_base_snapshot", "upgrade_scenarios", ["base_snapshot_id"])

    op.create_table(
        "jobs",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("celery_task_id", sa.String(128), unique=True, nullable=True),
        sa.Column("job_type", sa.String(32), nullable=False),
        sa.Column(
            "repository_id",
            uuid_type,
            sa.ForeignKey("repositories.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "scenario_id",
            uuid_type,
            sa.ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("status", sa.String(32), nullable=False),
        sa.Column("progress_pct", sa.Integer(), nullable=False),
        sa.Column("current_step", sa.String(128), nullable=True),
        sa.Column("error_message", sa.Text(), nullable=True),
        sa.Column("result_ref", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("started_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
    )

    op.create_table(
        "dependency_edges",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "snapshot_id",
            uuid_type,
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "parent_node_id",
            uuid_type,
            sa.ForeignKey("package_nodes.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "child_node_id",
            uuid_type,
            sa.ForeignKey("package_nodes.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("constraint_expr", sa.String(255), nullable=False),
        sa.Column("edge_type", sa.String(32), nullable=False),
        sa.Column("extras", json_type, nullable=False),
        sa.Column("environment_marker", sa.String(255), nullable=True),
    )
    op.create_index("ix_dep_edges_snapshot", "dependency_edges", ["snapshot_id"])
    op.create_index("ix_dep_edges_parent", "dependency_edges", ["parent_node_id"])
    op.create_index("ix_dep_edges_child", "dependency_edges", ["child_node_id"])

    op.create_table(
        "vulnerability_records",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "package_node_id",
            uuid_type,
            sa.ForeignKey("package_nodes.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("package_name", sa.String(255), nullable=False),
        sa.Column("advisory_id", sa.String(64), nullable=False),
        sa.Column("aliases", json_type, nullable=False),
        sa.Column("severity", severity_enum if is_pg else sa.String(32), nullable=False),
        sa.Column("cvss_score", sa.Numeric(4, 1), nullable=True),
        sa.Column("affected_ranges", json_type, nullable=False),
        sa.Column("fixed_versions", json_type, nullable=False),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("source", sa.String(32), nullable=False),
        sa.Column("retrieved_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_vuln_pkg_advisory", "vulnerability_records", ["package_name", "advisory_id"]
    )
    op.create_index("ix_vuln_node", "vulnerability_records", ["package_node_id"])

    op.create_table(
        "test_runs",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "scenario_id",
            uuid_type,
            sa.ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("run_role", sa.String(32), nullable=False),
        sa.Column("container_image", sa.String(255), nullable=False),
        sa.Column("command", sa.Text(), nullable=False),
        sa.Column("env_metadata", json_type, nullable=False),
        sa.Column("exit_code", sa.Integer(), nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("total_tests", sa.Integer(), nullable=False),
        sa.Column("passed_count", sa.Integer(), nullable=False),
        sa.Column("failed_count", sa.Integer(), nullable=False),
        sa.Column("error_count", sa.Integer(), nullable=False),
        sa.Column("skipped_count", sa.Integer(), nullable=False),
        sa.Column("unexecuted_tests", json_type, nullable=False),
        sa.Column("test_cases", json_type, nullable=False),
        sa.Column("coverage_summary", json_type, nullable=False),
        sa.Column("logs_excerpt", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index("ix_test_runs_scenario_role", "test_runs", ["scenario_id", "run_role"])

    op.create_table(
        "findings",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "snapshot_id",
            uuid_type,
            sa.ForeignKey("snapshots.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column(
            "scenario_id",
            uuid_type,
            sa.ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
            nullable=True,
        ),
        sa.Column("category", sa.String(64), nullable=False),
        sa.Column("severity", severity_enum if is_pg else sa.String(32), nullable=False),
        sa.Column("evidence_type", evidence_type_enum if is_pg else sa.String(32), nullable=False),
        sa.Column("title", sa.String(512), nullable=False),
        sa.Column("explanation", sa.Text(), nullable=False),
        sa.Column("affected_paths", json_type, nullable=False),
        sa.Column("evidence_refs", json_type, nullable=False),
        sa.Column("uncertainty", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_findings_scenario", "findings", ["scenario_id", "evidence_type", "severity"]
    )
    op.create_index("ix_findings_snapshot", "findings", ["snapshot_id"])

    op.create_table(
        "approvals",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "scenario_id",
            uuid_type,
            sa.ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("action", sa.String(64), nullable=False),
        sa.Column("target_ref", sa.String(255), nullable=False),
        sa.Column("payload_hash", sa.String(64), nullable=False),
        sa.Column("payload_preview", sa.Text(), nullable=False),
        sa.Column("approved_by", sa.String(255), nullable=False),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("executed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("external_url", sa.Text(), nullable=True),
    )

    op.create_table(
        "recommendations",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column(
            "scenario_id",
            uuid_type,
            sa.ForeignKey("upgrade_scenarios.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("rank", sa.Integer(), nullable=False),
        sa.Column("plan_type", sa.String(64), nullable=False),
        sa.Column("candidate_plan", json_type, nullable=False),
        sa.Column("evidence_type", evidence_type_enum if is_pg else sa.String(32), nullable=False),
        sa.Column("validation_status", sa.String(32), nullable=False),
        sa.Column(
            "validation_test_run_id",
            uuid_type,
            sa.ForeignKey("test_runs.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("rationale", sa.Text(), nullable=False),
        sa.Column("trade_offs", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )

    op.create_table(
        "audit_logs",
        sa.Column("id", uuid_type, primary_key=True),
        sa.Column("actor", sa.String(255), nullable=False),
        sa.Column("event_type", sa.String(64), nullable=False),
        sa.Column(
            "approval_id",
            uuid_type,
            sa.ForeignKey("approvals.id", ondelete="SET NULL"),
            nullable=True,
        ),
        sa.Column("event_metadata", json_type, nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    bind = op.get_bind()
    is_pg = bind.dialect.name == "postgresql"

    op.drop_table("audit_logs")
    op.drop_table("recommendations")
    op.drop_table("approvals")
    op.drop_index("ix_findings_snapshot", table_name="findings")
    op.drop_index("ix_findings_scenario", table_name="findings")
    op.drop_table("findings")
    op.drop_index("ix_test_runs_scenario_role", table_name="test_runs")
    op.drop_table("test_runs")
    op.drop_index("ix_vuln_node", table_name="vulnerability_records")
    op.drop_index("ix_vuln_pkg_advisory", table_name="vulnerability_records")
    op.drop_table("vulnerability_records")
    op.drop_index("ix_dep_edges_child", table_name="dependency_edges")
    op.drop_index("ix_dep_edges_parent", table_name="dependency_edges")
    op.drop_index("ix_dep_edges_snapshot", table_name="dependency_edges")
    op.drop_table("dependency_edges")
    op.drop_table("jobs")
    op.drop_index("ix_scenarios_base_snapshot", table_name="upgrade_scenarios")
    op.drop_index("ix_scenarios_repo_created", table_name="upgrade_scenarios")
    op.drop_table("upgrade_scenarios")
    op.drop_index("ix_api_usages_snap_pkg", table_name="api_usages")
    op.drop_table("api_usages")
    op.drop_index("ix_package_nodes_name", table_name="package_nodes")
    op.drop_table("package_nodes")
    op.drop_table("eval_cases")
    op.drop_index("ix_snapshots_repo_created", table_name="snapshots")
    op.drop_table("snapshots")
    op.drop_index("ix_api_changes_pkg_sym", table_name="api_changes")
    op.drop_table("api_changes")
    op.drop_index("ix_repositories_github_repo", table_name="repositories")
    op.drop_index("ix_repositories_slug", table_name="repositories")
    op.drop_table("repositories")

    if is_pg:
        scenario_status_enum.drop(bind, checkfirst=True)
        risk_level_enum.drop(bind, checkfirst=True)
        severity_enum.drop(bind, checkfirst=True)
        evidence_type_enum.drop(bind, checkfirst=True)
