# 12 — 14-Week Semester Roadmap & Traceability Matrix

## 1. Phase Overview & MVP Cut Line

- **Weeks 1–9 (Phases 1–4) = MVP Cut Line (README §12):** Delivers Python repo ingestion (`requirements.txt` + `pyproject.toml`), temporal NetworkX dependency graph + diffing, React Flow dashboard + version comparison, curated + wheel-AST API compatibility checks, OSV/PyPI integration, transparent rule-based risk engine (static vs observed separated), hardened Docker + Git worktree sandbox simulation, baseline-vs-upgraded `pytest` diffing, 1 grounded LLM failure investigation report, and evidence-backed report export.
- **Weeks 10–14 (Phases 5–6) = Stretch Scope:** Conflict resolver & ranked upgrade planner, targeted test selection with omission disclosure, minimal repair validation, labelled benchmark dataset & `scikit-learn` baseline evaluation, GitHub App PR reporting with DB approval gate, and Prometheus/Grafana observability.
- **Explicitly Out of Scope (Future Work):** Multi-language ecosystems (npm/Cargo/Maven), autonomous multi-file code repair/auto-merge, Graph Neural Networks (GNNs), and large-scale cross-repository federated learning.

### Current implementation checkpoint

- The P1-03 parser/resolver implementation is in place: requirements and Poetry/uv lock inputs feed a bounded metadata-only solver. Unsupported or incomplete inputs are surfaced as incomplete rather than complete resolution.
- The resolver does not install packages or run package build code. Private indexes, VCS/direct URL sources, full target-architecture markers, and complete resolution without an authoritative lockfile or online PyPI metadata remain unsupported.
- This finalization work is limited to P1-03 correctness, configuration, UI state handling, and verification; it does not begin Phase 2 work.

---

## 2. Critical Path

`P1-01 (Repo & Compose)` -> `P1-02 (DB Schema & Alembic)` -> `P1-03 (Manifest Parser & Resolver)` -> `P1-04 (NetworkX Graph & Ingestion API)` -> `P2-01 (AST/LibCST Scanner)` -> `P2-04 (Rule-Based Risk Engine)` -> `P3-01 (Hardened Sandbox & Proxy)` -> `P3-02 (Worktree + Baseline/Upgrade Sim)` -> `P3-03 (JUnit Diff & Observed Risk)` -> `P4-02 (Grounded LLM Failure Report + Fallback)` -> `P4-04 (MVP E2E Verification)`

---

## 3. Week-by-Week Task Plan

### Phase 1 — Foundation (Weeks 1–3)
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P1-01` | W1 | Scaffold monorepo (`/frontend`, `/backend`, `/sandbox`, `/infra`, `/eval`, `/scripts`), Docker Compose (Postgres 16, Redis 7, API, Worker, UI), `.env.example`. | — | 6 | Infra | `docker compose up -d` starts Postgres, Redis, FastAPI (`/healthz` 200), and Next.js (`/` 200). |
| `P1-02` | W1 | Implement 15 SQLAlchemy 2.x models (`03-data-model.md`) + `0001_initial_schema.py` Alembic migration. | `P1-01` | 8 | Backend | `alembic upgrade head && alembic downgrade base && alembic upgrade head` exits `0`. |
| `P1-03` | W1–2 | Build `manifest_parser.py` (`requirements*.txt`, PEP 621 / Poetry `pyproject.toml`, `poetry.lock`, `uv.lock`) and a metadata-only PyPI backtracking resolver. | `P1-01` | 8 | Backend | Unit tests cover transitive edges, successful backtracking, conflicts, marker limits, offline lock resolution, malformed/incomplete results, and parser safety without invoking pip or package build code. |
| `P1-04` | W2 | Build `graph_builder.py` (NetworkX DiGraph, depth, snapshot diff) + `POST /repositories`, `GET /snapshots/{id}/graph`, `GET /snapshots/diff`, `GET /jobs/{id}`. | `P1-02`, `P1-03` | 10 | Backend | Ingesting `fixture_pydantic_break` persists `Snapshot`, `PackageNode`s, `DependencyEdge`s; diff API returns exact delta. |
| `P1-05` | W2–3 | Scaffold Next.js App Router, Tailwind, shadcn/ui, `api-client.ts`, Repo List (`/`), Repo Overview (`/repos/[repoId]`). | `P1-01`, `P1-04` | 10 | Frontend | Uploading/connecting a repo via UI polls job to completion and renders snapshot list. |
| `P1-06` | W3 | Implement Temporal Graph View (`/graph` with React Flow + `dagre`) and Package Version Comparison (`/compare`). | `P1-04`, `P1-05` | 10 | Frontend | React Flow renders nodes/edges, highlights snapshot diff, and `/compare` lists available PyPI versions. |

### Phase 2 — Compatibility, Security Metadata & Risk Engine (Weeks 4–5)
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P2-01` | W4 | Build `ast_usage_scanner.py` (Python `ast` + `libcst`) extracting `ApiUsage` rows with `file:line:col` and import alias resolution. | `P1-02` | 10 | Backend | Scanner detects `BaseModel.dict()` and `BaseSettings` across aliases in `fixture_pydantic_break`. |
| `P2-02` | W4 | Seed `curated_api_changes.json` (8+ core Python libs) + `api_compat.py` matcher emitting `Finding(evidence_type='static')`. | `P1-02`, `P2-01` | 8 | Backend | Static check flags `pydantic` 1->2 breakages with `uncertainty` string and zero false positives on `fixture_clean_patch`. |
| `P2-03` | W4–5 | Implement `osv_client.py` (batch query + 24h DB cache) and `pypi_client.py` (release metadata + bounded process-local TTL cache) + Graph Blast Radius reverse-BFS. | `P1-04` | 8 | Backend | Mocked & live OSV lookup stores `VulnerabilityRecord`s; blast radius lists reachable upstream packages & files. |
| `P2-04` | W5 | Implement transparent rule-based Risk Engine (`risk/rules.py` `R01`–`R11`) + `POST /scenarios` endpoint + Frontend `EvidenceBadge` / `RiskBadge`. | `P2-02`, `P2-03` | 10 | Backend + FE | Scenario creation returns exact `static_risk_score` and `static_risk_reasons` matching worked examples A–C (`06`). |

