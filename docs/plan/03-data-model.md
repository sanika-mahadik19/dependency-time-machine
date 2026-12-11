# 03 — PostgreSQL Data Model & Migration Plan

## 1. Entity-Relationship Diagram

```mermaid
erDiagram
    repositories ||--o{ snapshots : "has"
    repositories ||--o{ jobs : "runs"
    repositories ||--o{ eval_cases : "source_for"
    snapshots ||--o{ package_nodes : "contains"
    snapshots ||--o{ dependency_edges : "contains"
    snapshots ||--o{ api_usages : "scans"
    snapshots ||--o{ upgrade_scenarios : "baseline_for"
    package_nodes ||--o{ dependency_edges : "parent_of"
    package_nodes ||--o{ dependency_edges : "child_of"
    package_nodes ||--o{ vulnerability_records : "affected_by"
    upgrade_scenarios ||--o{ test_runs : "executes"
    upgrade_scenarios ||--o{ findings : "produces"
    upgrade_scenarios ||--o{ recommendations : "suggests"
    upgrade_scenarios ||--o{ approvals : "gates"
    approvals ||--o{ audit_logs : "records"
    snapshots ||--o{ findings : "static_findings"
```

---

## 2. Shared Enumerations & Conventions

- **Primary Keys:** `UUID` (`uuid.uuid4`), indexed primary key.
- **Timestamps:** `TIMESTAMPTZ` (`created_at`, `updated_at`) defaulting to `now()`.
- **Evidence Types (`evidence_type_enum`):** `'observed'`, `'static'`, `'inferred'`.
- **Severity (`severity_enum`):** `'info'`, `'low'`, `'medium'`, `'high'`, `'critical'`.
- **Risk Category (`risk_level_enum`):** `'low'`, `'medium'`, `'high'`, `'critical'`.
- **Scenario Status (`scenario_status_enum`):** `'pending'`, `'resolving'`, `'simulating'`, `'completed'`, `'failed'`, `'cancelled'`.

---

## 3. Core Entities (README §7)

