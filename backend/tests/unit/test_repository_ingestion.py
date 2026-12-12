from __future__ import annotations

import stat
import zipfile
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi import HTTPException

from app.api.v1 import repositories as repositories_api
from app.config import get_settings
from app.models.governance import Job
from app.services.repository_service import _safe_extract_zip, validate_repository_source


def test_zip_extraction_rejects_sibling_prefix_traversal(tmp_path: Path) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("../repo-escape/payload.txt", "outside")

    with pytest.raises(HTTPException) as exc_info:
        _safe_extract_zip(archive_path, dest_dir)

    assert exc_info.value.status_code == 400
    assert not (tmp_path / "repo-escape" / "payload.txt").exists()


def test_zip_extraction_accepts_entries_inside_destination(tmp_path: Path) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "safe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("app/client.py", "source")
        archive.writestr("README.md", "fixture")

    _safe_extract_zip(archive_path, dest_dir)

    assert (dest_dir / "app" / "client.py").read_text(encoding="utf-8") == "source"


@pytest.mark.parametrize(
    "filename",
    [
        "..\\repo-escape\\payload.txt",
        "C:\\outside\\payload.txt",
        "//server/share/payload.txt",
        "CON.txt",
        "folder./payload.txt",
    ],
)
def test_zip_extraction_rejects_windows_unsafe_names(tmp_path: Path, filename: str) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "unsafe.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(filename, "outside")

    with pytest.raises(HTTPException):
        _safe_extract_zip(archive_path, dest_dir)


@pytest.mark.parametrize("file_type", [stat.S_IFLNK, stat.S_IFCHR])
def test_zip_extraction_rejects_special_file_entries(
    tmp_path: Path,
    file_type: int,
) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "special.zip"
    info = zipfile.ZipInfo("special-entry")
    info.create_system = 3
    info.external_attr = (file_type | 0o777) << 16
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr(info, "target")

    with pytest.raises(HTTPException):
        _safe_extract_zip(archive_path, dest_dir)


def test_zip_wrapper_flattening_preserves_single_logical_directory(tmp_path: Path) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "wrapped.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("project/requirements.txt", "requests==2.31.0")

    _safe_extract_zip(archive_path, dest_dir)

    assert (dest_dir / "requirements.txt").is_file()
    assert not (dest_dir / "project").exists()


def test_zip_extraction_does_not_flatten_a_single_source_directory(tmp_path: Path) -> None:
    dest_dir = tmp_path / "repo"
    dest_dir.mkdir()
    archive_path = tmp_path / "source-only.zip"
    with zipfile.ZipFile(archive_path, "w") as archive:
        archive.writestr("app/client.py", "source")

    _safe_extract_zip(archive_path, dest_dir)

    assert (dest_dir / "app" / "client.py").is_file()


def test_local_source_must_be_within_configured_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    allowed_root = tmp_path / "allowed"
    repository = allowed_root / "repo"
    outside = tmp_path / "outside"
    repository.mkdir(parents=True)
    outside.mkdir()
    monkeypatch.setattr(get_settings(), "local_repository_roots", [allowed_root])

    assert validate_repository_source("local_path", str(repository)) == str(repository.resolve())
    with pytest.raises(HTTPException) as exc_info:
        validate_repository_source("local_path", str(outside))

    assert exc_info.value.status_code == 400


@pytest.mark.parametrize(
    "source_uri",
    [
        "http://github.com/org/repo",
        "https://github.com.evil.example/org/repo",
        "https://user:token@github.com/org/repo",
        "https://github.com:8443/org/repo",
        "https://github.com/org/repo?redirect=https://example.com",
        "https://github.com/org/repo%2Fother",
        "https://github.com/-org/repo",
        "https://github.com/org-/repo",
        "https://github.com/or--g/repo",
        "https://github.com/org/.repo",
        "https://github.com/org/repo..name",
        "https://github.com/org/repo/",
        "https://github.com/org/repo/extra",
    ],
)
def test_git_source_rejects_untrusted_url_shapes(source_uri: str) -> None:
    with pytest.raises(HTTPException) as exc_info:
        validate_repository_source("git_url", source_uri)

    assert exc_info.value.status_code == 400


@pytest.mark.parametrize(
    "source_uri",
    [
        "https://github.com/org/repo",
        "https://github.com/org/repo.git",
        "https://github.com/org-name/repo_name",
    ],
)
def test_git_source_accepts_github_https_repository_urls(source_uri: str) -> None:
    assert validate_repository_source("git_url", source_uri) == source_uri


def test_dispatch_marks_job_failed_when_broker_is_unavailable(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = Job(id=uuid4(), job_type="ingest", status="queued")
    repo = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(repositories_api, "is_broker_reachable", lambda: False)
    monkeypatch.setattr(
        repositories_api.ingest_repository_task,
        "delay",
        lambda *args, **kwargs: pytest.fail("Unavailable broker must not enqueue a task."),
    )

    repositories_api._dispatch_ingest(job, repo)

    assert job.status == "failed"
    assert job.current_step == "dispatch_failed"
    assert "broker is unavailable" in job.error_message


def test_dispatch_enqueue_exception_is_reported_without_exposing_exception(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = Job(id=uuid4(), job_type="ingest", status="queued")
    repo = SimpleNamespace(id=uuid4())
    monkeypatch.setattr(repositories_api, "is_broker_reachable", lambda: True)

    def fail_enqueue(*args, **kwargs):
        raise RuntimeError("sensitive connection details")

    monkeypatch.setattr(repositories_api.ingest_repository_task, "delay", fail_enqueue)

    repositories_api._dispatch_ingest(job, repo)

    assert job.status == "failed"
    assert job.current_step == "dispatch_failed"
    assert job.error_message == "Ingestion task could not be enqueued."
    assert "sensitive connection details" not in job.error_message
