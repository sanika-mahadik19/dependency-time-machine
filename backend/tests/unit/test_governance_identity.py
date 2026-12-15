from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.api.v1.scenarios import _reviewer_identity


def test_reviewer_identity_accepts_allowlisted_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(
        get_settings(),
        "approval_reviewer_allowlist",
        ["reviewer-a", "reviewer-b"],
    )
    assert _reviewer_identity("reviewer-b") == "reviewer-b"


def test_reviewer_identity_rejects_unallowlisted_header(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.config import get_settings

    monkeypatch.setattr(
        get_settings(),
        "approval_reviewer_allowlist",
        ["reviewer-a"],
    )
    with pytest.raises(HTTPException) as exc_info:
        _reviewer_identity("caller-controlled-name")

    assert exc_info.value.status_code == 403
