# 02 — Monorepo Structure

All paths live under `dependency-time-machine/`. Every directory and key file has a single, unambiguous responsibility.

```text
dependency-time-machine/
├── .github/
│   └── workflows/
│       ├── ci.yml                        # Lint, unit tests, API contract tests, Playwright E2E, sandbox negative tests
│       └── sandbox-image.yml             # Build and digest-pin the hardened Python sandbox image
├── docs/
│   └── plan/                             # Implementation plan documents (00 through 15)
├── frontend/                             # Next.js 14+ App Router dashboard (TypeScript, Tailwind, shadcn/ui)
│   ├── package.json                      # Frontend dependencies (next, react, @xyflow/react, tailwindcss, playwright)
│   ├── next.config.ts                    # API rewrite proxy to FastAPI backend & strict CSP headers
│   ├── tsconfig.json                     # Strict TypeScript compiler options
│   ├── playwright.config.ts              # E2E browser test configuration
│   ├── src/
│   │   ├── app/
│   │   │   ├── layout.tsx                # Root shell, sidebar navigation, global query provider
│   │   │   ├── page.tsx                  # Repository list & onboarding page
│   │   │   ├── repos/[repoId]/
│   │   │   │   ├── page.tsx              # Repository overview, snapshots, vulnerability summary
│   │   │   │   ├── graph/page.tsx        # Temporal dependency graph explorer (React Flow)
│   │   │   │   ├── compare/page.tsx      # Package version & snapshot comparison screen
│   │   │   │   └── scenarios/[scenarioId]/
│   │   │   │       └── page.tsx          # Scenario simulation results, test diff, findings, report & approval
│   │   ├── components/
│   │   │   ├── ui/                       # shadcn/ui primitives (Button, Badge, Card, Dialog, Table, Tabs)
│   │   │   ├── evidence-badge.tsx        # Visual distinction for observed / static / inferred evidence
│   │   │   ├── risk-badge.tsx            # Low / Medium / High / Critical badge + static vs observed split
│   │   │   ├── graph/
│   │   │   │   ├── dependency-canvas.tsx # React Flow canvas with blast-radius highlighting & node inspector
│   │   │   │   └── package-node.tsx      # Custom React Flow node (version, direct/transitive, vuln/risk indicators)
│   │   │   ├── scenarios/
│   │   │   │   ├── scenario-creator.tsx  # Target package version selector & conflict preview
│   │   │   │   ├── test-diff-table.tsx   # Baseline vs upgraded pytest diff + unexecuted test disclosure
│   │   │   │   ├── findings-panel.tsx    # Filterable evidence panel with raw citation drawer
│   │   │   │   ├── report-viewer.tsx     # Grounded Markdown/JSON failure & recommendation report
│   │   │   │   └── approval-dialog.tsx   # Explicit approval modal before PR/branch external actions
│   │   └── lib/
│   │       ├── api-client.ts             # Typed fetch wrapper matching FastAPI OpenAPI schema
│   │       └── types.ts                  # TypeScript interfaces mirroring Pydantic v2 schemas
│   └── tests/
│       └── e2e/                          # Playwright E2E tests (onboarding -> graph -> simulate -> report)
├── backend/                              # Python 3.12 FastAPI + Celery backend
│   ├── pyproject.toml                    # Backend deps, Ruff, mypy, pytest config
│   ├── alembic.ini                       # Alembic database migration configuration
│   ├── alembic/
│   │   ├── env.py                        # SQLAlchemy 2.x async/sync migration runner
│   │   └── versions/                     # Versioned schema migrations (starting with 0001_initial_schema.py)
│   ├── app/
│   │   ├── main.py                       # FastAPI app factory, CORS, OpenTelemetry instrumentation, lifespan
│   │   ├── config.py                     # Pydantic BaseSettings (DB, Redis, LLM, Sandbox, GitHub configs)
│   │   ├── api/
│   │   │   ├── deps.py                   # DB session, auth/API key check, pagination dependencies
│   │   │   └── v1/
│   │   │       ├── router.py             # Aggregates v1 routers under /api/v1
│   │   │       ├── health.py             # /healthz, /readyz, /metrics
│   │   │       ├── repositories.py       # Repo register/upload, list, detail, snapshot trigger
│   │   │       ├── snapshots.py          # Snapshot list, diff, graph JSON, API usages
│   │   │       ├── scenarios.py          # Scenario create, run, compare, test diff, findings, recommendations
│   │   │       ├── jobs.py               # Async job polling endpoint
│   │   │       ├── approvals.py          # Approval creation & audit log query
│   │   │       └── github_webhooks.py    # GitHub App webhook signature verification & PR analysis trigger
│   │   ├── db/
│   │   │   ├── session.py                # SQLAlchemy 2.x engine and sessionmaker
│   │   │   └── base.py                   # DeclarativeBase + common UUID/timestamp mixins
│   │   ├── models/                       # SQLAlchemy ORM models (15 tables matching 03-data-model.md)
│   │   │   ├── repository.py             # Repository, Snapshot
│   │   │   ├── graph.py                  # PackageNode, DependencyEdge
│   │   │   ├── analysis.py               # ApiChange, ApiUsage, VulnerabilityRecord, Finding
│   │   │   ├── simulation.py             # UpgradeScenario, TestRun, Recommendation
│   │   │   └── governance.py             # Job, Approval, AuditLog, EvalCase
│   │   ├── schemas/                      # Pydantic v2 request/response DTOs
│   │   ├── analyzers/
│   │   │   ├── manifest_parser.py        # Parse requirements.txt & pyproject.toml (PEP 508/621/Poetry)
│   │   │   ├── resolver.py               # pip-compile / pipdeptree resolution & constraint conflict detection
│   │   │   ├── graph_builder.py          # NetworkX DiGraph construction, snapshot diff, blast-radius paths
│   │   │   ├── ast_usage_scanner.py      # Python ast + LibCST import/call/attribute usage extraction
│   │   │   ├── api_compat.py             # Curated + wheel-AST API breaking-change matcher
│   │   │   ├── data/
│   │   │   │   └── curated_api_changes.json # Versioned seed catalog of known breaking API changes
│   │   │   ├── osv_client.py             # OSV.dev batch query client with DB caching & rate-limit backoff
│   │   │   ├── pypi_client.py            # PyPI JSON API metadata client with ETag/TTL caching
│   │   │   └── test_selector.py          # Coverage/AST/graph-guided pytest prioritization + unexecuted reporting
│   │   ├── risk/
│   │   │   ├── rules.py                  # Transparent rule-based risk engine (static & post-sim scoring)
│   │   │   └── ml_baseline.py            # Phase 6 scikit-learn baseline + SHAP feature importance (optional)
│   │   ├── sandbox_runner/
│   │   │   ├── worktree_manager.py       # Ephemeral Git worktree creation & cleanup
│   │   │   ├── docker_runner.py          # Hardened container execution (non-root, cap-drop, RO rootfs, limits)
│   │   │   ├── junit_parser.py           # Parse pytest JUnit XML + coverage.json + baseline diffing
│   │   │   └── traceback_parser.py       # Deterministic extraction of failing symbols, frames, and errors
│   │   ├── planner/
│   │   │   ├── conflict_resolver.py      # Explore feasible upgrade sets via pip-compile backtracking
│   │   │   └── ranker.py                 # Multi-criteria plan ranking (compat, OSV urgency, diff size, tests)
│   │   ├── llm/
│   │   │   ├── client.py                 # Provider-agnostic LLMClient protocol + OpenAI/Gemini HTTP adapters
│   │   │   ├── sanitizer.py              # Strip/escape prompt-injection patterns from untrusted repo/log text
│   │   │   ├── schemas.py                # Strict Pydantic schemas for FailureReport & MinimalRepairSuggestion
│   │   │   ├── grounding.py              # Citation verifier (rejects any claim referencing nonexistent evidence IDs)
│   │   │   └── prompts.py                # Versioned system/user prompt templates + deterministic fallback
│   │   ├── github/
│   │   │   ├── app_client.py             # GitHub App JWT/installation token client + webhook HMAC verification
│   │   │   └── pr_reporter.py            # Markdown PR comment formatter (strictly gated by Approval table)
│   │   ├── services/                     # Orchestration services coordinating DB + analyzers + jobs
│   │   └── workers/
│   │       ├── celery_app.py             # Celery configuration, queues (analysis, simulation), OpenTelemetry hooks
│   │       └── tasks.py                  # Asynchronous Celery tasks (ingest, simulate, investigate, publish)
│   └── tests/
│       ├── unit/                         # Fast isolated unit tests (parsers, graph, risk rules, sanitizer, grounding)
│       ├── integration/                  # DB + Redis + Celery + mock OSV/PyPI tests
│       ├── contract/                     # OpenAPI schema & Pydantic round-trip contract checks
│       ├── sandbox_security/             # Negative tests: network exfil, RO rootfs, secret isolation, fork bomb
│       └── fixtures/
│           └── repos/                    # 6 miniature Python toy repos with known breaking/passing upgrades
├── sandbox/                              # Hardened sandbox container & egress proxy artifacts
│   ├── Dockerfile.python-sandbox         # Pinned python:3.12-slim-bookworm image, non-root `sandbox` user, pytest/coverage
│   ├── seccomp-sandbox.json              # Restricted syscall allowlist profile
│   ├── entrypoint.sh                     # Read-only safe runner script inside container
│   └── proxy/
│       ├── Dockerfile.egress-proxy       # Tinyproxy container for install-phase allowlist
│       └── tinyproxy.conf                # Strict allowlist: pypi.org, files.pythonhosted.org, osv.dev
├── infra/                                # Local & CI deployment infrastructure
│   ├── docker-compose.yml                # Orchestrates frontend, api, worker, postgres, redis, egress-proxy, prometheus, grafana
│   ├── docker-compose.obs.yml            # Optional observability profile override
│   ├── prometheus/
│   │   └── prometheus.yml                # Scrape configs for FastAPI /metrics and Celery exporter
│   └── grafana/
│       └── dashboards/                   # Pre-built JSON dashboard (latency, sim duration, failure rates)
├── eval/                                 # Evaluation harness & benchmark dataset (Phase 6)
│   ├── dataset/
│   │   ├── cases.jsonl                   # Labelled real-world & synthetic Python upgrade cases (project-grouped)
│   │   └── splits.json                   # Project-level train/val/test split preventing repo leakage
│   ├── scripts/
│   │   ├── run_eval.py                   # Computes risk F1, impact precision/recall, test prioritization speed, sim reproducibility
│   │   └── train_risk_baseline.py        # Trains & calibrates scikit-learn model on train split only
│   └── reports/                          # Generated evaluation Markdown/JSON reports & experiment logs
├── scripts/
│   ├── dev-bootstrap.ps1                 # Windows PowerShell bootstrap check (Docker, .env, DB migrate)
│   ├── dev-bootstrap.sh                  # Linux/WSL bootstrap script
│   └── seed_curated_changes.py           # Loads curated_api_changes.json into PostgreSQL
├── .env.example                          # Documented environment variable template (no real secrets)
└── README.md                             # Project blueprint & developer quickstart
```
