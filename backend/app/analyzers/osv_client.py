from __future__ import annotations

import logging
import math
import time
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed
from threading import Lock
from typing import Any

import httpx
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version

from app.models.repository import Severity

logger = logging.getLogger(__name__)

OSV_BATCH_URL = "https://api.osv.dev/v1/querybatch"
OSV_VULN_URL = "https://api.osv.dev/v1/vulns"
OSV_CACHE_TTL_SECONDS = 900.0
OSV_CACHE_MAX_ENTRIES = 1024
OSV_MAX_ATTEMPTS = 3
_cache: OrderedDict[str, tuple[float, dict[str, Any]]] = OrderedDict()
_cache_lock = Lock()
last_query_status = "not_checked"
_ORIGINAL_HTTPX_GET = httpx.get
_ORIGINAL_HTTPX_POST = httpx.post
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


def _cvss_v3_base_score(vector: str) -> float | None:
    """Compute FIRST CVSS v3.0 / v3.1 base score deterministically from a vector string."""
    parts = vector.strip().split("/")
    if len(parts) < 8 or not parts[0].startswith(("CVSS:3.0", "CVSS:3.1")):
        return None
    metrics: dict[str, str] = {}
    for token in parts[1:]:
        if ":" not in token:
            continue
        k, v = token.split(":", 1)
        metrics[k] = v

    av = {"N": 0.85, "A": 0.62, "L": 0.55, "P": 0.2}.get(metrics.get("AV", ""))
    ac = {"L": 0.77, "H": 0.44}.get(metrics.get("AC", ""))
    scope = metrics.get("S", "")
    pr_table = (
        {"N": 0.85, "L": 0.68, "H": 0.50}
        if scope == "C"
        else {"N": 0.85, "L": 0.62, "H": 0.27}
        if scope == "U"
        else {}
    )
    pr = pr_table.get(metrics.get("PR", ""))
    ui = {"N": 0.85, "R": 0.62}.get(metrics.get("UI", ""))
    cia = {"N": 0.0, "L": 0.22, "H": 0.56}
    conf = cia.get(metrics.get("C", ""))
    integ = cia.get(metrics.get("I", ""))
    avail = cia.get(metrics.get("A", ""))
    if None in (av, ac, pr, ui, conf, integ, avail):
        return None

    assert av is not None and ac is not None and pr is not None and ui is not None
    assert conf is not None and integ is not None and avail is not None
    isc_base = 1.0 - ((1.0 - conf) * (1.0 - integ) * (1.0 - avail))
    if scope == "C":
        impact = 7.52 * (isc_base - 0.029) - 3.25 * ((isc_base - 0.02) ** 15)
    else:
        impact = 6.42 * isc_base
    if impact <= 0:
        return 0.0
    exploitability = 8.22 * av * ac * pr * ui
    raw_score = min(1.08 * (impact + exploitability), 10.0) if scope == "C" else min(impact + exploitability, 10.0)
    return math.ceil(round(raw_score * 100000) / 10000) / 10.0


