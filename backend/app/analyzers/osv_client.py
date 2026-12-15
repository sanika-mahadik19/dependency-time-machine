from __future__ import annotations

import logging
import time
from collections import OrderedDict
from threading import Lock
from typing import Any

import httpx
from packaging.specifiers import SpecifierSet
from packaging.version import InvalidVersion, Version

from app.models.repository import Severity

logger = logging.getLogger(__name__)

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns"
OSV_CACHE_TTL_SECONDS = 300.0
OSV_CACHE_MAX_ENTRIES = 512
OSV_MAX_ATTEMPTS = 3
_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_cache_lock = Lock()
last_query_status = "not_checked"


def _map_severity(vuln_payload: dict[str, Any]) -> tuple[Severity, float | None]:
    score_val: float | None = None
    db_specific = vuln_payload.get("database_specific", {})
    sev_str = str(db_specific.get("severity", "")).upper()

    for sev in vuln_payload.get("severity", []):
        if sev.get("type") == "CVSS_V3":
            # Keep raw numeric score if embedded, otherwise fallback to database_specific
            raw = str(sev.get("score", ""))
            try:
                score_val = float(raw)
            except ValueError:
                pass

    if score_val is not None:
        if score_val >= 9.0:
            return Severity.CRITICAL, score_val
        if score_val >= 7.0:
            return Severity.HIGH, score_val
        if score_val >= 4.0:
            return Severity.MEDIUM, score_val
        return Severity.LOW, score_val

    mapping = {
        "CRITICAL": Severity.CRITICAL,
        "HIGH": Severity.HIGH,
        "MODERATE": Severity.MEDIUM,
        "MEDIUM": Severity.MEDIUM,
        "LOW": Severity.LOW,
    }
    return mapping.get(sev_str, Severity.MEDIUM), None


def _extract_fixed_versions(affected_entry: dict[str, Any]) -> list[str]:
    fixed: list[str] = []
    for r in affected_entry.get("ranges", []):
        for ev in r.get("events", []):
            if "fixed" in ev:
                fixed.append(str(ev["fixed"]))
    return sorted(set(fixed))


def version_in_osv_ranges(version_str: str | None, affected_ranges: list[dict[str, Any]]) -> bool:
    """Check whether a resolved version falls within OSV affected range events."""
    if not version_str:
        return False
    try:
        target = Version(version_str)
    except InvalidVersion:
        return False

    for r in affected_ranges:
        if r.get("type") != "ECOSYSTEM":
            continue
        introduced: str | None = None
        fixed: str | None = None
        for ev in r.get("events", []):
            if "introduced" in ev:
                introduced = str(ev["introduced"])
            if "fixed" in ev:
                fixed = str(ev["fixed"])
        specs: list[str] = []
        if introduced and introduced != "0":
            specs.append(f">={introduced}")
        if fixed:
            specs.append(f"<{fixed}")
        if specs:
            try:
                if target in SpecifierSet(",".join(specs)):
                    return True
            except Exception:
                continue
    return False


def query_osv_batch(
    packages: list[tuple[str, str]],
    *,
    timeout: float = 15.0,
) -> dict[str, list[dict[str, Any]]]:
    """Query OSV.dev batch API for `(package_name, version)` pairs.

    Returns `{package_name: [normalized_vuln_dict, ...]}` and degrades cleanly offline.
    """
    if not packages:
        return {}

    results: dict[str, list[dict[str, Any]]] = {name: [] for name, _ in packages}
    queries = [
        {"package": {"name": name, "ecosystem": "PyPI"}, "version": ver}
        for name, ver in packages
    ]

    global last_query_status
    batch_data: list[dict[str, Any]] | None = None
    last_error = "OSV request failed"
    for attempt in range(OSV_MAX_ATTEMPTS):
        try:
            resp = httpx.post(OSV_BATCH_URL, json={"queries": queries}, timeout=timeout)
            if resp.status_code == 200:
                batch_data = resp.json().get("results", [])
                last_query_status = "available"
                break
            last_error = f"OSV returned HTTP {resp.status_code}"
        except Exception as exc:
            last_error = f"OSV request failed ({type(exc).__name__})"
            logger.warning("OSV batch query attempt %s failed: %s", attempt + 1, exc)
        if attempt + 1 < OSV_MAX_ATTEMPTS:
            time.sleep(0.1 * (2**attempt))

    if batch_data is None:
        last_query_status = "unavailable"
        logger.warning("%s", last_error)
        return results

    for (pkg_name, _), entry in zip(packages, batch_data, strict=False):
        vulns = entry.get("vulns", [])
        for v_stub in vulns[:10]:
            vuln_id = v_stub.get("id")
            if not vuln_id:
                continue
            detail = _fetch_osv_detail(vuln_id, timeout=timeout)
            if not detail:
                continue
            sev, score = _map_severity(detail)
            affected_ranges: list[dict[str, Any]] = []
            fixed_versions: list[str] = []
            for aff in detail.get("affected", []):
                if aff.get("package", {}).get("name", "").lower() == pkg_name.lower():
                    affected_ranges.extend(aff.get("ranges", []))
                    fixed_versions.extend(_extract_fixed_versions(aff))
            results[pkg_name].append(
                {
                    "advisory_id": vuln_id,
                    "aliases": detail.get("aliases", []),
                    "severity": sev,
                    "cvss_score": score,
                    "affected_ranges": affected_ranges,
                    "fixed_versions": sorted(set(fixed_versions)),
                    "summary": (detail.get("summary") or detail.get("details") or "")[:600],
                }
            )
    return results


def _fetch_osv_detail(vuln_id: str, *, timeout: float = 10.0) -> dict[str, Any] | None:
    now = time.monotonic()
    cache_key = f"detail:{vuln_id}"
    with _cache_lock:
        cached = _cache.get(cache_key)
        if cached and cached[0] > now:
            _cache.move_to_end(cache_key)
            return cached[1]
        if cached:
            del _cache[cache_key]

    for attempt in range(OSV_MAX_ATTEMPTS):
        try:
            resp = httpx.get(f"{OSV_VULN_URL}/{vuln_id}", timeout=timeout)
            if resp.status_code == 200:
                payload = resp.json()
                if isinstance(payload, dict):
                    with _cache_lock:
                        _cache[cache_key] = (
                            time.monotonic() + OSV_CACHE_TTL_SECONDS,
                            payload,
                        )
                        _cache.move_to_end(cache_key)
                        while len(_cache) > OSV_CACHE_MAX_ENTRIES:
                            _cache.popitem(last=False)
                    return payload
                return None
        except Exception as exc:
            logger.warning(
                "Failed fetching OSV detail %s (attempt %s): %s",
                vuln_id,
                attempt + 1,
                exc,
            )
        if attempt + 1 < OSV_MAX_ATTEMPTS:
            time.sleep(0.1 * (2**attempt))
    return None
