from __future__ import annotations

from pathlib import Path

import pytest
from fastapi import HTTPException

from app.services.repository_service import safe_delete_repository_storage


def test_repository_storage_rejects_outside_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    root = tmp_path / "repos"
    root.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    monkeypatch.setattr(get_settings(), "repo_storage_root", root)

    with pytest.raises(HTTPException) as exc_info:
        safe_delete_repository_storage(outside)
    assert exc_info.value.status_code == 400
    assert outside.is_dir()


def test_repository_storage_rejects_root_itself(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    root = tmp_path / "repos"
    root.mkdir()
    monkeypatch.setattr(get_settings(), "repo_storage_root", root)

    with pytest.raises(HTTPException) as exc_info:
        safe_delete_repository_storage(root)
    assert exc_info.value.status_code == 400
    assert root.is_dir()


def test_repository_storage_deletes_child(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    root = tmp_path / "repos"
    child = root / "repo-id"
    child.mkdir(parents=True)
    monkeypatch.setattr(get_settings(), "repo_storage_root", root)

    safe_delete_repository_storage(child)
    assert not child.exists()
