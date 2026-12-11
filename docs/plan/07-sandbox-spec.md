# 07 — Hardened Sandbox & Simulation Specification

## 1. Security Model & Non-Negotiable Guarantees

Target repository code (`setup.py`, `pyproject.toml` build hooks, test suites) is **untrusted**. Every simulation executes inside disposable Linux containers managed by `backend/app/sandbox_runner/` with:
- **Zero Secrets:** No host env vars, `.env` files, GitHub tokens, DB passwords, or LLM API keys are passed to the container.
- **No Host Mounts:** Only the ephemeral Git worktree directory (`/workspace`, read-only during test step or isolated copy) and an output directory (`/out`, `rw`, size-capped) are mounted. Never mount `/var/run/docker.sock`, `$HOME`, or `/etc`.
- **Two-Phase Network Isolation:**
  1. **Install Phase:** Container attaches to `dtm_egress_internal` (an internal Docker bridge with `internal: true`, no direct internet route) and routes HTTP/HTTPS exclusively through `egress-proxy` (`tinyproxy`) allowlisting `pypi.org`, `files.pythonhosted.org`, and `osv.dev` (`443` only).
  2. **Test Phase:** Container runs with `--network=none` (zero network interfaces besides loopback).

---

## 2. Sandbox Dockerfile Strategy (`sandbox/Dockerfile.python-sandbox`)

- **Pinned Base Image:** `python:3.12.7-slim-bookworm@sha256:<pinned_digest>` (built via `.github/workflows/sandbox-image.yml`, digest recorded in `TestRun.container_image`).
- **Non-Root User:** Create `sandbox` (`uid=10001, gid=10001`). Drop all Linux capabilities.
- **Pre-installed Tooling (in image `/opt/dtm-tools` venv, separated from target venv `/opt/target-venv`):**
  - `pip==24.2`, `pip-tools`, `pipdeptree`, `pytest`, `pytest-cov`, `coverage`.
- **Writable Paths:** Only `/opt/target-venv`, `/out`, and `tmpfs` `/tmp` (`nosuid,nodev,noexec` for `/tmp` where compatible with Python wheels; `/opt/target-venv` excludes `suid`).

---

## 3. Container Run Flags & Resource Limits

### Install Phase Flags
```bash
docker run --rm \
  --name "dtm-install-${RUN_ID}" \
  --user 10001:10001 \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --security-opt seccomp=/app/sandbox/seccomp-sandbox.json \
  --read-only \
  --tmpfs /tmp:rw,noexec,nosuid,size=256m \
  --mount type=volume,source="dtm-venv-${RUN_ID}",target=/opt/target-venv \
  --mount type=bind,source="${WORKTREE_PATH}",target=/workspace,readonly \
  --mount type=bind,source="${OUT_PATH}",target=/out \
  --network dtm_egress_internal \
  -e HTTP_PROXY=http://egress-proxy:8888 \
  -e HTTPS_PROXY=http://egress-proxy:8888 \
  -e PIP_NO_CACHE_DIR=1 \
  --cpus 1.5 \
  --memory 1536m \
  --memory-swap 1536m \
  --pids-limit 128 \
  dtm-python-sandbox@sha256:${DIGEST} \
  install --constraints /out/target-constraints.txt
```
*(Hard wall-clock timeout: `300s` enforced by Python `docker_runner.py` -> `docker kill` on expiry.)*

### Test Phase Flags (`--network=none`)
```bash
docker run --rm \
  --name "dtm-test-${RUN_ID}" \
  --user 10001:10001 \
  --cap-drop ALL \
  --security-opt no-new-privileges:true \
  --security-opt seccomp=/app/sandbox/seccomp-sandbox.json \
  --read-only \
  --tmpfs /tmp:rw,nosuid,nodev,size=256m \
  --mount type=volume,source="dtm-venv-${RUN_ID}",target=/opt/target-venv,readonly \
  --mount type=bind,source="${WORKTREE_PATH}",target=/workspace,readonly \
  --mount type=bind,source="${OUT_PATH}",target=/out \
  --network none \
  -e PYTHONDONTWRITEBYTECODE=1 \
  -e HOME=/tmp \
  --cpus 1.5 \
  --memory 1536m \
  --memory-swap 1536m \
  --pids-limit 128 \
  dtm-python-sandbox@sha256:${DIGEST} \
  test --cmd "${SAFE_PYTEST_ARGS}"
```
*(Hard wall-clock timeout: `300s`. Notice `/workspace` and `/opt/target-venv` are both mounted `readonly` during the test phase, and `pytest -o cache_dir=/tmp/pytest_cache` writes only to `tmpfs` and `/out`.)*

