# 04 — REST API Specification (`/api/v1`)

## 1. API Conventions

- **Base Path:** `/api/v1`
- **Content-Type:** `application/json` (except `POST /repositories/upload` which accepts `multipart/form-data`).
- **Async Job Pattern:** Long-running operations (ingestion, simulation, failure investigation, PR publishing) return `202 Accepted` with `job_id`, the persisted job `status`, and a poll URL. If enqueueing fails, the response and polled job report `failed` rather than a false queued state.
- **Standard Error Envelope:**
  ```json
  {
    "error": {
      "code": "SCENARIO_CONFLICT",
      "message": "Cannot run simulation while snapshot is still indexing.",
      "details": {"snapshot_id": "..."}
    }
  }
  ```
- **HTTP Error Codes:** `400` validation/bad input, `404` resource not found, `409` invalid state transition or unapproved side effect, `422` Pydantic validation error, `429` rate limit, `502` upstream PyPI/OSV/LLM error, `503` sandbox runner unavailable.

---

## 2. Endpoint Reference

### 2.1 Health & Jobs
| Method | Path | Request | Response | Notes |
|---|---|---|---|---|
| `GET` | `/healthz` | — | `200 {status: "ok"}` | Liveness |
| `GET` | `/readyz` | — | `200 {db: "ok", redis: "ok", sandbox: "ok"}` | Readiness check |
| `GET` | `/jobs/{job_id}` | — | `JobStatusResponse` | Returns `status`, `progress_pct`, `current_step`, `result_ref`, `error_message` |

### 2.2 Repositories & Ingestion
| Method | Path | Request Model | Response Model | Codes |
|---|---|---|---|---|
| `POST` | `/repositories` | `RepositoryCreateRequest` (`name`, `source_type`: `'local_path' \| 'git_url'`, `source_uri`, `commits`: `list[str]`, `test_command`, `python_version`) | `202 RepositoryIngestAccepted` (`repository`, `job_id`, persisted `status`, `poll_url`) | `202, 400, 422` |
| `POST` | `/repositories/upload` | `multipart/form-data` (`name`, `archive` `.zip`, `test_command`, `python_version`) | `202 RepositoryIngestAccepted` (`repository`, `job_id`, persisted `status`, `poll_url`) | `202, 400, 413` |
| `GET` | `/repositories` | Query: `limit`, `offset` | `200 PaginatedResponse[RepositorySummary]` | `200` |
| `GET` | `/repositories/{repo_id}` | — | `200 RepositoryDetail` (repository fields and snapshots ordered newest-first) | `200, 404` |
| `POST` | `/repositories/{repo_id}/snapshots` | `SnapshotCreateRequest` (`commit_shas`: `list[str]`) | `202 JobAcceptedResponse` (`job_id`, persisted `status`, `poll_url`) | `202, 404, 409` |

### 2.3 Snapshots, Temporal Graph & Comparison
| Method | Path | Request / Query | Response Model | Codes |
|---|---|---|---|---|
| `GET` | `/repositories/{repo_id}/snapshots` | Query: `limit`, `offset` | `200 PaginatedResponse[SnapshotSummary]` | `200, 404` |
| `GET` | `/snapshots/{snapshot_id}/graph` | Query: `depth` (int), `package` (filter), `include_vulns` (bool) | `200 GraphResponse` (`nodes`, `edges`, `stats`, `graph_status`, `status_message`, `group_nodes`, `group_edges`, `unresolved_details`) | `200, 404` |
| `GET` | `/snapshots/diff` | Query: `base_snapshot_id`, `target_snapshot_id` | `200 SnapshotDiffResponse` (`added`, `removed`, `upgraded`, `downgraded`, `unchanged_count`, `edge_changes`) | `200, 400, 404` |
| `GET` | `/snapshots/{snapshot_id}/packages/{package_name}/versions` | Optional query: `target_version` (PEP 440 version; invalid values return `422`) | `200 PackageVersionComparison` (`current_version`, `compared_version`, `compatibility_status`, `available_versions`, `latest_version`, `api_changes`, `osv_advisories`, `blast_radius`) | `200, 404, 422` |
| `GET` | `/snapshots/{snapshot_id}/usages` | Query: `package_name` | `200 list[ApiUsageDTO]` | `200, 404` |