def _map_severity(vuln_payload: dict[str, Any]) -> tuple[Severity, float | None]:
    score_val: float | None = None
    db_specific = vuln_payload.get("database_specific", {})
    sev_str = str(db_specific.get("severity", "")).upper()

    for sev in vuln_payload.get("severity", []):
        if sev.get("type") in {"CVSS_V3", "CVSS_V31", "CVSS_V30"}:
            raw = str(sev.get("score", "")).strip()
            try:
                score_val = float(raw)
            except ValueError:
                parsed_vec = _cvss_v3_base_score(raw)
                if parsed_vec is not None:
                    score_val = parsed_vec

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
        events = r.get("events", [])
        if not isinstance(events, list):
            continue
        intervals: list[tuple[str | None, str | None, bool]] = []
        current_intro: str | None = None
        for ev in events:
            if not isinstance(ev, dict):
                continue
            if "introduced" in ev:
                if current_intro is not None:
                    intervals.append((current_intro, None, False))
                current_intro = str(ev["introduced"])
            elif "fixed" in ev:
                intervals.append((current_intro, str(ev["fixed"]), False))
                current_intro = None
            elif "last_affected" in ev:
                intervals.append((current_intro, str(ev["last_affected"]), True))
                current_intro = None
            elif "limit" in ev:
                intervals.append((current_intro, str(ev["limit"]), False))
                current_intro = None
        if current_intro is not None:
            intervals.append((current_intro, None, False))

        for intro, upper, upper_inclusive in intervals:
            specs: list[str] = []
            if intro and intro != "0":
                specs.append(f">={intro}")
            if upper:
                specs.append(f"<={upper}" if upper_inclusive else f"<{upper}")
            if not specs:
                if intro == "0":
                    return True
                continue
            try:
                if target in SpecifierSet(",".join(specs), prereleases=True):
                    return True
            except InvalidSpecifier:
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
        {"package": {"name": canonicalize_name(name), "ecosystem": "PyPI"}, "version": ver}
        for name, ver in packages
    ]

    global last_query_status
    batch_data: list[dict[str, Any]] | None = None
    last_error = "OSV request failed"
    use_patched_post = httpx.post is not _ORIGINAL_HTTPX_POST
    client = None if use_patched_post else _get_http_client()
    for attempt in range(OSV_MAX_ATTEMPTS):
        try:
            if use_patched_post:
                resp = httpx.post(OSV_BATCH_URL, json={"queries": queries}, timeout=timeout)
            else:
                assert client is not None
                resp = client.post(OSV_BATCH_URL, json={"queries": queries}, timeout=timeout)
            if resp.status_code == 200:
                batch_data = resp.json().get("results", [])
                last_query_status = "available"
                break
            last_error = f"OSV returned HTTP {resp.status_code}"
            if 400 <= resp.status_code < 500 and resp.status_code != 429:
                break
        except Exception as exc:
            last_error = f"OSV request failed ({type(exc).__name__})"
            logger.warning("OSV batch query attempt %s failed: %s", attempt + 1, exc)
        if attempt + 1 < OSV_MAX_ATTEMPTS:
            time.sleep(0.1 * (2**attempt))

    if batch_data is None:
        last_query_status = "unavailable"
        logger.warning("%s", last_error)
        return results

    truncated_stubs = any(len(entry.get("vulns") or []) > 10 for entry in batch_data)
    unique_vuln_ids = list(
        dict.fromkeys(
            str(v_stub["id"])
            for entry in batch_data
            for v_stub in (entry.get("vulns") or [])[:10]
            if isinstance(v_stub, dict) and v_stub.get("id")
        )
    )
    details_by_id: dict[str, dict[str, Any]] = {}
    failed_detail_fetches = 0
    if unique_vuln_ids:
        if len(unique_vuln_ids) > 1 and httpx.get is _ORIGINAL_HTTPX_GET:
            workers = min(8, len(unique_vuln_ids))
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = {
                    pool.submit(_fetch_osv_detail, vid, timeout=timeout): vid
                    for vid in unique_vuln_ids
                }
                for fut in as_completed(futures):
                    vid = futures[fut]
                    try:
                        detail = fut.result()
                        if detail:
                            details_by_id[vid] = detail
                        else:
                            failed_detail_fetches += 1
                    except Exception:
                        failed_detail_fetches += 1
        else:
            for vid in unique_vuln_ids:
                detail = _fetch_osv_detail(vid, timeout=timeout)
                if detail:
                    details_by_id[vid] = detail
                else:
                    failed_detail_fetches += 1

    if failed_detail_fetches > 0 or truncated_stubs:
        last_query_status = "unavailable" if (unique_vuln_ids and not details_by_id) else "partial"

    for (pkg_name, _), entry in zip(packages, batch_data, strict=False):
        norm_pkg = canonicalize_name(pkg_name)
        vulns = entry.get("vulns", [])
        seen_advisories = {item["advisory_id"] for item in results[pkg_name]}
        for v_stub in vulns[:10]:
            vuln_id = v_stub.get("id") if isinstance(v_stub, dict) else None
            if not vuln_id or str(vuln_id) in seen_advisories:
                continue
            detail = details_by_id.get(str(vuln_id))
            if not detail:
                continue
            sev, score = _map_severity(detail)
            affected_ranges: list[dict[str, Any]] = []
            fixed_versions: list[str] = []
            for aff in detail.get("affected", []):
                aff_name = str(aff.get("package", {}).get("name", ""))
                if aff_name and canonicalize_name(aff_name) == norm_pkg:
                    affected_ranges.extend(aff.get("ranges", []))
                    fixed_versions.extend(_extract_fixed_versions(aff))
            seen_advisories.add(str(vuln_id))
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

    use_patched_get = httpx.get is not _ORIGINAL_HTTPX_GET
    client = None if use_patched_get else _get_http_client()
    for attempt in range(OSV_MAX_ATTEMPTS):
        try:
            if use_patched_get:
                resp = httpx.get(f"{OSV_VULN_URL}/{vuln_id}", timeout=timeout)
            else:
                assert client is not None
                resp = client.get(f"{OSV_VULN_URL}/{vuln_id}", timeout=timeout)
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