> **VERIFY (Host/WSL2 note):** When deploying on Windows Docker Desktop, verify `--security-opt seccomp=...` path resolution inside the worker container vs. host daemon path; store `seccomp-sandbox.json` on the sandbox runner or pass inline JSON profile via Docker Engine API (`SecurityOpt: ["seccomp=<json>"]`).

---

## 4. Egress Proxy Configuration (`sandbox/proxy/tinyproxy.conf`)

- `Port 8888`
- `FilterDefaultDeny Yes`
- `FilterExtended On`
- `Filter "/etc/tinyproxy/allowlist.txt"` containing strictly:
  ```text
  ^pypi\.org$
  ^files\.pythonhosted\.org$
  ^api\.osv\.dev$
  ```
- `ConnectPort 443` only (disables plain HTTP `80` or arbitrary ports).
- Runs on `dtm_egress_internal` (`internal: true` in `docker-compose.yml`) plus external bridge on proxy side only so sandbox containers cannot bypass the proxy to reach host LAN or cloud metadata `169.254.169.254`.

---

## 5. Git Worktree Lifecycle & Cleanup

1. **Checkout (`worktree_manager.py`):**
   - Base mirror repo stored at `/data/repos/{repo_id}/mirror.git` (or unpacked ZIP git-initialized once at ingest).
   - Create isolated worktree: `git -C {mirror} worktree add --detach /data/worktrees/{scenario_id}-{role} {commit_sha}`.
   - For the `upgraded` role, generate `/out/target-constraints.txt` by replacing/adding `target_packages` pins without mutating the main repo branch.
2. **Cleanup (`try ... finally` + periodic Celery beat reaper):**
   - Stop & remove container (`docker rm -f`), delete ephemeral venv volume (`docker volume rm dtm-venv-${RUN_ID}`), remove worktree (`git worktree remove --force ...`), and prune `/data/worktrees/{scenario_id}-*` older than 1 hour via scheduled reaper task.

---

## 6. Pytest Capture & Baseline vs. Upgraded Diffing

### Capture inside Container (`entrypoint.sh`)
- Collect full suite list (if targeted mode): `pytest --collect-only -q > /out/collected.txt`
- Run tests:
  ```bash
  /opt/target-venv/bin/python -m pytest \
    --junitxml=/out/junit.xml \
    --cov=. --cov-report=json:/out/coverage.json \
    -o cache_dir=/tmp/pytest_cache \
    ${SELECTED_NODEIDS_OR_EMPTY} \
    > /out/stdout.log 2> /out/stderr.log
  ```
- Record exact environment provenance:
  - `/opt/target-venv/bin/pip freeze > /out/pip-freeze.txt`
  - `/opt/target-venv/bin/pipdeptree --json-tree > /out/pipdeptree.json`

### Diff Algorithm (`junit_parser.py`)
Map each `<testcase classname="..." name="...">` to canonical `nodeid` (`classname::name`) with status in `{'passed', 'failed', 'error', 'skipped'}`:
- **`newly_failing`:** `baseline[id] == 'passed'` and `upgraded[id] in {'failed', 'error'}` -> emits `Finding(category='test_failure', evidence_type='observed', severity='high')`.
- **`newly_passing`:** `baseline[id] in {'failed', 'error'}` and `upgraded[id] == 'passed'`.
- **`preexisting_failure`:** failed in both baseline and upgraded -> reported separately so it is **not** blamed on the upgrade.
- **`unexecuted_tests`:** `collected_nodeids - set(upgraded.keys())` -> always disclosed in `TestRun.unexecuted_tests` and UI banner.
- **Reproducibility:** Every `TestRun` stores `container_image` (with SHA256), `command`, `env_metadata` (`pip-freeze`), and `base_snapshot.commit_sha`, enabling deterministic re-execution via `POST /scenarios/{id}/run`.
