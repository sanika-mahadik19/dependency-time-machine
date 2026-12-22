from __future__ import annotations

import logging
import time
from collections import OrderedDict
from collections.abc import Iterable
from concurrent.futures import ThreadPoolExecutor, as_completed
from copy import deepcopy
from threading import Lock
from typing import Any
from urllib.parse import quote

import httpx
from packaging.version import InvalidVersion, Version

logger = logging.getLogger(__name__)

PYPI_BASE_URL = "https://pypi.org/pypi"
PYPI_TIMEOUT_SECONDS = 5.0
PYPI_MAX_ATTEMPTS = 3
PYPI_CACHE_TTL_SECONDS = 900.0
PYPI_CACHE_MAX_ENTRIES = 1024
_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_cache_lock = Lock()
_ORIGINAL_HTTPX_GET = httpx.get
_http_client: httpx.Client | None = None
_http_client_lock = Lock()


def _get_http_client() -> httpx.Client:
    global _http_client
    with _http_client_lock:
        if _http_client is None or _http_client.is_closed:
            _http_client = httpx.Client(
                follow_redirects=False,
                headers={"Accept": "application/json"},
                limits=httpx.Limits(max_keepalive_connections=16, max_connections=32),
            )
        return _http_client


class PyPIClientError(RuntimeError):
    """A bounded, user-safe error from the PyPI JSON API."""


def _request_json(url: str, *, timeout: float = PYPI_TIMEOUT_SECONDS) -> dict[str, Any]:
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(url)
        if cached and cached[0] > now:
            _cache.move_to_end(url)
            return deepcopy(cached[1])
        if cached:
            del _cache[url]

    use_monkeypatched_get = httpx.get is not _ORIGINAL_HTTPX_GET
    client = None if use_monkeypatched_get else _get_http_client()
    last_error = "PyPI request failed."
    for attempt in range(PYPI_MAX_ATTEMPTS):
        try:
            if use_monkeypatched_get:
                response = httpx.get(
                    url,
                    timeout=timeout,
                    follow_redirects=False,
                    headers={"Accept": "application/json"},
                )
            else:
                assert client is not None
                response = client.get(url, timeout=timeout)
            if response.status_code == 404:
                raise PyPIClientError("PyPI package or release was not found.")
            if response.status_code == 429 or response.status_code >= 500:
                last_error = f"PyPI returned HTTP {response.status_code}."
            elif response.status_code != 200:
                raise PyPIClientError(f"PyPI returned HTTP {response.status_code}.")
            else:
                payload = response.json()
                if not isinstance(payload, dict):
                    raise PyPIClientError("PyPI returned an invalid JSON response.")
                with _cache_lock:
                    _cache[url] = (time.monotonic() + PYPI_CACHE_TTL_SECONDS, deepcopy(payload))
                    _cache.move_to_end(url)
                    while len(_cache) > PYPI_CACHE_MAX_ENTRIES:
                        _cache.popitem(last=False)
                return payload
        except PyPIClientError:
            raise
        except (httpx.TimeoutException, httpx.TransportError) as exc:
            last_error = f"PyPI request failed ({type(exc).__name__})."
        except ValueError as exc:
            raise PyPIClientError("PyPI returned invalid JSON.") from exc

        if attempt + 1 < PYPI_MAX_ATTEMPTS:
            time.sleep(0.1 * (2**attempt))

    raise PyPIClientError(last_error)


def clear_pypi_cache() -> None:
    """Clear the process-local metadata cache, primarily for isolated tests."""
    with _cache_lock:
        _cache.clear()


def _is_project_cached(package_name: str) -> bool:
    url = f"{PYPI_BASE_URL}/{quote(package_name, safe='')}/json"
    now = time.monotonic()
    with _cache_lock:
        cached = _cache.get(url)
        return bool(cached and cached[0] > now)


def warm_pypi_project_metadata(
    package_names: Iterable[str],
    *,
    timeout: float = PYPI_TIMEOUT_SECONDS,
    max_workers: int = 8,
) -> None:
    """Concurrently warm process-local PyPI project JSON cache for independent packages."""
    unique = [pkg for pkg in dict.fromkeys(p.strip() for p in package_names if p and p.strip()) if not _is_project_cached(pkg)]
    if len(unique) <= 1 or httpx.get is not _ORIGINAL_HTTPX_GET:
        return

    workers = max(1, min(max_workers, len(unique)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = {
            pool.submit(fetch_pypi_project_metadata, pkg, timeout=timeout): pkg
            for pkg in unique
        }
        for fut in as_completed(futures):
            try:
                fut.result()
            except PyPIClientError:
                # Errors will still be surfaced deterministically during resolution if needed.
                pass


def fetch_pypi_project_metadata(
    package_name: str,
    *,
    timeout: float = PYPI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    package = quote(package_name, safe="")
    return _request_json(f"{PYPI_BASE_URL}/{package}/json", timeout=timeout)


def fetch_pypi_release_metadata(
    package_name: str,
    version: str,
    *,
    timeout: float = PYPI_TIMEOUT_SECONDS,
) -> dict[str, Any]:
    package = quote(package_name, safe="")
    release = quote(version, safe="")
    return _request_json(f"{PYPI_BASE_URL}/{package}/{release}/json", timeout=timeout)


def fetch_pypi_package_info(package_name: str, *, timeout: float = PYPI_TIMEOUT_SECONDS) -> dict[str, Any]:
    """Fetch cached summary metadata without downloading or executing package artifacts."""
    package = quote(package_name, safe="")
    try:
        data = _request_json(f"{PYPI_BASE_URL}/{package}/json", timeout=timeout)
        info = data.get("info", {})
        releases = list(data.get("releases", {}).keys())
        return {
            "latest_version": info.get("version"),
            "summary": (info.get("summary") or "")[:300],
            "license": info.get("license") or "",
            "requires_python": info.get("requires_python") or "",
            "available_versions": _sort_versions_desc(releases)[:30],
        }
    except PyPIClientError as exc:
        logger.warning("PyPI metadata fetch failed for %s: %s", package_name, exc)
        return {"error": str(exc)}


def _sort_versions_desc(versions: list[str]) -> list[str]:
    parsed: list[tuple[Version, str]] = []
    for raw in versions:
        try:
            version = Version(raw)
            if not version.is_prerelease and not version.is_devrelease:
                parsed.append((version, raw))
        except InvalidVersion:
            continue
    parsed.sort(key=lambda item: item[0], reverse=True)
    return [raw for _, raw in parsed]


def compute_outdated_status(
    resolved_version: str | None,
    pypi_metadata: dict[str, Any] | None,
) -> tuple[str | None, bool]:
    """Return `(latest_version, is_outdated)` by safely comparing PEP 440 versions."""
    latest = (pypi_metadata or {}).get("latest_version")
    if not latest or not resolved_version:
        return (str(latest) if latest else None, False)
    try:
        return (str(latest), Version(str(latest)) > Version(str(resolved_version)))
    except InvalidVersion:
        return (str(latest), False)
