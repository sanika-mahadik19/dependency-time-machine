from __future__ import annotations

from fastapi.testclient import TestClient

from app.main import app


def test_openapi_contains_core_v1_paths() -> None:
    client = TestClient(app)
    resp = client.get("/openapi.json")
    assert resp.status_code == 200
    paths = resp.json()["paths"]
    expected = {
        "/api/v1/healthz",
        "/api/v1/readyz",
        "/api/v1/repositories",
        "/api/v1/repositories/upload",
        "/api/v1/repositories/{repo_id}/snapshots",
        "/api/v1/snapshots/{snapshot_id}/graph",
        "/api/v1/snapshots/diff",
        "/api/v1/snapshots/{snapshot_id}/packages/{package_name}/versions",
        "/api/v1/repositories/{repo_id}/scenarios",
        "/api/v1/scenarios/{scenario_id}/run",
        "/api/v1/scenarios/{scenario_id}/test-runs",
        "/api/v1/scenarios/{scenario_id}/findings",
        "/api/v1/scenarios/{scenario_id}/report",
        "/api/v1/scenarios/{scenario_id}/approvals",
        "/api/v1/jobs/{job_id}",
    }
    assert expected <= set(paths.keys())
