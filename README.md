# Dependency Time Machine

**Predictive Software Reliability and Upgrade Intelligence**

## Overview

Dependency Time Machine is a project focused on predictive software reliability and dependency-upgrade intelligence.

The repository contains the backend API, dependency analysis modules, frontend application, database configuration, background workers, sandbox components, and project documentation.

## Technology Stack

- **Backend:** Python, FastAPI, Pydantic, SQLAlchemy
- **Frontend:** Next.js, React, TypeScript, Tailwind CSS
- **Database:** PostgreSQL
- **Background processing:** Celery and Redis
- **Dependency analysis:** NetworkX, pip-tools, LibCST
- **Infrastructure:** Docker and Docker Compose
- **Testing:** Pytest

## Project Structure

```text
dependency-time-machine/
├── backend/       # Backend API and analysis modules
├── frontend/      # Next.js frontend application
├── docs/          # Project architecture and planning documents
├── infra/         # Docker Compose configuration
├── sandbox/       # Python sandbox and egress proxy
├── scripts/       # Development and utility scripts
├── .github/       # GitHub Actions workflows
├── .env.example   # Example environment configuration
└── README.md
```

## Prerequisites

For local development, install:

- Python 3.12 or later
- Node.js and npm
- Git

Docker Desktop with Docker Compose is required to run the containerized infrastructure, including PostgreSQL and Redis.

## Getting Started

### 1. Clone the repository

```bash
git clone <YOUR_GITHUB_REPOSITORY_URL>
cd dependency-time-machine
```

### 2. Configure environment variables

Create a local environment file from the example:

**Windows PowerShell:**

```powershell
Copy-Item .env.example .env
```

Review the environment values before running the application. Do not commit real credentials or secret keys.

### 3. Start the backend infrastructure

From the repository root:

```bash
docker compose -f infra/docker-compose.yml up -d postgres redis
```

This starts PostgreSQL and Redis in the background.

### 4. Set up and run the backend

Open a terminal at the repository root:

```powershell
cd backend

python -m venv .venv
```

Activate the virtual environment:

```powershell
.\.venv\Scripts\Activate.ps1
```

Install the backend and development dependencies:

```powershell
python -m pip install -e ".[dev]"
```

Start the FastAPI development server:

```powershell
python -m uvicorn app.main:app --reload --host 127.0.0.1 --port 8000
```

The backend runs at:

`http://127.0.0.1:8000`

### 5. Set up and run the frontend

Open another terminal at the repository root:

```powershell
cd frontend
```

Install the frontend dependencies:

```powershell
npm ci
```

Start the Next.js development server:

```powershell
npm run dev
```

The frontend runs at:

`http://localhost:3000`

## Running with Docker Compose

To build and start the complete configured application stack:

```bash
docker compose -f infra/docker-compose.yml up --build
```

This configuration includes:

- PostgreSQL
- Redis
- Backend API
- Celery worker
- Frontend application

The local Compose worker mounts `/var/run/docker.sock` so it can launch sandbox
containers. Access to this socket effectively grants control of the Docker
daemon: compromised worker code can start privileged or host-mounted containers
and may take over the Docker host/VM. Treat the worker and its queue as trusted
local-development components; the sandbox container boundary does not protect
the host from a compromised worker. Do not expose this socket to untrusted
workers or use this Compose setup as a production isolation boundary.

To stop the services:

```bash
docker compose -f infra/docker-compose.yml down
```

## Running Backend Tests

From the backend directory, activate the virtual environment and run:

```powershell
python -m pytest -v
```

To run only non-Docker tests when Docker is unavailable:

```powershell
python -m pytest -v tests/unit tests/contract tests/integration
```

The test configuration is defined in `backend/pyproject.toml`.

## Authentication, Risk Reports & Dependency Intelligence Assistant

