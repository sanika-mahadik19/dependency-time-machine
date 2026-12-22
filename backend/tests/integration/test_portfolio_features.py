from __future__ import annotations

import io
import uuid
import zipfile
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.api.v1 import repositories as repositories_api
from app.api.v1 import snapshots as snapshots_api
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.analysis import VulnerabilityRecord
from app.models.graph import PackageNode
from app.models.repository import Repository, Severity
from app.services import repository_service, scenario_service
from app.services.repository_service import ingest_snapshot_sync

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "repos"


@pytest.fixture()
def authed_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "portfolio_test.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    settings = get_settings()
    monkeypatch.setattr(settings, "repo_storage_root", tmp_path / "repos")
    monkeypatch.setattr(settings, "sandbox_worktree_root", tmp_path / "worktrees")
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(repositories_api, "_dispatch_ingest", lambda *args, **kwargs: None)

    resolver = repository_service.resolve_requirements

    def offline_resolver(requirements, **kwargs):
        kwargs["allow_network"] = False
        return resolver(requirements, **kwargs)

    monkeypatch.setattr(repository_service, "resolve_requirements", offline_resolver)
    monkeypatch.setattr(scenario_service, "resolve_requirements", offline_resolver)
    monkeypatch.setattr(repository_service, "fetch_pypi_package_info", lambda *args, **kwargs: {})
    monkeypatch.setattr(repository_service, "query_osv_batch", lambda *args, **kwargs: {})
    monkeypatch.setattr(scenario_service, "query_osv_batch", lambda *args, **kwargs: {})

    app = create_app()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    reg = client.post(
        "/api/v1/auth/register",
        json={
            "email": "reviewer@example.com",
            "full_name": "Sanika Reviewer",
            "password": "Password123!",
        },
    )
    assert reg.status_code == 201
    yield client, TestingSession
    engine.dispose()


def _upload_clean_fixture(client: TestClient, name: str) -> str:
    fixture_dir = FIXTURES_DIR / "fixture_clean_patch"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for file in fixture_dir.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts:
                zf.write(file, arcname=file.relative_to(fixture_dir).as_posix())
    resp = client.post(
        "/api/v1/repositories/upload",
        data={"name": name, "test_command": "pytest"},
        files={"archive": (f"{name}.zip", buf.getvalue(), "application/zip")},
    )
    assert resp.status_code == 202
    return resp.json()["repository"]["id"]