### Phase 3 — Isolated Upgrade Simulation (Weeks 6–7)
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P3-01` | W6 | Build `Dockerfile.python-sandbox` (digest-pinned, non-root `10001`), `seccomp-sandbox.json`, `tinyproxy` egress allowlist, and `docker_runner.py`. | `P1-01` | 12 | Infra | All 6 negative sandbox-escape tests (`tests/sandbox_security/`) pass (`--network=none`, RO rootfs, secret-free, PID/RAM caps). |
| `P3-02` | W6–7 | Implement `worktree_manager.py` + Celery `run_simulation` task executing Baseline & Upgraded containers (`POST /scenarios/{id}/run`). | `P1-04`, `P3-01` | 10 | Backend | Simulation produces 2 `TestRun` records with recorded image digest, `pip freeze`, and clean worktree removal. |
| `P3-03` | W7 | Build `junit_parser.py` (baseline vs upgraded diff, `preexisting_failure`, `unexecuted_tests`) + `observed_risk_level` calculation. | `P2-04`, `P3-02` | 8 | Backend | `fixture_pydantic_break` reports `newly_failing > 0`; `fixture_flaky_baseline` separates preexisting failures. |
| `P3-04` | W7 | Build Scenario Workbench UI (`/scenarios/[scenarioId]`): Static vs Observed Risk header, `TestDiffTable`, `FindingsPanel`. | `P3-03`, `P1-06` | 10 | Frontend | UI visually distinguishes `observed`/`static`/`inferred` badges and renders baseline-vs-upgraded test diffs. |

### Phase 4 — Failure Investigation & MVP Cut Line (Weeks 8–9)
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P4-01` | W8 | Build `traceback_parser.py` extracting failing frames/exceptions and linking to `ApiUsage` + `ApiChange` IDs (`EvidenceBundle`). | `P3-03`, `P2-02` | 8 | Backend | Parser maps `fixture_pydantic_break` pytest errors to exact `ApiUsage` UUIDs in `< 1s`. |
| `P4-02` | W8 | Implement `llm/client.py`, `sanitizer.py`, `schemas.py`, `grounding.py`, Redis response cache, and deterministic fallback (`08`). | `P4-01` | 10 | Backend | `fixture_prompt_injection` blocks injected directives; fabricated UUID citations are rejected and fallback triggers cleanly. |
| `P4-03` | W9 | Build `GET /scenarios/{id}/report` (JSON + Markdown partitioned into Observed/Static/Inferred) + Frontend `ReportViewer`. | `P4-02`, `P3-04` | 8 | BE + FE | Exported Markdown/JSON cleanly separates observed evidence, static candidates, inferred summary, and limitations. |
| `P4-04` | W9 | **MVP CUT LINE CHECKPOINT:** Add CI workflow (`.github/workflows/ci.yml`), contract tests, and Playwright E2E test over toy fixtures. | `P4-03` | 10 | QA / All | Full CI pipeline green; end-to-end demo runs from ZIP upload -> graph -> simulation -> grounded report on 3+ fixtures. |

---

