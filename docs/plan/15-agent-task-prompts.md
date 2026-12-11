# 15 — Phase 1 Implementation Agent Task Prompts

Ready-to-use prompts for executing Phase 1 (`P1-01` through `P1-06`) sequentially or in parallel where dependencies allow. Every prompt enforces the plan documents (`00`–`14`) as the source of truth.

---

## Prompt `P1-01`: Monorepo Scaffold & Docker Compose Foundation
> **Context:** You are implementing Task `P1-01` (Checklist #01–#03) of Dependency Time Machine. Read `docs/plan/02-repo-structure.md`, `docs/plan/04-api-spec.md`, and `docs/plan/14-first-build-checklist.md` first.
> **Files to Touch:**
> - `dependency-time-machine/.env.example`
> - `dependency-time-machine/infra/docker-compose.yml`
> - `dependency-time-machine/backend/pyproject.toml`
> - `dependency-time-machine/backend/app/main.py`
> - `dependency-time-machine/backend/app/config.py`
> - `dependency-time-machine/backend/app/api/v1/health.py`
> - `dependency-time-machine/backend/app/api/v1/router.py`
> - `dependency-time-machine/backend/tests/unit/test_health.py`
> - `dependency-time-machine/scripts/dev-bootstrap.ps1`
> **Constraints:**
> - Python 3.12, FastAPI, Pydantic v2 (`pydantic-settings`), Uvicorn.
> - Do not commit real secrets; all credentials must come from `.env` with safe defaults in `.env.example`.
> - Postgres 16 and Redis 7 in `infra/docker-compose.yml` must define healthchecks.
> - Do not mount `/var/run/docker.sock` into the `api` service.
> **Acceptance Tests:**
> - Run `cd backend; pytest tests/unit/test_health.py -v` (asserts `/api/v1/healthz` returns `200 {"status": "ok"}`).
> - Run `docker compose -f infra/docker-compose.yml config` and confirm exit code `0`.

---

## Prompt `P1-02`: PostgreSQL Data Model & Initial Alembic Migration
> **Context:** You are implementing Task `P1-02` (Checklist #04–#06). Read `docs/plan/03-data-model.md` completely; match every table name, column type, enum, FK cascade, and index exactly.
> **Files to Touch:**
> - `dependency-time-machine/backend/alembic.ini`
> - `dependency-time-machine/backend/alembic/env.py`
> - `dependency-time-machine/backend/alembic/versions/0001_initial_schema.py`
> - `dependency-time-machine/backend/app/db/base.py`
> - `dependency-time-machine/backend/app/db/session.py`
> - `dependency-time-machine/backend/app/models/__init__.py`
> - `dependency-time-machine/backend/app/models/{repository,graph,analysis,simulation,governance}.py`
> **Constraints:**
> - Use SQLAlchemy 2.x `Mapped[...]` / `mapped_column(...)` typed declarations.
> - Define the 4 PostgreSQL enums (`evidence_type_enum`, `severity_enum`, `risk_level_enum`, `scenario_status_enum`).
> - Keep `static_risk_*` and `observed_risk_*` strictly separate columns on `upgrade_scenarios`.
> - Write a complete `downgrade()` in `0001_initial_schema.py` that drops tables in reverse dependency order and drops enums.
> **Acceptance Tests:**
> - Run `cd backend; python -c "from app.db.base import Base; import app.models; assert len(Base.metadata.tables) == 15"`.
> - With Postgres running, run `cd backend; alembic upgrade head; alembic downgrade base; alembic upgrade head` and confirm exit code `0`.

---

## Prompt `P1-03`: Python Manifest Parser & Dependency Resolver
> **Context:** You are implementing Task `P1-03` (Checklist #07–#08). Read `docs/plan/05-module-designs.md` (§4.1) and `docs/plan/02-repo-structure.md`.
> **Files to Touch:**
> - `dependency-time-machine/backend/app/analyzers/manifest_parser.py`
> - `dependency-time-machine/backend/app/analyzers/resolver.py`
> - `dependency-time-machine/backend/tests/unit/test_manifest_parser.py`
> - `dependency-time-machine/backend/tests/unit/test_resolver.py`
> **Constraints:**
> - Parse `requirements.txt` (handle `-r` nested includes safely within repo root—reject `../` path traversal, comments, editable/URL pins, extras) and `pyproject.toml` via stdlib `tomllib` (both PEP 621 `[project.dependencies]`/`[project.optional-dependencies]` and `[tool.poetry.dependencies]`).
> - Normalize package names via `packaging.utils.canonicalize_name`.
> - Never execute `setup.py` or untrusted repository Python code inside the parser/resolver; use `pip-compile --dry-run` or `pip install --dry-run --report -` on a temporary requirement list and handle resolution conflicts cleanly as structured errors.
> **Acceptance Tests:**
> - Run `cd backend; pytest tests/unit/test_manifest_parser.py tests/unit/test_resolver.py -v` with mocked and real-syntax fixture manifests; all assertions pass.

---

## Prompt `P1-04`: NetworkX Temporal Graph Builder, Celery Pipeline & Ingestion API
> **Context:** You are implementing Task `P1-04` (Checklist #09–#13). Read `docs/plan/01-architecture.md` (Sequence Diagram a), `docs/plan/03-data-model.md`, and `docs/plan/04-api-spec.md`.
> **Files to Touch:**
> - `dependency-time-machine/backend/app/analyzers/graph_builder.py`
> - `dependency-time-machine/backend/app/workers/celery_app.py`
> - `dependency-time-machine/backend/app/workers/tasks.py`
> - `dependency-time-machine/backend/app/services/repository_service.py`
> - `dependency-time-machine/backend/app/schemas/{repository,snapshot,job}.py`
> - `dependency-time-machine/backend/app/api/v1/{repositories,snapshots,jobs}.py`
> - `dependency-time-machine/backend/tests/fixtures/repos/fixture_clean_patch/`
> - `dependency-time-machine/backend/tests/fixtures/repos/fixture_pydantic_break/`
> - `dependency-time-machine/backend/tests/unit/test_graph_builder.py`
> - `dependency-time-machine/backend/tests/integration/test_ingest.py`
> - `dependency-time-machine/backend/tests/contract/test_snapshots_api.py`
> **Constraints:**
> - `POST /api/v1/repositories` and `POST /api/v1/repositories/upload` must return `202 Accepted` with `job_id` and execute ingestion asynchronously via Celery.
> - Guard ZIP extraction against ZipSlip (`../` path entries) and enforce upload size cap (`50 MB`).
> - Use `networkx.DiGraph` to compute shortest `depth` from `ROOT` and `diff_snapshots(snap_a, snap_b)`.
> **Acceptance Tests:**
> - Run `cd backend; pytest tests/unit/test_graph_builder.py tests/integration/test_ingest.py tests/contract/test_snapshots_api.py -v`.

---

## Prompt `P1-05`: Next.js Frontend Scaffold, Repo Onboarding & Job Polling
> **Context:** You are implementing Task `P1-05` (Checklist #14–#15). Read `docs/plan/04-api-spec.md` and `docs/plan/09-frontend-spec.md`.
> **Files to Touch:**
> - `dependency-time-machine/frontend/package.json`
> - `dependency-time-machine/frontend/next.config.ts`
> - `dependency-time-machine/frontend/src/lib/{api-client.ts,types.ts}`
> - `dependency-time-machine/frontend/src/components/{evidence-badge.tsx,risk-badge.tsx,ui/*}`
> - `dependency-time-machine/frontend/src/app/{layout.tsx,page.tsx,repos/[repoId]/page.tsx}`
> - `dependency-time-machine/frontend/tests/e2e/repo-onboarding.spec.ts`
> **Constraints:**
> - Use Next.js App Router, TypeScript (`strict: true`), Tailwind CSS, and shadcn/ui.
> - `EvidenceBadge` must visually distinguish `observed`, `static`, and `inferred`.
> - `RiskBadge` must keep `static_risk` and `observed_risk` visually separated.
> - Poll `GET /api/v1/jobs/{job_id}` every 2s while `queued | running`, stopping immediately on terminal states.
> **Acceptance Tests:**
> - Run `cd frontend; npm run lint; npx tsc --noEmit; npm run build`.
> - Run `cd frontend; npx playwright test tests/e2e/repo-onboarding.spec.ts` against running backend/fixture.

---

## Prompt `P1-06`: Temporal Graph View (React Flow) & Package Version Comparison
> **Context:** You are implementing Task `P1-06` (Checklist #16–#17). Read `docs/plan/04-api-spec.md` (§2.3) and `docs/plan/09-frontend-spec.md` (§5.1–§5.2).
> **Files to Touch:**
> - `dependency-time-machine/backend/app/api/v1/snapshots.py` (ensure `/packages/{package_name}/versions` endpoint is wired with PyPI metadata)
> - `dependency-time-machine/frontend/src/components/graph/{dependency-canvas.tsx,package-node.tsx}`
> - `dependency-time-machine/frontend/src/app/repos/[repoId]/graph/page.tsx`
> - `dependency-time-machine/frontend/src/app/repos/[repoId]/compare/page.tsx`
> - `dependency-time-machine/frontend/tests/e2e/graph-view.spec.ts`
> **Constraints:**
> - Use `@xyflow/react` (React Flow) with `dagre` layout and default depth cap (`<= 3`, expandable) so graphs stay responsive.
> - Clicking a node opens an inspector drawer displaying constraints, direct/transitive status, and a link to `/compare?package=<name>`.
> - Support comparing two snapshots (`Snapshot A` vs `Snapshot B`) and highlighting `added`, `removed`, `upgraded`, and `downgraded` nodes.
> **Acceptance Tests:**
> - Run `cd frontend; npm run lint; npx tsc --noEmit; npm run build`.
> - Run `cd frontend; npx playwright test tests/e2e/graph-view.spec.ts`.
