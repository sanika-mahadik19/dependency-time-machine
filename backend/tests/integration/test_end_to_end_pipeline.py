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
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.analysis import ApiUsage
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Repository
from app.sandbox_runner.docker_runner import SandboxExecutionResult
from app.sandbox_runner.junit_parser import ParsedJUnitResult, TestCaseOutcome
from app.services import repository_service
from app.services.repository_service import ingest_snapshot_sync
from app.services.scenario_service import execute_scenario_simulation

FIXTURES_DIR = Path(__file__).resolve().parents[1] / "fixtures" / "repos"


@pytest.fixture()
def test_client_and_db(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "test_dtm.db"
    engine = create_engine(
        f"sqlite:///{db_file}",
        connect_args={"check_same_thread": False},
    )
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    settings = get_settings()
    monkeypatch.setattr(settings, "repo_storage_root", tmp_path / "repos")
    monkeypatch.setattr(settings, "sandbox_worktree_root", tmp_path / "worktrees")
    monkeypatch.setattr(
        repositories_api,
        "_dispatch_ingest",
        lambda *args, **kwargs: None,
    )
    resolver = repository_service.resolve_requirements

    def offline_resolver(requirements, *, allow_network=False, timeout_seconds=90):
        assert allow_network is False, "Integration tests must not run pip resolution."
        return resolver(requirements, allow_network=False, timeout_seconds=timeout_seconds)

    monkeypatch.setattr(repository_service, "resolve_requirements", offline_resolver)
    monkeypatch.setattr(
        repository_service,
        "fetch_pypi_package_info",
        lambda *args, **kwargs: pytest.fail("Offline integration tests must not query PyPI."),
    )
    monkeypatch.setattr(
        repository_service,
        "query_osv_batch",
        lambda *args, **kwargs: pytest.fail("Offline integration tests must not query OSV."),
    )

    app = create_app()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    client = TestClient(app)
    yield client, TestingSession
    engine.dispose()


def test_offline_clean_fixture_ingestion(test_client_and_db) -> None:
    client, TestingSession = test_client_and_db

    fixture_dir = FIXTURES_DIR / "fixture_clean_patch"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for file in fixture_dir.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts:
                zf.write(file, arcname=file.relative_to(fixture_dir).as_posix())
    buf.seek(0)

    upload_resp = client.post(
        "/api/v1/repositories/upload",
        data={"name": "clean-patch", "test_command": "pytest"},
        files={"archive": ("fixture_clean_patch.zip", buf.getvalue(), "application/zip")},
    )
    assert upload_resp.status_code == 202
    repo_id = uuid.UUID(upload_resp.json()["repository"]["id"])
    job_id = upload_resp.json()["job_id"]
    assert client.get(f"/api/v1/jobs/{job_id}").json()["status"] == "queued"

    with TestingSession() as db:
        repo = db.get(Repository, repo_id)
        assert repo is not None
        snap = ingest_snapshot_sync(db, repo, allow_network=False)

        requests_node = db.scalar(
            select(PackageNode).where(
                PackageNode.snapshot_id == snap.id,
                PackageNode.name == "requests",
            )
        )
        assert requests_node is not None
        assert requests_node.is_direct is True
        assert requests_node.resolved_version == "2.31.0"
        assert requests_node.source == "manifest_only"
        assert snap.lockfile_data["resolution_success"] is False

        edges = db.scalars(
            select(DependencyEdge).where(DependencyEdge.snapshot_id == snap.id)
        ).all()
        assert len(edges) == 1
        assert edges[0].parent_node_id is None
        assert edges[0].child_node_id == requests_node.id
        assert edges[0].edge_type == "direct"

        usages = db.scalars(
            select(ApiUsage).where(
                ApiUsage.snapshot_id == snap.id,
                ApiUsage.package_name == "requests",
            )
        ).all()
        assert any(
            usage.file_path == "app/client.py"
            and usage.symbol_path == "requests.Session"
            for usage in usages
        )


def test_full_ingest_scenario_simulation_report_and_approval(test_client_and_db) -> None:
    client, TestingSession = test_client_and_db

    # Build in-memory ZIP of fixture_pydantic_break
    fixture_dir = FIXTURES_DIR / "fixture_pydantic_break"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        for file in fixture_dir.rglob("*"):
            if file.is_file() and "__pycache__" not in file.parts:
                zf.write(file, arcname=file.relative_to(fixture_dir).as_posix())
    buf.seek(0)

    upload_resp = client.post(
        "/api/v1/repositories/upload",
        data={"name": "pydantic-demo", "test_command": "pytest"},
        files={"archive": ("fixture_pydantic_break.zip", buf.getvalue(), "application/zip")},
    )
    assert upload_resp.status_code == 202
    repo_id = upload_resp.json()["repository"]["id"]
    job_id = upload_resp.json()["job_id"]

    job_resp = client.get(f"/api/v1/jobs/{job_id}")
    assert job_resp.status_code == 200
    assert job_resp.json()["status"] == "queued"

    # Run synchronous ingestion (offline mode for deterministic test)
    with TestingSession() as db:
        repo = db.get(Repository, uuid.UUID(repo_id))
        assert repo is not None
        snap = ingest_snapshot_sync(db, repo, allow_network=False)
        snap_id = str(snap.id)

    graph_resp = client.get(f"/api/v1/snapshots/{snap_id}/graph")
    assert graph_resp.status_code == 200
    assert any(n["name"] == "pydantic" for n in graph_resp.json()["nodes"])

    usages_resp = client.get(f"/api/v1/snapshots/{snap_id}/usages")
    assert usages_resp.status_code == 200
    assert any(u["symbol_path"] == "pydantic.BaseSettings" for u in usages_resp.json())

    # Create upgrade scenario (computes static risk immediately)
    sc_resp = client.post(
        f"/api/v1/repositories/{repo_id}/scenarios",
        json={
            "base_snapshot_id": snap_id,
            "name": "Upgrade pydantic to 2.8.2",
            "target_packages": {"pydantic": "==2.8.2"},
            "test_selection_mode": "full",
        },
    )
    assert sc_resp.status_code == 201
    sc_data = sc_resp.json()
    sc_id = sc_data["id"]
    assert sc_data["static_risk_level"] in {"high", "critical"}
    assert sc_data["observed_risk_level"] is None

    # Execute simulation with deterministic mocked sandbox runner
    def fake_runner(worktree_dir, run_id, *, target_packages=None, test_command="pytest", selected_nodeids=None):
        if target_packages is None:
            return SandboxExecutionResult(
                container_image="dtm-python-sandbox@sha256:abc",
                command=test_command,
                install_exit_code=0,
                test_exit_code=0,
                duration_ms=400,
                junit=ParsedJUnitResult(
                    total=1,
                    passed=1,
                    cases=[TestCaseOutcome(nodeid="tests.test_schemas::test_serialize_user", status="passed")],
                ),
            )
        return SandboxExecutionResult(
            container_image="dtm-python-sandbox@sha256:abc",
            command=test_command,
            install_exit_code=0,
            test_exit_code=1,
            duration_ms=520,
            junit=ParsedJUnitResult(
                total=1,
                failed=1,
                cases=[
                    TestCaseOutcome(
                        nodeid="tests.test_schemas::test_serialize_user",
                        status="failed",
                        error_type="ImportError",
                        message="BaseSettings has been moved to pydantic-settings",
                        traceback='File "/workspace/app/schemas.py", line 3, in <module>\nImportError: BaseSettings moved',
                    )
                ],
            ),
            collected_nodeids=["tests.test_schemas::test_serialize_user"],
        )

    with TestingSession() as db:
        from app.models.simulation import UpgradeScenario

        sc = db.get(UpgradeScenario, uuid.UUID(sc_id))
        assert sc is not None
        execute_scenario_simulation(db, sc, runner_fn=fake_runner)

    # Verify observed risk & partitioned findings
    sc_after = client.get(f"/api/v1/scenarios/{sc_id}").json()
    assert sc_after["observed_risk_level"] == "high"
    assert sc_after["static_risk_level"] in {"high", "critical"}

    findings = client.get(f"/api/v1/scenarios/{sc_id}/findings").json()
    evidence_types = {f["evidence_type"] for f in findings}
    assert {"static", "observed", "inferred"} <= evidence_types

    # Export report and test approval hash gate
    report = client.get(f"/api/v1/scenarios/{sc_id}/report").json()
    assert "## 1. Observed Sandbox Evidence" in report["markdown"]
    assert "## 2. Static & Graph Analysis" in report["markdown"]
    assert "## 3. Inferred Summary" in report["markdown"]

    bad_approval = client.post(
        f"/api/v1/scenarios/{sc_id}/approvals",
        json={
            "action": "publish_pr_comment",
            "target_ref": "PR#12",
            "approved_by": "sanika",
            "confirm_payload_hash": "0" * 64,
        },
    )
    assert bad_approval.status_code == 409

    good_approval = client.post(
        f"/api/v1/scenarios/{sc_id}/approvals",
        json={
            "action": "publish_pr_comment",
            "target_ref": "PR#12",
            "approved_by": "sanika",
            "confirm_payload_hash": report["payload_hash"],
        },
    )
    assert good_approval.status_code == 201
