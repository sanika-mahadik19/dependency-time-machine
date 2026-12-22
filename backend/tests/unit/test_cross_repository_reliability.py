from __future__ import annotations

import io
import zipfile
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

import app.analyzers.osv_client as osv_client_module
import app.analyzers.pypi_client as pypi_client_module
import app.analyzers.resolver as resolver_module
from app.analyzers.manifest_parser import ParsedRequirement, parse_repository_manifests
from app.analyzers.osv_client import (
    _cvss_v3_base_score,
    query_osv_batch,
    version_in_osv_ranges,
)
from app.analyzers.resolver import resolve_requirements
from app.api.v1 import repositories as repositories_api
from app.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import create_app
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import Repository, RiskLevel, ScenarioStatus
from app.models.simulation import UpgradeScenario
from app.sandbox_runner.docker_runner import _build_target_requirements
from app.sandbox_runner.junit_parser import diff_test_suites, parse_junit_xml
from app.services import repository_service, scenario_service
from app.services.repository_service import ingest_snapshot_sync


def test_uv_lock_name_only_dependencies_inline_metadata_and_dev_groups(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "my-service"
version = "0.1.0"
requires-python = ">=3.11"
dependencies = ["requests>=2.31.0"]

[dependency-groups]
test = ["pytest>=8.0"]
dev = [{ include-group = "test" }, "ruff>=0.4"]

[tool.uv]
default-groups = ["dev"]
""",
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(
        """
version = 1
requires-python = ">=3.11"

[[package]]
name = "my-service"
version = "0.1.0"
source = { virtual = "." }
dependencies = [
  { name = "requests" },
]

[package.dev-dependencies]
dev = [
  { name = "pytest" },
  { name = "ruff" },
]

[package.metadata]
requires-dist = [
  { name = "requests", specifier = ">=2.31.0" },
]

[package.metadata.requires-dev]
dev = [
  { name = "pytest", specifier = ">=8.0" },
  { name = "ruff", specifier = ">=0.4" },
]

[[package]]
name = "requests"
version = "2.32.3"
dependencies = [
  { name = "certifi" },
  { name = "urllib3" },
]

[[package]]
name = "certifi"
version = "2024.12.14"

[[package]]
name = "urllib3"
version = "2.2.3"
""",
        encoding="utf-8",
    )

    parsed = parse_repository_manifests(tmp_path)
    assert parsed.warnings == []
    assert parsed.unsupported_manifests == []
    assert parsed.default_dependency_groups == ["dev"]

    runtime_reqs = [r for r in parsed.requirements if not r.is_optional]
    dev_reqs = [r for r in parsed.requirements if r.is_optional]
    assert [r.name for r in runtime_reqs] == ["requests"]
    assert {r.name for r in dev_reqs} == {"pytest", "ruff"}

    resolution = resolve_requirements(
        parsed.requirements,
        allow_network=False,
        python_version="3.12",
        target_platform="linux",
        locked_packages=parsed.locked_packages,
        project_requires_python=parsed.requires_python,
    )
    assert resolution.success is True, resolution.failure_reasons
    assert set(resolution.packages) == {"requests", "certifi", "urllib3"}
    assert "pytest" not in resolution.packages
    assert "ruff" not in resolution.packages
    assert ("requests", "certifi", "") in resolution.edges
    assert ("requests", "urllib3", "") in resolution.edges
    assert resolution.dependency_groups == {"test": 1, "dev": 2}


def test_pep735_cyclic_include_group_is_guarded_and_reported(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "cycle-app"
version = "0.1.0"
dependencies = []

[dependency-groups]
a = [{ include-group = "b" }, "pytest>=8.0"]
b = [{ include-group = "a" }]
""",
        encoding="utf-8",
    )

    parsed = parse_repository_manifests(tmp_path)
    assert any("cyclic PEP 735 dependency group include" in w for w in parsed.warnings)
    assert any(r.name == "pytest" and r.is_optional for r in parsed.requirements)


def test_dev_only_repository_keeps_dev_deps_out_of_runtime_graph(tmp_path: Path) -> None:
    (tmp_path / "requirements-dev.txt").write_text("pytest==8.3.0\nruff==0.6.0\n", encoding="utf-8")
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "docs-only"
version = "0.1.0"
dependencies = []