### 2.4 Scenarios, Simulation, Findings & Recommendations
| Method | Path | Request Model | Response Model | Codes |
|---|---|---|---|---|
| `POST` | `/repositories/{repo_id}/scenarios` | `ScenarioCreateRequest` (`base_snapshot_id`, `name`, `target_packages: dict[str, str]`, `test_selection_mode`: `'full' \| 'targeted'`) | `201 ScenarioDetail` (immediately includes `static_risk_level`, `static_risk_score`, `static_risk_reasons`, static `findings`) | `201, 404, 422` |
| `GET` | `/repositories/{repo_id}/scenarios` | — | `200 list[ScenarioSummary]` | `200, 404` |
| `GET` | `/scenarios/{scenario_id}` | — | `200 ScenarioDetail` (strictly separates `static_risk_*` and `observed_risk_*`) | `200, 404` |
| `POST` | `/scenarios/{scenario_id}/run` | `ScenarioRunRequest` (`run_baseline`: `bool = true`, `enable_llm_investigation`: `bool = true`) | `202 JobAcceptedResponse` | `202, 404, 409` |
| `POST` | `/scenarios/{scenario_id}/plan` | `UpgradePlanRequest` (`prefer_security_fixes`: `bool = true`, `max_candidates`: `int = 5`) | `202 JobAcceptedResponse` | `202, 404` |
| `GET` | `/scenarios/compare` | Query: `scenario_ids` (comma-separated UUIDs) | `200 ScenarioComparisonResponse` (side-by-side resolution, test diff counts, static vs observed risk, unresolved vulns) | `200, 400, 404` |
| `GET` | `/scenarios/{scenario_id}/test-runs` | — | `200 TestRunComparisonResponse` (`baseline`, `upgraded`, `newly_failing`, `newly_passing`, `unexecuted_tests`) | `200, 404` |
| `GET` | `/scenarios/{scenario_id}/findings` | Query: `evidence_type`, `severity`, `category` | `200 list[FindingDTO]` | `200, 404` |
| `GET` | `/scenarios/{scenario_id}/recommendations` | — | `200 list[RecommendationDTO]` | `200, 404` |
| `GET` | `/scenarios/{scenario_id}/report` | Query: `format`: `'json' \| 'markdown'` | `200 ReportExportResponse` (beginner-friendly summary plus strictly partitioned Observed Evidence, Static Analysis, Inferred Summary & Limitations; incomplete verification remains explicit) | `200, 404` |

### 2.5 Approvals & GitHub Webhooks
| Method | Path | Request Model | Response Model | Codes |
|---|---|---|---|---|
| `POST` | `/scenarios/{scenario_id}/approvals` | `ApprovalCreateRequest` (`action`, `target_ref`, `approved_by`, `confirm_payload_hash`) | `201 ApprovalDTO` (records approval + triggers execution if `publish_pr_comment`) | `201, 404, 409` |
| `GET` | `/scenarios/{scenario_id}/approvals` | — | `200 list[ApprovalDTO]` | `200, 404` |
| `POST` | `/webhooks/github` | Raw GitHub payload + `X-Hub-Signature-256` | `202 {status: "accepted"}` (verifies HMAC before enqueueing analysis; never auto-posts without configured policy/approval) | `202, 401, 400` |

---

The graph response `stats` includes `resolution_success`, `unresolved_count`, `conflict_count`, `unresolved_packages`, `resolution_conflicts`, `resolution_failures`, `manifest_warnings`, `unsupported_manifests`, and `resolution_environment` in addition to graph counts. Resolver failures, manifest-parser warnings, and unsupported manifests are separate diagnostic categories; a completed ingestion job may still contain incomplete dependency analysis, so clients must use `resolution_success` rather than infer completeness from the job status.

## 3. Core Pydantic v2 Schema Definitions

```python
class EvidenceRef(BaseModel):
    type: Literal["test_run", "finding", "api_usage", "api_change", "vulnerability", "graph_path"]
    id: UUID
    detail: str

class RiskReasonDTO(BaseModel):
    rule_id: str
    signal_name: str
    points: int
    evidence_type: Literal["observed", "static", "inferred"]
    evidence_refs: list[EvidenceRef]
    summary: str

class FindingDTO(BaseModel):
    id: UUID
    category: str
    severity: Literal["info", "low", "medium", "high", "critical"]
    evidence_type: Literal["observed", "static", "inferred"]
    title: str
    explanation: str
    affected_paths: list[str]
    evidence_refs: list[EvidenceRef]
    uncertainty: str | None = None

class ScenarioDetail(BaseModel):
    id: UUID
    repository_id: UUID
    base_snapshot_id: UUID
    name: str
    target_packages: dict[str, str]
    status: Literal["pending", "resolving", "simulating", "completed", "failed", "cancelled"]
    static_risk_level: Literal["low", "medium", "high", "critical"] | None
    static_risk_score: int | None
    static_risk_reasons: list[RiskReasonDTO]
    observed_risk_level: Literal["low", "medium", "high", "critical"] | None
    observed_risk_reasons: list[RiskReasonDTO]
    resolution_result: dict[str, Any]
    test_selection_mode: Literal["full", "targeted"]
    created_at: datetime
    completed_at: datetime | None
```
