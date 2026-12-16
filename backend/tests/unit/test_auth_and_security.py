from __future__ import annotations

from app.analyzers.pypi_client import compute_outdated_status
from app.core.security import (
    generate_session_token,
    hash_password,
    hash_session_token,
    validate_password_strength,
    verify_password,
)


def test_password_hashing_and_verification() -> None:
    raw = "DependencyTimeMachine99!"
    hashed = hash_password(raw)
    assert hashed.startswith("scrypt$")
    assert raw not in hashed
    assert verify_password(raw, hashed) is True
    assert verify_password("WrongPassword99!", hashed) is False


def test_password_strength_validation() -> None:
    for weak in ["short1", "onlyletters", "12345678"]:
        try:
            validate_password_strength(weak)
        except ValueError:
            continue
        raise AssertionError(f"Expected weak password {weak!r} to be rejected")

    validate_password_strength("StrongPass1")


def test_session_token_hashing_is_deterministic_and_nonreversible() -> None:
    token = generate_session_token()
    assert len(token) >= 32
    digest = hash_session_token(token)
    assert len(digest) == 64
    assert digest != token
    assert hash_session_token(token) == digest


def test_compute_outdated_status() -> None:
    latest, outdated = compute_outdated_status("2.31.0", {"latest_version": "2.32.3"})
    assert latest == "2.32.3"
    assert outdated is True

    latest2, outdated2 = compute_outdated_status("2.32.3", {"latest_version": "2.32.3"})
    assert latest2 == "2.32.3"
    assert outdated2 is False
