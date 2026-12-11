# 00 — Assumptions and Open Questions

## 1. Purpose & Scope Alignment
This document records the baseline assumptions, default engineering decisions, non-blocking open questions, and plan self-critique for **Dependency Time Machine** based on `README.md` and the planning brief. No conflicts were found between the planning prompt and the `README.md` blueprint; the repository currently contains only a stub `README.md` and `.gitignore`, so all application components will be greenfield.

---

## 2. Explicit Assumptions & Defaults

| Area | Assumption / Default | Rationale | Alternative Rejected |
|---|---|---|---|
| **Repository Root** | All deliverables live under `dependency-time-machine/docs/plan/`, and the monorepo will be scaffolded inside `dependency-time-machine/`. | Matches existing Git workspace layout. | Creating a sibling folder outside the git repo. |
| **Target Ecosystem (MVP)** | Python 3.10–3.12 target repositories using `requirements.txt` (including `-r` includes) and/or `pyproject.toml` (PEP 621 / Poetry / pip-tools). | Matches README §12 one-semester Python-first scope. | Supporting Conda, Pipenv, or multi-language manifests in Phase 1. |
| **Target Repo Test Runner** | Target repositories use `pytest` (discoverable via `pytest --collect-only` or configured command). | Standard Python test runner specified in fixed stack. | Arbitrary `tox`/`nox`/`unittest` auto-detection in MVP. |
| **Host Environment** | Local dev uses Docker Engine (Linux containers via Docker Desktop on Windows or native Linux) with Compose v2. | Required for hardened sandbox containers and Postgres/Redis. | Local `venv`-only sandboxing (insufficient isolation). |
| **LLM Provider** | Provider-agnostic adapter (`LLMClient` protocol) defaulting to OpenAI/Gemini-compatible structured JSON-schema output via `httpx` or official SDK, configurable via env vars (`LLM_PROVIDER`, `LLM_MODEL`, `LLM_API_KEY`). | Prevents vendor lock-in while enforcing strict Pydantic validation. | Hardcoding a single SDK or free-text completion parsing. |
| **Authentication (App)** | Single-tenant / local developer workspace mode in MVP (API key or local dev session), with GitHub App / PAT stored encrypted at rest for Phase 6 PR publishing. | Avoids blocking core simulation/analysis on multi-user RBAC. | Full OAuth + multi-tenant RBAC in Phase 1. |
| **Curated API Change Dataset** | MVP semantic compatibility checks target a curated catalog of ~8–10 popular Python libraries (e.g., `pydantic` v1→v2, `sqlalchemy` 1.4→2.0, `fastapi`, `requests`, `urllib3`, `numpy`, `pandas`, `pytest`, `httpx`, `cryptography`) plus dynamic AST/signature inspection across installed baseline vs. target wheels where available. | Curated rules give immediate high-precision matches; wheel introspection scales beyond static lists. | Trying to parse arbitrary unstructured changelogs via LLM as ground truth (violates evidence-first rule). |
| **Database Primary Keys** | UUIDv4 primary keys on core entities (`repositories`, `snapshots`, `upgrade_scenarios`, etc.) with `TIMESTAMP WITH TIME ZONE` timestamps. | Safe across distributed Celery workers and API server. | Auto-increment integers exposed directly in URLs. |

---

## 3. Open Questions (Non-Blocking for Planning, Confirm Before Execution)

None of these block generating the implementation plan, as reasonable defaults are used throughout `01`–`15`. Please confirm before Phase 1 / Phase 3 / Phase 6 execution:

