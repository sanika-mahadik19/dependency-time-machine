from __future__ import annotations

import io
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
from app.models.auth import UserSession


@pytest.fixture()
def auth_client(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    db_file = tmp_path / "auth_test.db"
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

    app = create_app()

    def override_get_db():
        db = TestingSession()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = override_get_db
    yield app, TestingSession
    engine.dispose()


def _make_sample_zip() -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr("requirements.txt", "requests==2.31.0\n")
        zf.writestr("app/main.py", "import requests\n")
    return buf.getvalue()


def test_register_login_logout_and_protected_routes(auth_client) -> None:
    app, TestingSession = auth_client
    client = TestClient(app)

    # Unauthenticated requests must be rejected
    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/repositories").status_code == 401
    assert client.get("/api/v1/dashboard/summary").status_code == 401

    reg_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "Alice@Example.com",
            "full_name": "Alice Reviewer",
            "password": "Password123!",
        },
    )
    assert reg_resp.status_code == 201
    data = reg_resp.json()
    assert data["user"]["email"] == "alice@example.com"
    assert "password" not in str(data).lower()
    assert get_settings().session_cookie_name in reg_resp.cookies

    # Duplicate email returns 409
    dup_resp = client.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "full_name": "Alice Duplicate",
            "password": "Password123!",
        },
    )
    assert dup_resp.status_code == 409

    # Protected route works while signed in
    me_resp = client.get("/api/v1/auth/me")
    assert me_resp.status_code == 200
    assert me_resp.json()["email"] == "alice@example.com"

    # Untrusted cross-origin POST is rejected
    csrf_resp = client.post(
        "/api/v1/repositories",
        headers={"Origin": "https://evil.example"},
        json={
            "name": "blocked",
            "source_type": "git_url",
            "source_uri": "https://github.com/psf/requests",
        },
    )
    assert csrf_resp.status_code == 403

    # Logout revokes DB session and removes access
    logout_resp = client.post("/api/v1/auth/logout")
    assert logout_resp.status_code == 200
    with TestingSession() as db:
        sessions = db.scalars(select(UserSession)).all()
        assert len(sessions) == 1
        assert sessions[0].revoked_at is not None

    assert client.get("/api/v1/auth/me").status_code == 401
    assert client.get("/api/v1/repositories").status_code == 401

    # Wrong password returns 401; valid password restores access
    bad_login = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "WrongPassword1"},
    )
    assert bad_login.status_code == 401

    good_login = client.post(
        "/api/v1/auth/login",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert good_login.status_code == 200
    assert client.get("/api/v1/auth/me").status_code == 200


def test_cross_user_repository_isolation(auth_client) -> None:
    app, _ = auth_client
    alice = TestClient(app)
    bob = TestClient(app)

    alice.post(
        "/api/v1/auth/register",
        json={
            "email": "alice@example.com",
            "full_name": "Alice",
            "password": "Password123!",
        },
    )
    bob.post(
        "/api/v1/auth/register",
        json={
            "email": "bob@example.com",
            "full_name": "Bob",
            "password": "Password123!",
        },
    )

    upload_resp = alice.post(
        "/api/v1/repositories/upload",
        data={"name": "alice-private-repo"},
        files={"archive": ("sample.zip", _make_sample_zip(), "application/zip")},
    )
    assert upload_resp.status_code == 202
    repo_id = upload_resp.json()["repository"]["id"]
    job_id = upload_resp.json()["job_id"]

    # Bob cannot see Alice's repository, job, or delete it
    assert bob.get("/api/v1/repositories").json()["total"] == 0
    assert bob.get(f"/api/v1/repositories/{repo_id}").status_code == 403
    assert bob.get(f"/api/v1/jobs/{job_id}").status_code == 403
    assert bob.delete(f"/api/v1/repositories/{repo_id}").status_code == 403
    assert alice.get(f"/api/v1/repositories/{repo_id}").status_code == 200