### Phase 5 — Upgrade Planner, Test Selection & Minimal Repair *(Stretch: Weeks 10–11)*
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P5-01` | W10 | Implement `planner/conflict_resolver.py` & `ranker.py` (`POST /scenarios/{id}/plan`, `GET /scenarios/compare`) + OSV-aware ranking. | `P2-03`, `P3-03` | 10 | Backend | On `fixture_conflict`, planner discovers co-upgrade candidate passing `pip-compile` and ranks it #1. |
| `P5-02` | W10 | Implement `test_selector.py` (`targeted` mode via `ApiUsage` + `coverage.json`) with mandatory `unexecuted_tests` disclosure. | `P3-03` | 8 | Backend | On `fixture_targeted_tests`, targeted mode runs `test_billing.py` first and lists omitted tests accurately. |
| `P5-03` | W11 | Implement LibCST `MinimalRepairHint` validator (apply candidate patch in worktree + sandbox re-run -> `validated_pass/fail`). | `P4-02`, `P3-02` | 8 | Backend | `BaseModel.dict` -> `model_dump` hint validated in sandbox promotes `validation_status` to `validated_pass`. |
| `P5-04` | W11 | Build Scenario Comparison Matrix UI (`/scenarios`) and Recommendations tab (`validation_status` + omitted-test alert). | `P5-01`, `P5-02` | 8 | Frontend | Side-by-side matrix compares >= 2 scenarios and shows amber warning banner when `unexecuted_tests > 0`. |

### Phase 6 — Evaluation, GitHub PR Integration & Observability *(Stretch: Weeks 12–14)*
| Task ID | Week | Description | Deps | Est (h) | Role | Definition of Done (Measurable) |
|---|---|---|---|---|---|---|
| `P6-01` | W12 | Curate `eval/dataset/cases.jsonl` (18 synthetic + 25–40 real OSS Python upgrades) with strict `project_group` splits (`splits.json`). | `P4-04` | 12 | ML / Eval | `splits.json` verified 0 overlapping `project_group`s across `train`/`val`/`test`. |
| `P6-02` | W12–13 | Implement `eval/scripts/run_eval.py` + `train_risk_baseline.py` (`scikit-learn` + optional `shap`) and generate baseline report. | `P6-01` | 10 | ML / Eval | `run_eval.py` outputs Precision/Recall/F1, confusion matrix, impact recall, TTFF, and calibration metrics to `eval/reports/`. |
| `P6-03` | W13 | Implement Approval Gate (`POST /scenarios/{id}/approvals`, `AuditLog`), GitHub App webhook (`POST /webhooks/github`), `pr_reporter.py`, and Frontend `ApprovalDialog`. | `P4-03` | 12 | BE + FE | Publishing PR comment without `Approval` returns `409`; approved action posts formatted comment & logs `AuditLog`. |
| `P6-04` | W14 | Add OpenTelemetry tracing, `/metrics` Prometheus endpoint, Grafana dashboard (`infra/grafana/`), final polish & thesis/demo prep. | `P4-04`, `P6-02`, `P6-03` | 10 | Infra / All | Prometheus scrapes FastAPI + Celery metrics; Grafana dashboard displays latency, sim duration, and failure rate. |

---

## 4. Consistency & Traceability Matrix

| README Item / Requirement | Plan Document | Mapped Task IDs |
|---|---|---|
| §4.1 Temporal Dependency Graph | `03`, `04`, `05`, `09` | `P1-03`, `P1-04`, `P1-06` |
| §4.2 Semantic API Compatibility Analyzer | `03`, `05`, `06` | `P2-01`, `P2-02` |
| §4.3 Counterfactual Upgrade Simulator | `01`, `03`, `05`, `07` | `P3-01`, `P3-02`, `P3-03` |
| §4.4 Cascading Failure / Blast-Radius Analysis | `05`, `06`, `09` | `P2-03`, `P2-04` |
| §4.5 Explainable Risk Engine | `03`, `04`, `06`, `10` | `P2-04`, `P3-03`, `P6-02` |
| §4.6 Autonomous Upgrade Investigation Agent | `01`, `05`, `08` | `P4-01`, `P4-02`, `P4-03` |
| §4.7 Conflict Resolution and Upgrade Planner | `04`, `05`, `09` | `P5-01`, `P5-04` |
| §4.8 Security-Aware Upgrade Planning (OSV) | `03`, `05`, `06` | `P2-03`, `P5-01` |
| §4.9 Test Selection Intelligence | `05`, `07`, `09` | `P5-02`, `P5-04` |
| §4.10 Historical Failure Learning | `03`, `05`, `10` | `P6-01`, `P6-02` |
| §4.11 Minimal Repair Suggestions | `05`, `08` | `P4-02`, `P5-03` |
| §4.12 GitHub Pull Request Integration | `01`, `03`, `04`, `05`, `09` | `P6-03` |
| §7 Core Data Entities (all 9 + supporting) | `03` | `P1-02` |
| §8 Static vs Observed Risk & No Uncalibrated Probs | `03`, `04`, `06`, `09` | `P2-04`, `P3-03`, `P3-04` |
| §9 Sandbox Security, Untrusted Data, Approvals | `01`, `07`, `08`, `11` | `P3-01`, `P4-02`, `P6-03` |
| §10 Evaluation Plan | `10` | `P6-01`, `P6-02` |
| §14 Practical First Build Checklist (10 items) | `14` | `P1-01`..`P1-06`, `P2-04`, `P3-01`..`P3-03`, `P4-02`..`P4-04` |