1. **Q1 — LLM Provider Choice:** Which LLM provider and model should be configured as the primary default in `.env.example` (e.g., Gemini API, OpenAI, Anthropic, or local Ollama)? *Default used in plan: provider-agnostic client with Gemini/OpenAI JSON-schema adapters.*
2. **Q2 — Host OS for Sandbox Execution:** Will demos and CI run primarily on Linux (GitHub Actions / WSL2) or Windows Docker Desktop? (Affects whether `--read-only` + `seccomp` + `--user` + internal Docker bridge network flags require WSL2 backend tweaks). *Default used in plan: Linux containers via Docker Engine / Docker Desktop WSL2.*
3. **Q3 — Target Repo Access Mode in MVP:** Should Phase 1 prioritize local Git repo path / ZIP upload first, and defer remote GitHub OAuth cloning to Phase 6? *Default used in plan: Local path / ZIP upload + public HTTPS git clone in Phase 1; GitHub App webhook/PR publishing in Phase 6.*
4. **Q4 — Curated Library List for Semantic Checks:** Are there specific Python libraries you want included in the semantic API breakage benchmark (e.g., `pydantic`, `sqlalchemy`, `fastapi`, `numpy`, `pandas`)? *Default used in plan: `pydantic`, `sqlalchemy`, `fastapi`, `urllib3`, `requests`, `numpy`, `pandas`, `marshmallow`.*
5. **Q5 — Team Size:** Is this a solo semester project or a 2–4 person team? *Default used in plan: 14-week semester plan structured by role (`Backend`, `Frontend`, `Infra/Sandbox`, `ML/Eval`) so tasks can be executed sequentially by 1–2 developers or in parallel by 3–4.*

---

## 4. Plan Self-Critique ("Plan Weaknesses")

Honest assessment of weak spots and risks in this plan so they are monitored early:

1. **Docker-in-Docker vs. Host Docker Socket Risk:** Running Celery workers inside Docker Compose while spawning sandbox containers typically mounts `/var/run/docker.sock` into the worker container. If compromised, socket access equals root on the host. *Mitigation in `07-sandbox-spec.md`:* isolate the sandbox runner behind a dedicated minimal `sandbox-proxy` or socket-broker service, never mount `docker.sock` into the API container, and strictly validate all container arguments in code.
2. **Egress Proxy Complexity on Windows/Docker Desktop:** An HTTP/HTTPS allowlist proxy (Squid or `mitmproxy` / tinyproxy) inside an isolated Docker internal network adds networking setup friction during early local development. *Mitigation:* Phase 3 starts with `--network=none` for test execution and a dedicated `dtm_egress_net` + `tinyproxy` container for `pip download`/`pip install`; documented with explicit smoke tests.
3. **Curated vs. Automated API Diff Coverage:** Relying only on manually curated breaking-change rules limits recall on obscure packages; relying on automated `inspect`/AST diffing of downloaded wheels requires downloading both old and new wheels before running simulation. *Mitigation:* Combine a small curated JSON rule set (`api_changes` seed) with a deterministic AST signature extractor (`griffe` or `ast`-based wheel parser) in Phase 2/4.
4. **Target Repo Environment Diversity:** Real Python projects often need system C-libraries (`libpq-dev`, `gcc`) or custom `CONDA`/Poetry lockfiles or `.env` test fixtures. *Mitigation:* Explicitly scope MVP to pure-Python / manylinux-wheel projects with `pytest`, and surface clear `environment_unsupported` diagnostics rather than silent failures.
5. **Evaluation Dataset Labeling Effort:** Building a leak-free labelled dataset of real historical good/bad Python upgrades (`eval_cases`) is time-consuming and often underestimated. *Mitigation:* Schedule dataset curation incrementally starting in Week 8 (not just Week 12), starting with 6 synthetic fixture repos + 15–20 real OSS PR/commit upgrade pairs.
6. **14-Week Semester Compression:** Phases 1–6 encompass a rich platform (temporal graph, AST/LibCST, Docker sandbox, LLM agent, conflict planner, ML eval, GitHub App, OpenTelemetry). *Mitigation:* Strictly enforce the **MVP Cut Line** at Week 9 (`12-roadmap.md`); Phases 5–6 stretch items are modular and decoupled so an incomplete stretch feature never breaks the core demo.