### 3.1 `repositories` (`Repository`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `name` | `VARCHAR(255)` | `NOT NULL` | Display name |
| `slug` | `VARCHAR(255)` | `UNIQUE NOT NULL` | Normalized identifier |
| `ecosystem` | `VARCHAR(32)` | `NOT NULL DEFAULT 'python'` | MVP: `'python'` only |
| `source_type` | `VARCHAR(32)` | `NOT NULL` | `'local_path'`, `'zip_upload'`, `'git_url'`, `'github_app'` |
| `source_uri` | `TEXT` | `NOT NULL` | Sanitized path or HTTPS clone URL (never stores PAT inline) |
| `storage_path` | `TEXT` | `NOT NULL` | Controlled server clone/mirror path |
| `default_branch` | `VARCHAR(128)` | `NOT NULL DEFAULT 'main'` | |
| `github_installation_id` | `BIGINT` | `NULL` | Phase 6 GitHub App link |
| `github_repo_full_name` | `VARCHAR(255)` | `NULL` | e.g. `org/repo` |
| `test_command` | `VARCHAR(512)` | `NOT NULL DEFAULT 'pytest'` | Configurable pytest command |
| `python_version` | `VARCHAR(16)` | `NOT NULL DEFAULT '3.12'` | Target container Python tag |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `updated_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

Indexes: `ix_repositories_slug (slug)`, `ix_repositories_github_repo (github_repo_full_name)`.

### 3.2 `snapshots` (`Snapshot`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `repository_id` | `UUID` | FK -> `repositories.id` ON DELETE CASCADE, `NOT NULL` | |
| `commit_sha` | `VARCHAR(64)` | `NOT NULL` | Git SHA or content hash for ZIP uploads |
| `commit_message` | `TEXT` | `NULL` | Sanitized first line / summary |
| `committed_at` | `TIMESTAMPTZ` | `NULL` | Commit timestamp |
| `manifest_hashes` | `JSONB` | `NOT NULL DEFAULT '{}'` | `{"requirements.txt": "sha256:...", "pyproject.toml": "..."}` |
| `lockfile_data` | `JSONB` | `NOT NULL DEFAULT '{}'` | Normalized parsed constraints & frozen pins |
| `analyzer_version` | `VARCHAR(32)` | `NOT NULL` | e.g. `dtm-0.1.0` |
| `status` | `VARCHAR(32)` | `NOT NULL DEFAULT 'ready'` | `'indexing'`, `'ready'`, `'failed'` |
| `stats` | `JSONB` | `NOT NULL DEFAULT '{}'` | Node count, edge count, direct count, vuln count |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

Indexes: `uq_snapshots_repo_commit UNIQUE (repository_id, commit_sha, analyzer_version)`, `ix_snapshots_repo_created (repository_id, committed_at DESC)`.

### 3.3 `package_nodes` (`PackageNode`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `snapshot_id` | `UUID` | FK -> `snapshots.id` ON DELETE CASCADE, `NOT NULL` | |
| `name` | `VARCHAR(255)` | `NOT NULL` | PEP 503 normalized lowercase (`pydantic`) |
| `ecosystem` | `VARCHAR(32)` | `NOT NULL DEFAULT 'pypi'` | |
| `specifier` | `VARCHAR(255)` | `NULL` | Declared constraint e.g. `>=1.10,<2.0` |
| `resolved_version` | `VARCHAR(64)` | `NULL` | Exact version (`1.10.15`) or `NULL` if unresolved |
| `is_direct` | `BOOLEAN` | `NOT NULL DEFAULT false` | Declared directly in manifest |
| `depth` | `INTEGER` | `NOT NULL DEFAULT 0` | Shortest path depth from root |
| `pypi_metadata` | `JSONB` | `NOT NULL DEFAULT '{}'` | Latest version, release date, license, requires_python |
| `source` | `VARCHAR(64)` | `NOT NULL DEFAULT 'pypi'` | `'pypi'`, `'git'`, `'local'` |

Indexes: `uq_package_nodes_snapshot_name UNIQUE (snapshot_id, name)`, `ix_package_nodes_name (name)`.

### 3.4 `dependency_edges` (`DependencyEdge`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `snapshot_id` | `UUID` | FK -> `snapshots.id` ON DELETE CASCADE, `NOT NULL` | |
| `parent_node_id` | `UUID` | FK -> `package_nodes.id` ON DELETE CASCADE, `NULL` | `NULL` = root application |
| `child_node_id` | `UUID` | FK -> `package_nodes.id` ON DELETE CASCADE, `NOT NULL` | |
| `constraint_expr` | `VARCHAR(255)` | `NOT NULL DEFAULT ''` | PEP 508 specifier string |
| `edge_type` | `VARCHAR(32)` | `NOT NULL` | `'direct'` or `'transitive'` |
| `extras` | `JSONB` | `NOT NULL DEFAULT '[]'` | Requested extras e.g. `["email"]` |
| `environment_marker` | `VARCHAR(255)` | `NULL` | e.g. `python_version < "3.11"` |

Indexes: `ix_dep_edges_snapshot (snapshot_id)`, `ix_dep_edges_parent (parent_node_id)`, `ix_dep_edges_child (child_node_id)`.

### 3.5 `vulnerability_records` (`VulnerabilityRecord`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `package_node_id` | `UUID` | FK -> `package_nodes.id` ON DELETE CASCADE, `NULL` | Linked snapshot node if matched |
| `package_name` | `VARCHAR(255)` | `NOT NULL` | Normalized PyPI name |
| `advisory_id` | `VARCHAR(64)` | `NOT NULL` | e.g. `GHSA-...` or `PYSEC-...` |
| `aliases` | `JSONB` | `NOT NULL DEFAULT '[]'` | e.g. `["CVE-2024-..."]` |
| `severity` | `severity_enum` | `NOT NULL` | Mapped from CVSS v3 score |
| `cvss_score` | `NUMERIC(4,1)` | `NULL` | |
| `affected_ranges` | `JSONB` | `NOT NULL` | OSV `ranges` payload |
| `fixed_versions` | `JSONB` | `NOT NULL DEFAULT '[]'` | List of patched versions |
| `summary` | `TEXT` | `NOT NULL` | Untrusted text sanitized before UI/LLM use |
| `source` | `VARCHAR(32)` | `NOT NULL DEFAULT 'osv'` | `'osv'` |
| `retrieved_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | Cache freshness timestamp |

