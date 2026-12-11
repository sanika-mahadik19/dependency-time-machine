# 01 — System Architecture

## 1. Architectural Principles

1. **Deterministic Evidence First:** Package resolution (`pip-tools`/`pip`), AST/LibCST analysis, NetworkX graph metrics, OSV lookups, and sandbox `pytest` runs produce raw, immutable evidence (`evidence_type: observed | static`). The LLM layer (`evidence_type: inferred`) only summarizes, prioritizes, or suggests remediation anchored to stored `Finding` / `TestRun` / `VulnerabilityRecord` IDs.
2. **Strict Trust Boundaries:**
   - **Zone A (Untrusted Input):** Target repository code, manifests, lockfiles, PyPI release notes, OSV descriptions, GitHub PR/issue comments, and raw LLM responses.
   - **Zone B (Control Plane):** Next.js UI, FastAPI API, Celery orchestration workers, PostgreSQL, Redis. Never executes untrusted repo code directly.
   - **Zone C (Isolated Sandbox Execution):** Hardened disposable Docker containers running against temporary Git worktrees (`--network=none` during test execution; allowlist egress proxy only during `pip` install). Zero secrets, tokens, or host mounts beyond the read/write worktree bind mount.
3. **Approval Gate for External Side Effects:** Branch creation, commits, pushes, and PR comments require an explicit `Approval` row recorded in PostgreSQL before the GitHub integration worker executes.

---

## 2. Component Diagram & Service Boundaries

```mermaid
flowchart TB
    subgraph Client["Zone B1: Presentation (Browser)"]
        UI["Next.js 14+ / React / TypeScript\nTailwind + shadcn/ui + React Flow"]
    end

    subgraph ControlPlane["Zone B2: Control Plane (Docker Compose Network)"]
        API["FastAPI Service\n(Uvicorn, Pydantic v2)"]
        Worker["Celery Worker\n(Ingestion, Graph, AST, Risk, LLM, Planner)"]
        Broker["Redis\n(Task Queue + Result Cache)"]
        DB[("PostgreSQL 16\nSQLAlchemy 2.x + Alembic")]
        Obs["Observability\nOpenTelemetry -> Prometheus -> Grafana"]
    end

    subgraph SandboxZone["Zone C: Hardened Execution Boundary"]
        Runner["Sandbox Runner Service\n(Docker Socket Broker / Worktree Mgr)"]
        Proxy["Egress Allowlist Proxy\n(pypi.org, files.pythonhosted.org, osv.dev)"]
        Container["Disposable Sandbox Container\n(Non-root, CPU/RAM/PID limits,\nRO rootfs, cap-drop=ALL)"]
    end

    subgraph External["External APIs & Untrusted Data (Zone A)"]
        PyPI["PyPI JSON API"]
        OSV["OSV.dev API"]
        LLM["Provider-Agnostic LLM API\n(Structured JSON Schema)"]
        GitHub["GitHub App / REST API"]
        RepoSrc["Target Git Repo / Upload"]
    end

    UI -->|REST / JSON| API
    API -->|Enqueue jobs| Broker
    API -->|Read/Write state| DB
    Worker -->|Consume jobs| Broker
    Worker -->|Persist graphs, findings, runs| DB
    Worker -->|Query metadata| PyPI
    Worker -->|Query advisories| OSV
    Worker -->|Sanitized evidence prompt| LLM
    Worker -->|Approved PR reports only| GitHub
    Worker -->|Invoke isolated run| Runner
    Runner -->|Create worktree from| RepoSrc
    Runner -->|Spawn & collect JUnit XML| Container
    Container -.->|Install phase only| Proxy
    Proxy -.->|Allowlisted HTTPS| PyPI
    API -.-> Obs
    Worker -.-> Obs
```

### Service Boundaries

| Service | Responsibilities | Forbidden Actions |
|---|---|---|
| `frontend` (Next.js) | Visualization (React Flow), scenario comparison, diff views, approval UI. | Never talks directly to DB, Redis, Docker, or LLM APIs. |
| `backend` (`api` - FastAPI) | Auth/validation, CRUD, job dispatch, report export, webhook verification, approval recording. | Never mounts Docker socket; never runs `pip install` or `pytest` on target code. |
| `backend` (`worker` - Celery) | Manifest parsing, NetworkX graph build, AST/LibCST scan, risk scoring, OSV/PyPI sync, LLM calls, planner, GitHub PR posting. | Never imports or executes target repository Python modules in-process. |
| `sandbox-runner` | Git worktree checkout, container lifecycle, resource enforcement, JUnit XML + coverage collection, cleanup. | No DB credentials, no LLM keys, no GitHub tokens in environment. |
| `egress-proxy` | Tinyproxy/Squid allowlist (`pypi.org`, `files.pythonhosted.org`, `osv.dev`) for sandbox install step only. | Blocks all LAN/metadata IPs (`169.254.169.254`, RFC1918) and arbitrary domains. |

---

## 3. Core Sequence Diagrams

### (a) Repository Ingestion & Temporal Graph Build

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant UI as Next.js UI
    participant API as FastAPI
    participant Q as Redis/Celery
    participant Analyzer as Parser + AST + Graph
    participant Ext as PyPI / OSV APIs
    participant DB as PostgreSQL

    Dev->>UI: Connect Git repo / Upload ZIP + select commits
    UI->>API: POST /api/v1/repositories
    API->>DB: Insert Repository + Job(queued)
    API-->>UI: 202 Accepted {repo_id, job_id}
    API->>Q: Enqueue ingest_repository(repo_id, commits)

    Q->>Analyzer: Checkout commit(s) into temp read-only dir
    Analyzer->>Analyzer: Parse requirements.txt / pyproject.toml
    Analyzer->>Analyzer: Resolve/extract PackageNodes & DependencyEdges (NetworkX)
    Analyzer->>Analyzer: Run AST/LibCST scan -> ApiUsages
    Analyzer->>Ext: Fetch PyPI metadata & OSV advisories (cached)
    Analyzer->>DB: Persist Snapshot, PackageNodes, DependencyEdges, ApiUsages, VulnerabilityRecords
    Analyzer->>DB: Update Job(completed)
    UI->>API: Poll GET /api/v1/jobs/{job_id}
    API-->>UI: 200 OK {status: completed, snapshot_ids}