- **Session Authentication & Ownership:** Register or sign in via `/register` or `/login` (`POST /api/v1/auth/register`, `POST /api/v1/auth/login`). Passwords are hashed server-side using salted `scrypt`, and sessions are stored as SHA-256 digests backed by `HttpOnly` cookies (`SESSION_COOKIE_NAME`, `SESSION_TTL_HOURS`, `COOKIE_SECURE`). All repositories, snapshots, scenarios, reports, approvals, and chatbot conversations are isolated per authenticated user.
- **Database Migrations:** On startup via Docker Compose, the API executes `alembic upgrade head` through `0005_chat_tables`. Locally, run `alembic upgrade head` inside `backend/` before starting Uvicorn.
- **Repository & Portfolio Risk Reports:** Generate persistent Repository or Portfolio Risk Reports from `/reports` (`POST /api/v1/reports/generate`) and download them as `.pdf`, `.md`, or `.json` (`GET /api/v1/reports/{id}/download`).
- **Dependency Intelligence Assistant (Multi-Provider AI Chatbot Layer):** Configure `LLM_PROVIDER` in your local `.env` (never commit `.env`) as one of:
  - `openai` — Official OpenAI Responses API (`OPENAI_API_KEY`, `OPENAI_CHAT_MODEL`, default `gpt-4o-mini`)
  - `groq` — Groq Chat Completions API at `https://api.groq.com/openai/v1` (`GROQ_API_KEY`, `GROQ_CHAT_MODEL`, default `llama-3.3-70b-versatile`)
  - `huggingface` — Hugging Face Inference Providers at `https://router.huggingface.co/v1` (`HF_TOKEN`, `HF_CHAT_MODEL`, default `meta-llama/Llama-3.1-8B-Instruct`)
  - `none` — Strictly offline deterministic workspace mode (or automatic fallback when the configured provider credentials are absent or the upstream provider fails/times out/rate-limits/rejects tool calling).
  Only the key for the selected `LLM_PROVIDER` is used (keys are never cross-sent between providers and never exposed to the frontend or API responses). All 9 allowlisted workspace tools (`list_repositories`, `get_repository_summary`, `get_vulnerabilities`, `get_dependencies`, `get_dependency_graph_impact`, `compare_snapshots`, `get_approval_statuses`, `propose_upgrade_scenario`, `propose_risk_report`) enforce user ownership and bounded tool-call rounds (`CHATBOT_MAX_TOOL_ROUNDS`), sanitize untrusted repository/OSV text and tool errors, require explicit confirmation (`POST /api/v1/chat/actions/confirm`) before creating scenarios or reports, and apply per-user rate limiting (`CHATBOT_RATE_LIMIT_PER_MINUTE`).

## Development Notes

- Keep environment variables and real credentials out of Git.
- Use `.env.example` as the environment configuration template.
- Keep generated directories such as virtual environments, caches, and `node_modules` out of version control.
- Local-path repository ingestion is restricted to `LOCAL_REPOSITORY_ROOTS` (a JSON list of paths; empty by default). In Docker, permitted repository directories must be mounted into the API container.
- Docker Compose reads the ignored root `.env`; copy `.env.example` there before starting the stack. The API host and port are read by the Compose command.
- Resolution markers target `RESOLUTION_TARGET_PLATFORM` (`linux` by default, matching the sandbox); Python version comes from each registered repository and the target implementation is CPython. A minor-only target such as `3.12` is modeled as `3.12.0`. Markers requiring target `platform_machine`, `platform_release`, or `platform_version` values fail closed as incomplete because those target values are not configured.
- Git URL ingestion accepts public HTTPS GitHub repository URLs only; do not include credentials in a repository URL.
- Dependency resolution prefers `poetry.lock` / `uv.lock` when supported direct requirements identify the graph roots; a lockfile without parsed roots is incomplete. Poetry optional dependencies are followed only when the lockfile maps them to extras; unmapped requested extras remain incomplete. Online resolution uses bounded PyPI JSON metadata only and never invokes pip or package build code on the API host. Offline mode without a supported lockfile reports direct dependencies as manifest-only and unresolved.
- Dependency manifest and lock files over 10 MiB are rejected with an explicit parser warning; any parser warning makes the snapshot resolution incomplete.
- Offline ingestion tests use isolated temporary databases and explicitly stub Celery dispatch, PyPI, OSV, and resolution network access. They parse fixture source statically and do not run fixture tests or install fixture dependencies.
- Refer to the `docs/plan/` directory for architecture, module designs, API specifications, testing strategy, and implementation roadmap.

## Project Status

This repository is under active development. Features and implementation details may change as development progresses.