Indexes: `ix_vuln_pkg_advisory (package_name, advisory_id)`, `ix_vuln_node (package_node_id)`.

### 3.6 `upgrade_scenarios` (`UpgradeScenario`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `repository_id` | `UUID` | FK -> `repositories.id` ON DELETE CASCADE, `NOT NULL` | |
| `base_snapshot_id` | `UUID` | FK -> `snapshots.id` ON DELETE CASCADE, `NOT NULL` | |
| `name` | `VARCHAR(255)` | `NOT NULL` | e.g. `Upgrade pydantic 1.10.15 -> 2.8.2` |
| `target_packages` | `JSONB` | `NOT NULL` | `{"pydantic": "==2.8.2"}` |
| `status` | `scenario_status_enum` | `NOT NULL DEFAULT 'pending'` | |
| `resolution_result` | `JSONB` | `NOT NULL DEFAULT '{}'` | Resolved full lockset or pip conflict diagnostics |
| `static_risk_level` | `risk_level_enum` | `NULL` | Pre-upgrade rule-based category |
| `static_risk_score` | `INTEGER` | `NULL` | Raw rule points (0–100+, never shown as %) |
| `static_risk_reasons` | `JSONB` | `NOT NULL DEFAULT '[]'` | List of `{rule_id, points, evidence_ids, summary}` |
| `observed_risk_level` | `risk_level_enum` | `NULL` | Post-simulation category (kept strictly separate) |
| `observed_risk_reasons` | `JSONB` | `NOT NULL DEFAULT '[]'` | |
| `test_selection_mode` | `VARCHAR(32)` | `NOT NULL DEFAULT 'full'` | `'full'` or `'targeted'` |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |
| `completed_at` | `TIMESTAMPTZ` | `NULL` | |

Indexes: `ix_scenarios_repo_created (repository_id, created_at DESC)`, `ix_scenarios_base_snapshot (base_snapshot_id)`.

### 3.7 `test_runs` (`TestRun`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `scenario_id` | `UUID` | FK -> `upgrade_scenarios.id` ON DELETE CASCADE, `NOT NULL` | |
| `run_role` | `VARCHAR(32)` | `NOT NULL` | `'baseline'` or `'upgraded'` |
| `container_image` | `VARCHAR(255)` | `NOT NULL` | Tag + SHA256 digest e.g. `dtm-sandbox@sha256:...` |
| `command` | `TEXT` | `NOT NULL` | Exact executed command |
| `env_metadata` | `JSONB` | `NOT NULL DEFAULT '{}'` | Python version, installed `pip freeze`, resource limits |
| `exit_code` | `INTEGER` | `NOT NULL` | |
| `duration_ms` | `INTEGER` | `NOT NULL` | |
| `total_tests` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `passed_count` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `failed_count` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `error_count` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `skipped_count` | `INTEGER` | `NOT NULL DEFAULT 0` | |
| `unexecuted_tests` | `JSONB` | `NOT NULL DEFAULT '[]'` | Tests omitted when targeted selection ran |
| `test_cases` | `JSONB` | `NOT NULL DEFAULT '[]'` | Per-nodeid status, duration, error message, traceback |
| `coverage_summary` | `JSONB` | `NOT NULL DEFAULT '{}'` | File-level coverage map if enabled |
| `logs_excerpt` | `TEXT` | `NOT NULL DEFAULT ''` | Bounded stdout/stderr tail |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

