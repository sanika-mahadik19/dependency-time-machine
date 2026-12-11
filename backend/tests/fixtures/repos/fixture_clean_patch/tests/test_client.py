from __future__ import annotations

from app.client import build_session


def test_session_header() -> None:
    sess = build_session()
    assert sess.headers["User-Agent"] == "fixture-clean-patch/0.1"
