from __future__ import annotations

from typing import Any

import httpx
import pytest

from app.analyzers import pypi_client


@pytest.fixture(autouse=True)
def clear_cache() -> None:
    pypi_client.clear_pypi_cache()


def test_pypi_json_cache_avoids_duplicate_requests(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[str, dict[str, Any]]] = []

    class Response:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {"info": {"name": "sample"}}

    def fake_get(url: str, **kwargs: Any) -> Response:
        calls.append((url, kwargs))
        return Response()

    monkeypatch.setattr(pypi_client.httpx, "get", fake_get)

    first = pypi_client.fetch_pypi_project_metadata("sample-package")
    first["mutated"] = True
    second = pypi_client.fetch_pypi_project_metadata("sample-package")

    assert second == {"info": {"name": "sample"}}
    assert len(calls) == 1
    assert calls[0][1]["timeout"] == pypi_client.PYPI_TIMEOUT_SECONDS
    assert calls[0][1]["follow_redirects"] is False


def test_pypi_json_retries_transient_server_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    statuses = iter([503, 502, 200])
    calls = 0

    class Response:
        def __init__(self, status_code: int) -> None:
            self.status_code = status_code

        def json(self) -> dict[str, Any]:
            return {"releases": {}}

    def fake_get(url: str, **kwargs: Any) -> Response:
        nonlocal calls
        calls += 1
        return Response(next(statuses))

    monkeypatch.setattr(pypi_client.httpx, "get", fake_get)
    monkeypatch.setattr(pypi_client.time, "sleep", lambda _: None)

    assert pypi_client.fetch_pypi_project_metadata("sample") == {"releases": {}}
    assert calls == 3


def test_pypi_json_stops_on_not_found_without_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    calls = 0

    class Response:
        status_code = 404

    def fake_get(url: str, **kwargs: Any) -> Response:
        nonlocal calls
        calls += 1
        return Response()

    monkeypatch.setattr(pypi_client.httpx, "get", fake_get)

    with pytest.raises(pypi_client.PyPIClientError, match="not found"):
        pypi_client.fetch_pypi_project_metadata("missing")

    assert calls == 1


def test_pypi_json_retries_timeout_then_returns_metadata(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls = 0

    class Response:
        status_code = 200

        def json(self) -> dict[str, Any]:
            return {"info": {"name": "sample"}}

    def fake_get(url: str, **kwargs: Any) -> Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise httpx.TimeoutException("timeout")
        return Response()

    monkeypatch.setattr(pypi_client.httpx, "get", fake_get)
    monkeypatch.setattr(pypi_client.time, "sleep", lambda _: None)

    assert pypi_client.fetch_pypi_project_metadata("sample")["info"]["name"] == "sample"
    assert calls == 2