Indexes: `ix_test_runs_scenario_role (scenario_id, run_role)`.

### 3.8 `findings` (`Finding`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `snapshot_id` | `UUID` | FK -> `snapshots.id` ON DELETE CASCADE, `NULL` | |
| `scenario_id` | `UUID` | FK -> `upgrade_scenarios.id` ON DELETE CASCADE, `NULL` | |
| `category` | `VARCHAR(64)` | `NOT NULL` | `'api_compat'`, `'conflict'`, `'blast_radius'`, `'test_failure'`, `'vulnerability'`, `'llm_explanation'` |
| `severity` | `severity_enum` | `NOT NULL` | |
| `evidence_type` | `evidence_type_enum` | `NOT NULL` | `'observed'`, `'static'`, `'inferred'` |
| `title` | `VARCHAR(512)` | `NOT NULL` | |
| `explanation` | `TEXT` | `NOT NULL` | |
| `affected_paths` | `JSONB` | `NOT NULL DEFAULT '[]'` | File paths + line numbers or dependency graph paths |
| `evidence_refs` | `JSONB` | `NOT NULL DEFAULT '[]'` | `[{"type": "test_run", "id": "...", "detail": "..."}]` |
| `uncertainty` | `TEXT` | `NULL` | Explicit statement of limitations/unverified assumptions |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

Indexes: `ix_findings_scenario (scenario_id, evidence_type, severity)`, `ix_findings_snapshot (snapshot_id)`.

### 3.9 `recommendations` (`Recommendation`)
| Column | Type | Constraints / Default | Notes |
|---|---|---|---|
| `id` | `UUID` | PK | |
| `scenario_id` | `UUID` | FK -> `upgrade_scenarios.id` ON DELETE CASCADE, `NOT NULL` | |
| `rank` | `INTEGER` | `NOT NULL DEFAULT 1` | Planner ranking (1 = best) |
| `plan_type` | `VARCHAR(64)` | `NOT NULL` | `'target_upgrade'`, `'constrained_upgrade'`, `'security_patch'`, `'code_change_hint'` |
| `candidate_plan` | `JSONB` | `NOT NULL` | Proposed package pins or minimal code diff hint |
| `evidence_type` | `evidence_type_enum` | `NOT NULL` | `'observed'` if validated in sandbox, else `'inferred'` |
| `validation_status` | `VARCHAR(32)` | `NOT NULL DEFAULT 'unverified'` | `'unverified'`, `'validated_pass'`, `'validated_fail'` |
| `validation_test_run_id` | `UUID` | FK -> `test_runs.id` ON DELETE SET NULL, `NULL` | |
| `rationale` | `TEXT` | `NOT NULL` | Grounded in evidence IDs |
| `trade_offs` | `JSONB` | `NOT NULL DEFAULT '{}'` | Unresolved vulns, package delta count, risk delta |
| `created_at` | `TIMESTAMPTZ` | `NOT NULL DEFAULT now()` | |

---

## 4. Supporting Tables

### 4.1 `api_changes` (`ApiChange`)
Curated + wheel-extracted catalog of breaking/deprecated Python API changes.
- Columns: `id` (UUID PK), `package_name` (VARCHAR 255), `symbol_path` (VARCHAR 512, e.g. `pydantic.BaseModel.dict`), `change_type` (`'removed' | 'renamed' | 'deprecated' | 'signature_changed' | 'behavior_changed'`), `introduced_in_version` (VARCHAR 64), `removed_in_version` (VARCHAR 64 NULL), `replacement_symbol` (VARCHAR 512 NULL), `details` (TEXT), `source_url` (TEXT NULL).
- Index: `ix_api_changes_pkg_sym (package_name, symbol_path)`.