[dependency-groups]
docs = ["mkdocs>=1.6"]
""",
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "pytest"
version = "8.3.0"
""",
        encoding="utf-8",
    )

    parsed = parse_repository_manifests(tmp_path)
    assert parsed.warnings == []
    assert all(req.is_optional for req in parsed.requirements)

    resolution = resolve_requirements(
        parsed.requirements,
        allow_network=False,
        locked_packages=parsed.locked_packages,
        project_requires_python=parsed.requires_python,
    )
    assert resolution.success is True
    assert resolution.packages == {}
    assert resolution.dependency_groups == {"dev": 2, "docs": 1}


def test_hashed_requirements_and_split_runtime_requirements_for_sandbox(tmp_path: Path) -> None:
    req_dir = tmp_path / "requirements"
    req_dir.mkdir()
    (req_dir / "base.txt").write_text(
        "requests==2.31.0 \\\n    --hash=sha256:abcdef1234567890\n",
        encoding="utf-8",
    )
    (req_dir / "dev.txt").write_text("pytest==8.3.0\n", encoding="utf-8")

    parsed = parse_repository_manifests(tmp_path)
    assert parsed.warnings == []
    runtime = [r for r in parsed.requirements if not r.is_optional]
    dev = [r for r in parsed.requirements if r.is_optional]
    assert [(r.name, r.specifier) for r in runtime] == [("requests", "==2.31.0")]
    assert [(r.name, r.dependency_group) for r in dev] == [("pytest", "dev")]

    generated = _build_target_requirements(tmp_path, {"requests": "==2.32.3"})
    assert "requests==2.32.3" in generated
    assert "pytest" not in generated

    pyproject_only = tmp_path / "pyproject-repo"
    pyproject_only.mkdir()
    (pyproject_only / "pyproject.toml").write_text(
        '[project]\nname="app"\nversion="0.1.0"\ndependencies=["packaging==24.1"]\n',
        encoding="utf-8",
    )
    assert _build_target_requirements(pyproject_only, None).strip() == "packaging==24.1"
    assert _build_target_requirements(pyproject_only, {"packaging": "==24.2"}).strip() == "packaging==24.2"