```

### (b) Counterfactual Upgrade Simulation (Baseline vs. Upgraded)

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant UI as Next.js UI
    participant API as FastAPI
    participant Q as Celery Worker
    participant Risk as Risk Engine
    participant SB as Sandbox Runner
    participant C as Docker Container
    participant DB as PostgreSQL

    Dev->>UI: Select Snapshot + target package version(s)
    UI->>API: POST /api/v1/scenarios
    API->>Risk: Compute static pre-upgrade risk (rules)
    API->>DB: Save UpgradeScenario(status=pending, static_risk)
    UI->>API: POST /api/v1/scenarios/{id}/run
    API->>Q: Enqueue run_simulation(scenario_id)
    API-->>UI: 202 Accepted {job_id}

    Q->>SB: Run BASELINE (commit worktree, existing constraints)
    SB->>C: Install step (egress allowlist ON, non-root, limits)
    SB->>C: Test step (network=NONE, pytest --junitxml + coverage)
    C-->>SB: Exit code, JUnit XML, coverage.json, logs
    SB-->>Q: Baseline TestRun artifact

    Q->>SB: Run UPGRADED (worktree + pinned target versions)
    SB->>C: Resolve/Install step (egress allowlist ON)
    SB->>C: Test step (network=NONE, pytest --junitxml + coverage)
    C-->>SB: Exit code, JUnit XML, coverage.json, pipdeptree
    SB-->>Q: Upgraded TestRun artifact + installed freeze

    Q->>Q: Diff baseline vs upgraded test cases + update observed risk
    Q->>DB: Save TestRuns, Findings(evidence_type=observed), Scenario(completed)
    UI->>API: GET /api/v1/scenarios/{id}/diff
    API-->>UI: 200 OK {newly_failing, fixed, unexecuted, risk_comparison}
```

### (c) Failure Investigation (Deterministic Trace + Grounded LLM Explanation)

```mermaid
sequenceDiagram
    participant Q as Celery Worker
    participant DB as PostgreSQL
    participant AST as AST/LibCST + Trace Parser
    participant LLM as LLM Client (JSON Schema)

    Q->>DB: Load Failed TestRun logs, JUnit tracebacks, ApiUsages, ApiChanges, Vulns
    Q->>AST: Parse pytest tracebacks -> extract failing file, line, symbol, exception
    AST->>AST: Cross-reference ApiUsages & NetworkX blast radius paths
    AST-->>Q: Deterministic EvidenceBundle (Finding IDs, file lines, versions)
    Q->>Q: Sanitize untrusted strings (strip prompt-injection markers, truncate logs)
    Q->>LLM: Request structured FailureReport(schema=FailureReportSchema, evidence_bundle)
    alt Valid JSON matching schema & all cited evidence IDs exist
        LLM-->>Q: Structured explanation + investigation steps + minimal fix candidate
        Q->>DB: Save Finding(evidence_type=inferred, refs=[...]) & Recommendation(validation_status=unverified)
    else LLM unavailable or invalid citation/schema
        Q->>DB: Save deterministic template summary (degraded mode, no LLM text)
    end
```

### (d) GitHub Pull Request Report Publishing (With Approval Gate)

```mermaid
sequenceDiagram
    actor Dev as Developer
    participant UI as Next.js UI
    participant API as FastAPI
    participant DB as PostgreSQL
    participant GH as GitHub Worker + API

    Dev->>UI: Review Recommendation & Report preview
    Dev->>UI: Click "Approve & Publish PR Comment"
    UI->>API: POST /api/v1/scenarios/{id}/approvals {action: publish_pr_comment, target_pr}
    API->>DB: Insert Approval(approved_by, approved_at, payload_hash) + AuditLog
    API->>GH: Enqueue publish_pr_report(approval_id)
    GH->>DB: Verify valid unconsumed Approval matching payload_hash
    GH->>GH: Render Markdown report (Observed vs Static vs Inferred sections)
    GH->>GitHub: POST /repos/{owner}/{repo}/issues/{pr}/comments
    GH->>DB: Mark Approval executed_at + AuditLog
```

---

## 4. Major Design Trade-offs

| Decision | Chosen Approach | Rejected Alternative | Reason |
|---|---|---|---|
| **Job Orchestration** | Celery + Redis | FastAPI `BackgroundTasks` | Simulation runs take 30s–10m and need retries, timeouts, worker isolation, and persistence across API restarts. |
| **Graph Storage** | Normalized Postgres tables (`package_nodes`, `dependency_edges`) + in-memory `NetworkX` built per snapshot | Neo4j graph database | Avoids an extra stateful database in Docker Compose while supporting SQL joins with findings/vulnerabilities and full NetworkX algorithms. |
| **Sandbox Runtime** | Ephemeral Docker containers via dedicated `sandbox-runner` + Git worktrees | Running `venv` subprocesses inside worker | `venv` provides zero filesystem/network/CPU/UID isolation for untrusted target repository `setup.py` or test code. |
| **API Versioning** | `/api/v1/...` REST + polling (`GET /jobs/{id}`) | GraphQL / WebSockets in MVP | Simpler contract testing, OpenAPI schema generation, and zero proxy/CORS issues behind Docker Compose. |
