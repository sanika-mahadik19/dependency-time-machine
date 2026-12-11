from __future__ import annotations

import logging
from typing import Any

import httpx
from packaging.version import InvalidVersion, Version

logger = logging.getLogger(__name__)


def fetch_pypi_package_info(package_name: str, *, timeout: float = 10.0) -> dict[str, Any]:
    """Fetch PyPI JSON metadata for a package, returning safe summary on errors."""
    url = f"https://pypi.org/pypi/{package_name}/json"
    try:
        resp = httpx.get(url, timeout=timeout, follow_redirects=True)
        if resp.status_code != 200:
            return {"error": f"PyPI returned HTTP {resp.status_code}"}
        data = resp.json()
        info = data.get("info", {})
        releases = list(data.get("releases", {}).keys())
        sorted_versions = _sort_versions_desc(releases)
        return {
            "latest_version": info.get("version"),
            "summary": (info.get("summary") or "")[:300],
            "license": info.get("license") or "",
            "requires_python": info.get("requires_python") or "",
            "available_versions": sorted_versions[:30],
        }
    except Exception as exc:
        logger.warning("PyPI metadata fetch failed for %s: %s", package_name, exc)
        return {"error": str(exc)}


def _sort_versions_desc(versions: list[str]) -> list[str]:
    parsed: list[tuple[Version, str]] = []
    for raw in versions:
        try:
            v = Version(raw)
            if not v.is_prerelease and not v.is_devrelease:
                parsed.append((v, raw))
        except InvalidVersion:
            continue
    parsed.sort(key=lambda item: item[0], reverse=True)
    return [raw for _, raw in parsed]