### 4.2 `api_usages` (`ApiUsage`)
AST/LibCST extracted usages in a target repository snapshot.
- Columns: `id` (UUID PK), `snapshot_id` (UUID FK), `package_name` (VARCHAR 255), `file_path` (TEXT), `line_number` (INTEGER), `col_offset` (INTEGER), `symbol_path` (VARCHAR 512), `usage_kind` (`'import' | 'from_import' | 'call' | 'attribute' | 'inherit'`), `snippet` (TEXT).
- Index: `ix_api_usages_snap_pkg (snapshot_id, package_name)`.

### 4.3 `jobs` (`Job`)
Tracks async Celery execution for UI polling and observability.
- Columns: `id` (UUID PK), `celery_task_id` (VARCHAR 128 UNIQUE), `job_type` (`'ingest' | 'simulate' | 'investigate' | 'plan' | 'publish_pr'`), `repository_id` (UUID FK NULL), `scenario_id` (UUID FK NULL), `status` (`'queued' | 'running' | 'completed' | 'failed'`), `progress_pct` (INTEGER DEFAULT 0), `current_step` (VARCHAR 128 NULL), `error_message` (TEXT NULL), `result_ref` (JSONB DEFAULT '{}'), `created_at`, `started_at`, `finished_at`.

### 4.4 `approvals` (`Approval`) & `audit_logs` (`AuditLog`)
Enforces explicit human authorization before any GitHub branch/commit/PR mutation.
- `approvals`: `id` (UUID PK), `scenario_id` (UUID FK), `action` (`'create_branch' | 'push_commit' | 'publish_pr_comment' | 'update_pr'`), `target_ref` (VARCHAR 255), `payload_hash` (VARCHAR 64), `payload_preview` (TEXT), `approved_by` (VARCHAR 255), `approved_at` (TIMESTAMPTZ), `executed_at` (TIMESTAMPTZ NULL), `external_url` (TEXT NULL).
- `audit_logs`: `id` (UUID PK), `actor` (VARCHAR 255), `event_type` (VARCHAR 64), `approval_id` (UUID FK NULL), `metadata` (JSONB), `created_at` (TIMESTAMPTZ).

### 4.5 `eval_cases` (`EvalCase`)
Stores benchmark ground-truth upgrade outcomes (Phase 6) with project-level split tags.
- Columns: `id` (UUID PK), `project_group` (VARCHAR 255 NOT NULL), `split` (`'train' | 'val' | 'test'`), `repository_id` (UUID FK NULL), `repo_url` (TEXT), `base_commit` (VARCHAR 64), `package_name` (VARCHAR 255), `from_version` (VARCHAR 64), `to_version` (VARCHAR 64), `actual_outcome` (`'pass' | 'fail_api' | 'fail_conflict' | 'fail_runtime'`), `actual_affected_files` (JSONB), `notes` (TEXT).

---

## 5. First Alembic Migration Plan (`0001_initial_schema.py`)

1. Create PostgreSQL enum types (`evidence_type_enum`, `severity_enum`, `risk_level_enum`, `scenario_status_enum`).
2. Create tables in topological FK order:
   - Tier 1: `repositories`, `api_changes`
   - Tier 2: `snapshots`, `eval_cases`
   - Tier 3: `package_nodes`, `api_usages`, `upgrade_scenarios`, `jobs`
   - Tier 4: `dependency_edges`, `vulnerability_records`, `test_runs`, `findings`, `approvals`
   - Tier 5: `recommendations`, `audit_logs`
3. Create all B-tree and composite indexes listed above.
4. Provide clean `downgrade()` dropping tables in reverse order and dropping the 4 enum types.
5. Verify migration idempotency in CI via `alembic upgrade head && alembic downgrade base && alembic upgrade head`.