def test_dashboard_vulns_reports_diff_approvals_and_profile_flows(
    authed_client,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    client, TestingSession = authed_client

    repo_id = _upload_clean_fixture(client, "portfolio-repo")
    with TestingSession() as db:
        repo = db.get(Repository, uuid.UUID(repo_id))
        assert repo is not None
        snap = ingest_snapshot_sync(db, repo, allow_network=False)
        snap.stats = {**(snap.stats or {}), "vulnerability_data_status": "available"}
        node = db.scalar(select(PackageNode).where(PackageNode.snapshot_id == snap.id))
        assert node is not None
        db.add(
            VulnerabilityRecord(
                package_node_id=node.id,
                package_name=node.name,
                advisory_id="GHSA-demo-1234",
                aliases=["CVE-2026-0001"],
                severity=Severity.HIGH,
                cvss_score=7.5,
                affected_ranges=[{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2.32.0"}]}],
                fixed_versions=["2.32.0"],
                summary="Demo high severity advisory",
            )
        )
        db.commit()
        snap_id = str(snap.id)
        package_name = node.name

    # Dashboard breakdown & repo filter
    dash = client.get(f"/api/v1/dashboard/summary?repo_id={repo_id}")
    assert dash.status_code == 200
    dash_data = dash.json()
    assert dash_data["repository_count"] == 1
    assert dash_data["direct_dependencies"] >= 1
    assert dash_data["risk_breakdown"]["denominator"] >= 1
    assert dash_data["risk_breakdown"]["categories"]["high"]["count"] == 1
    assert dash_data["risk_breakdown"]["categories"]["high"]["percentage"] > 0

    # Vulnerabilities sorting + scan_summary
    vulns_resp = client.get("/api/v1/vulnerabilities?severity=high&sort_by=risk")
    assert vulns_resp.status_code == 200
    vulns_payload = vulns_resp.json()
    assert vulns_payload["scan_summary"]["complete_scans"] == 1
    assert len(vulns_payload["items"]) == 1
    assert vulns_payload["items"][0]["advisory_id"] == "GHSA-demo-1234"
    assert vulns_payload["items"][0]["risk_category"] == "High Risk"
    assert len(vulns_payload["items"][0]["references"]) >= 2

    monkeypatch.setattr(
        snapshots_api,
        "fetch_pypi_package_info",
        lambda _package: {"latest_version": "2.32.3", "available_versions": ["2.32.3"]},
    )
    invalid_version = client.get(
        f"/api/v1/snapshots/{snap_id}/packages/{package_name}/versions",
        params={"target_version": "not-a-version"},
    )
    assert invalid_version.status_code == 422
    valid_version = client.get(
        f"/api/v1/snapshots/{snap_id}/packages/{package_name}/versions",
        params={"target_version": "2.32.3"},
    )
    assert valid_version.status_code == 200
    assert valid_version.json()["compared_version"] == "2.32.3"
    assert valid_version.json()["compatibility_status"] == "compared"

    # Scenario creation & diff
    sc_resp = client.post(
        f"/api/v1/repositories/{repo_id}/scenarios",
        json={
            "base_snapshot_id": snap_id,
            "name": "Upgrade requests to 2.32.3",
            "target_packages": {"requests": "==2.32.3"},
        },
    )
    assert sc_resp.status_code == 201
    sc_id = sc_resp.json()["id"]

    sc_diff = client.get(f"/api/v1/scenarios/{sc_id}/diff")
    assert sc_diff.status_code == 200
    assert any(item["name"] == "requests" for item in sc_diff.json()["upgraded"])

    # Report generation (repository + portfolio) and PDF download
    repo_rep = client.post(
        "/api/v1/reports/generate",
        json={"report_type": "repository", "repository_id": repo_id},
    )
    assert repo_rep.status_code == 201
    rep_id = repo_rep.json()["id"]

    port_rep = client.post("/api/v1/reports/generate", json={"report_type": "portfolio"})
    assert port_rep.status_code == 201

    history = client.get("/api/v1/reports/history")
    assert history.status_code == 200
    assert len(history.json()) == 2

    pdf_resp = client.get(f"/api/v1/reports/{rep_id}/download?format=pdf")
    assert pdf_resp.status_code == 200
    assert pdf_resp.headers["content-type"].startswith("application/pdf")
    assert pdf_resp.content.startswith(b"%PDF-1.4")

    # Approvals queue, approval decision, and duplicate/conflicting guard
    queue = client.get("/api/v1/approvals").json()
    assert len(queue["pending_scenarios"]) == 1
    payload_hash = queue["pending_scenarios"][0]["payload_hash"]

    approve = client.post(
        f"/api/v1/scenarios/{sc_id}/approvals",
        json={
            "action": "publish_pr_comment",
            "target_ref": "PR#7",
            "confirm_payload_hash": payload_hash,
            "reviewer_comment": "Approved after review",
        },
    )
    assert approve.status_code == 201

    conflict = client.post(
        f"/api/v1/scenarios/{sc_id}/approvals/reject",
        json={"reviewer_comment": "Conflicting reject"},
    )
    assert conflict.status_code == 409

    # Profile update
    patch_me = client.patch("/api/v1/auth/me", json={"full_name": "Sanika Updated"})
    assert patch_me.status_code == 200
    assert patch_me.json()["full_name"] == "Sanika Updated"