def test_incompatible_project_requires_python_fails_resolution(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "py313-app"
version = "0.1.0"
requires-python = ">=3.13"
dependencies = ["requests==2.32.3"]
""",
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(
        """
version = 1
[[package]]
name = "requests"
version = "2.32.3"
""",
        encoding="utf-8",
    )

    parsed = parse_repository_manifests(tmp_path)
    res = resolve_requirements(
        parsed.requirements,
        allow_network=False,
        python_version="3.11",
        locked_packages=parsed.locked_packages,
        project_requires_python=parsed.requires_python,
    )
    assert res.success is False
    assert any("requires-python" in reason for reason in res.failure_reasons)


def test_malformed_lockfile_and_javascript_manifests_report_diagnostics(tmp_path: Path) -> None:
    (tmp_path / "uv.lock").write_text("[[package]\nbroken = [toml", encoding="utf-8")
    (tmp_path / "package.json").write_text('{"name":"ui","dependencies":{"react":"19.0.0"}}', encoding="utf-8")
    (tmp_path / "package-lock.json").write_text('{"lockfileVersion":3}', encoding="utf-8")

    parsed = parse_repository_manifests(tmp_path)
    assert any("invalid TOML syntax" in w for w in parsed.warnings)
    assert "package.json" in parsed.unsupported_manifests
    assert "package-lock.json" in parsed.unsupported_manifests


def test_uv_lock_multi_version_and_platform_selection(tmp_path: Path) -> None:
    (tmp_path / "pyproject.toml").write_text(
        """
[project]
name = "multi-plat"
version = "0.1.0"
dependencies = ["root>=1.0"]
""",
        encoding="utf-8",
    )
    (tmp_path / "uv.lock").write_text(
        """
version = 1

[[package]]
name = "root"
version = "1.0.0"
dependencies = [
  { name = "platpkg", marker = "sys_platform == 'win32'", version = "1.0.0" },
  { name = "platpkg", marker = "sys_platform == 'linux'", version = "2.0.0" },
]

[[package]]
name = "platpkg"
version = "1.0.0"
resolution-markers = ["sys_platform == 'win32'"]

[[package]]
name = "platpkg"
version = "2.0.0"
resolution-markers = ["sys_platform == 'linux'"]
""",
        encoding="utf-8",
    )

    parsed = parse_repository_manifests(tmp_path)
    linux_res = resolve_requirements(
        parsed.requirements,
        allow_network=False,
        target_platform="linux",
        locked_packages=parsed.locked_packages,
    )
    win_res = resolve_requirements(
        parsed.requirements,
        allow_network=False,
        target_platform="windows",
        locked_packages=parsed.locked_packages,
    )
    assert linux_res.success is True
    assert linux_res.packages["platpkg"].version == "2.0.0"
    assert win_res.success is True
    assert win_res.packages["platpkg"].version == "1.0.0"


def test_osv_cvss_vector_range_matching_normalization_and_partial_status(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert _cvss_v3_base_score("CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H") == 9.8
    assert version_in_osv_ranges(
        "1.1.0",
        [{"type": "ECOSYSTEM", "events": [{"introduced": "1.0.0"}, {"last_affected": "1.2.0"}]}],
    )
    assert not version_in_osv_ranges(
        "1.2.1",
        [{"type": "ECOSYSTEM", "events": [{"introduced": "1.0.0"}, {"last_affected": "1.2.0"}]}],
    )
    assert version_in_osv_ranges(
        "0.5.0",
        [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}]}],
    )

    osv_client_module._cache.clear()
    req_post = httpx.Request("POST", osv_client_module.OSV_BATCH_URL)
    req_get = httpx.Request("GET", osv_client_module.OSV_VULN_URL)

    def fake_post(url: str, json: dict, timeout: float = 15.0):
        assert json["queries"][0]["package"]["name"] == "python-dateutil"
        return httpx.Response(
            200,
            json={"results": [{"vulns": [{"id": "GHSA-ok-1"}, {"id": "GHSA-fail-2"}]}]},
            request=req_post,
        )

    def fake_get(url: str, timeout: float = 10.0):
        if url.endswith("/GHSA-ok-1"):
            return httpx.Response(
                200,
                json={
                    "id": "GHSA-ok-1",
                    "severity": [
                        {
                            "type": "CVSS_V3",
                            "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
                        }
                    ],
                    "affected": [
                        {
                            "package": {"name": "python_dateutil"},
                            "ranges": [{"type": "ECOSYSTEM", "events": [{"introduced": "0"}, {"fixed": "2.9.0"}]}],
                        }
                    ],
                    "summary": "Demo advisory",
                },
                request=req_get,
            )
        return httpx.Response(503, text="upstream down", request=req_get)

    monkeypatch.setattr(osv_client_module.httpx, "post", fake_post)
    monkeypatch.setattr(osv_client_module.httpx, "get", fake_get)

    hits = query_osv_batch([("python_dateutil", "2.8.2")])
    assert osv_client_module.last_query_status == "partial"
    assert len(hits["python_dateutil"]) == 1
    assert hits["python_dateutil"][0]["cvss_score"] == 9.8
    assert str(hits["python_dateutil"][0]["severity"]) == "critical"


def test_junit_diff_matches_collected_paths_without_false_unexecuted(tmp_path: Path) -> None:
    xml_path = tmp_path / "junit.xml"
    xml_path.write_text(
        """<?xml version="1.0" encoding="utf-8"?>
<testsuite tests="2" failures="0" errors="0" skipped="0">
  <testcase classname="tests.test_app" name="test_passes" time="0.01" />
  <testcase classname="tests.nested.test_sub.TestSuite" name="test_method[case1]" time="0.02" />
</testsuite>
""",
        encoding="utf-8",
    )
    parsed = parse_junit_xml(xml_path)
    diff = diff_test_suites(
        [
            {"nodeid": "tests.test_app::test_passes", "status": "passed"},
            {"nodeid": "tests.nested.test_sub.TestSuite::test_method[case1]", "status": "passed"},
        ],
        [c.__dict__ for c in parsed.cases],
        all_collected_nodeids=[
            "tests/test_app.py::test_passes",
            "tests/nested/test_sub.py::TestSuite::test_method[case1]",
            "tests/test_skipped.py::test_never_ran",
        ],
    )
    assert diff.unexecuted_tests == ["tests/test_skipped.py::test_never_ran"]


def test_unavailable_pypi_package_does_not_claim_success_or_conflict(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    pypi_client_module.clear_pypi_cache()
    monkeypatch.setattr(
        resolver_module,
        "fetch_pypi_project_metadata",
        lambda name, **kwargs: (_ for _ in ()).throw(
            resolver_module.PyPIClientError("PyPI package or release was not found.")
        ),
    )
    res = resolve_requirements([ParsedRequirement(name="private-internal-pkg", specifier=">=1.0")])
    assert res.success is False
    assert res.conflicts == []
    assert any("private-internal-pkg" in reason for reason in res.failure_reasons)


def test_dashboard_and_ingestion_report_partial_and_failed_upgrades_honestly(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    db_file = tmp_path / "cross_repo.db"
    engine = create_engine(f"sqlite:///{db_file}", connect_args={"check_same_thread": False})
    Base.metadata.create_all(bind=engine)
    TestingSession = sessionmaker(bind=engine, autocommit=False, autoflush=False)

    settings = get_settings()
    monkeypatch.setattr(settings, "repo_storage_root", tmp_path / "repos")
    monkeypatch.setattr(settings, "sandbox_worktree_root", tmp_path / "worktrees")
    monkeypatch.setattr(settings, "app_env", "test")
    monkeypatch.setattr(repositories_api, "_dispatch_ingest", lambda *args, **kwargs: None)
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
    assert client.post(
        "/api/v1/auth/register",
        json={"email": "qa@example.com", "full_name": "QA User", "password": "Password123!"},
    ).status_code == 201

    # Upload uv.lock-based repository archive
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "pyproject.toml",
            '[project]\nname="uv-demo"\nversion="0.1.0"\ndependencies=["requests>=2.31"]\n',
        )
        zf.writestr(
            "uv.lock",
            'version = 1\n[[package]]\nname = "requests"\nversion = "2.32.3"\n'
            'dependencies = [{ name = "certifi" }]\n'
            '[[package]]\nname = "certifi"\nversion = "2024.12.14"\n',
        )
    resp = client.post(
        "/api/v1/repositories/upload",
        data={"name": "uv-demo", "test_command": "pytest"},
        files={"archive": ("uv-demo.zip", buf.getvalue(), "application/zip")},
    )
    assert resp.status_code == 202
    repo_id = resp.json()["repository"]["id"]

    with TestingSession() as db:
        repo = db.get(Repository, __import__("uuid").UUID(repo_id))
        assert repo is not None
        snap = ingest_snapshot_sync(db, repo, allow_network=False)
        assert snap.stats["resolution_success"] is True
        assert snap.stats["node_count"] == 2
        nodes = {n.name: n for n in db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all()}
        assert nodes["certifi"].resolved_version == "2024.12.14"
        nodes["certifi"].pypi_metadata = {"latest_version": "9999.0.0"}
        assert db.scalar(select(DependencyEdge).where(DependencyEdge.snapshot_id == snap.id)) is not None

        # Simulate a completed simulation whose observed tests failed (critical observed risk)
        sc = UpgradeScenario(
            repository_id=repo.id,
            base_snapshot_id=snap.id,
            name="Failed major upgrade",
            target_packages={"requests": "==3.0.0"},
            status=ScenarioStatus.COMPLETED,
            static_risk_level=RiskLevel.HIGH,
            static_risk_score=40,
            observed_risk_level=RiskLevel.CRITICAL,
            observed_risk_reasons=[{"rule_id": "OBS_INSTALL_OR_RUNTIME_ERROR", "summary": "Test failed"}],
        )
        db.add(sc)
        # Also simulate partial OSV scan on snapshot
        snap.stats = {**snap.stats, "vulnerability_data_status": "partial"}
        db.commit()

    dash = client.get("/api/v1/dashboard/summary")
    assert dash.status_code == 200
    data = dash.json()
    assert data["osv_scan_status"] == "incomplete"
    assert data["completed_scenarios"] == 1
    assert data["successful_scenarios"] == 0

    vulns = client.get("/api/v1/vulnerabilities")
    assert vulns.status_code == 200
    assert vulns.json()["scan_summary"]["incomplete_or_failed_scans"] == 1
    assert SimpleNamespace(**data).successful_scenarios == 0

    repository_report = client.post(
        "/api/v1/reports/generate",
        json={"report_type": "repository", "repository_id": repo_id},
    )
    assert repository_report.status_code == 201
    assert (
        repository_report.json()["report_data"]["structured_report"]["executive_summary"]["overall_status"]
        == "Verification incomplete"
    )
    assert repository_report.json()["report_data"]["risk_distribution"]["low"] == 0
    assert repository_report.json()["report_data"]["dependency_summary"]["outdated"] == 1
    portfolio_report = client.post(
        "/api/v1/reports/generate",
        json={"report_type": "portfolio"},
    )
    assert portfolio_report.status_code == 201
    assert (
        portfolio_report.json()["report_data"]["structured_report"]["executive_summary"]["overall_status"]
        == "Verification incomplete"
    )

    engine.dispose()
