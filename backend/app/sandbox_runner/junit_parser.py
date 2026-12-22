from __future__ import annotations

import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class TestCaseOutcome:
    nodeid: str
    status: str  # passed | failed | error | skipped
    duration_ms: int = 0
    error_type: str = ""
    message: str = ""
    traceback: str = ""


@dataclass
class ParsedJUnitResult:
    total: int = 0
    passed: int = 0
    failed: int = 0
    errors: int = 0
    skipped: int = 0
    deselected: int = 0
    malformed: bool = False
    parse_error: str = ""
    cases: list[TestCaseOutcome] = field(default_factory=list)


@dataclass
class TestSuiteDiff:
    newly_failing: list[TestCaseOutcome] = field(default_factory=list)
    newly_errored: list[TestCaseOutcome] = field(default_factory=list)
    newly_passing: list[TestCaseOutcome] = field(default_factory=list)
    preexisting_failures: list[TestCaseOutcome] = field(default_factory=list)
    preexisting_errors: list[TestCaseOutcome] = field(default_factory=list)
    fixed_failures: list[TestCaseOutcome] = field(default_factory=list)
    fixed_errors: list[TestCaseOutcome] = field(default_factory=list)
    still_passing_count: int = 0
    skipped_count: int = 0
    unexecuted_tests: list[str] = field(default_factory=list)
    uncomparable_tests: list[str] = field(default_factory=list)
    collection_changed: bool = False
    comparison_status: str = "comparable"  # comparable | incomplete | unavailable
    comparison_note: str = ""


def classify_failure_root_cause(
    error_type: str,
    message: str,
    traceback: str,
    status: str = "error",
) -> tuple[str, str]:
    """Classify a test error/failure into a coarse root-cause category + normalized signature."""
    combined = f"{error_type}\n{message}\n{traceback}".lower()
    if "recursive dependency involving fixture" in combined:
        fixture = ""
        for line in (message + "\n" + traceback).splitlines():
            if "recursive dependency involving fixture" in line.lower():
                fixture = line.strip()
                break
        return "fixture_error", fixture or "Recursive pytest fixture dependency (missing plugin/conftest fixture)"
    if "fixture" in combined and ("not found" in combined or "lookup" in combined):
        return "fixture_error", (message or "Missing pytest fixture").splitlines()[0][:140]
    if "modulenotfounderror" in combined or "importerror" in combined or "no module named" in combined:
        return "import_error", (message or traceback.splitlines()[-1] if traceback else "ImportError")[:140]
    if any(tok in combined for tok in ("proxyerror", "http_proxy", "https_proxy", "tunnel connection failed")):
        return "proxy_error", (message or "Proxy configuration error during test")[:140]
    if any(tok in combined for tok in ("network is unreachable", "temporary failure in name resolution", "name or service not known", "gaierror", "connecttimeouterror")):
        return "network_blocked", "External network call blocked by isolated sandbox (--network=none)"
    if any(tok in combined for tok in ("httpbin", "address already in use", "connectionrefusederror")):
        return "test_server_error", (message or "Local test server / fixture setup error")[:140]
    if "timeout" in combined or "timed out" in combined:
        return "timeout", "Execution timed out"
    if status == "error":
        return "collection_or_setup_error", (message or error_type or "Setup error").splitlines()[0][:140]
    return "assertion_failure", (message or error_type or "Test failure").splitlines()[0][:140]


def group_error_categories(cases: list[TestCaseOutcome] | list[dict]) -> list[dict]:
    """Group individual failing/errored test cases by shared root cause instead of treating all identically."""
    groups: dict[tuple[str, str], dict] = {}
    for raw in cases:
        status = raw.status if isinstance(raw, TestCaseOutcome) else str(raw.get("status", ""))
        if status not in {"failed", "error"}:
            continue
        nodeid = raw.nodeid if isinstance(raw, TestCaseOutcome) else str(raw.get("nodeid", ""))
        err_type = raw.error_type if isinstance(raw, TestCaseOutcome) else str(raw.get("error_type", ""))
        msg = raw.message if isinstance(raw, TestCaseOutcome) else str(raw.get("message", ""))
        tb = raw.traceback if isinstance(raw, TestCaseOutcome) else str(raw.get("traceback", ""))
        cat, sig = classify_failure_root_cause(err_type, msg, tb, status=status)
        key = (cat, sig)
        if key not in groups:
            groups[key] = {
                "category": cat,
                "signature": sig,
                "status": status,
                "count": 0,
                "sample_nodeids": [],
                "sample_traceback": tb[:1800],
            }
        groups[key]["count"] += 1
        if len(groups[key]["sample_nodeids"]) < 5 and nodeid:
            groups[key]["sample_nodeids"].append(nodeid)
    return sorted(groups.values(), key=lambda g: g["count"], reverse=True)


def parse_junit_xml(junit_path: Path) -> ParsedJUnitResult:
    """Parse pytest JUnit XML output into structured per-testcase outcomes."""
    if not junit_path.is_file():
        return ParsedJUnitResult()

    try:
        tree = ET.parse(junit_path)
    except ET.ParseError as exc:
        return ParsedJUnitResult(malformed=True, parse_error=f"Malformed JUnit XML: {exc}")
    root = tree.getroot()
    result = ParsedJUnitResult()

    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        nodeid = f"{classname}::{name}" if classname else name
        try:
            duration_ms = int(float(tc.attrib.get("time", "0") or 0) * 1000)
        except ValueError:
            duration_ms = 0

        failure_el = tc.find("failure")
        error_el = tc.find("error")
        skipped_el = tc.find("skipped")

        if failure_el is not None:
            result.failed += 1
            result.cases.append(
                TestCaseOutcome(
                    nodeid=nodeid,
                    status="failed",
                    duration_ms=duration_ms,
                    error_type=failure_el.attrib.get("type", "AssertionError"),
                    message=failure_el.attrib.get("message", "")[:500],
                    traceback=(failure_el.text or "")[:2500],
                )
            )
        elif error_el is not None:
            result.errors += 1
            result.cases.append(
                TestCaseOutcome(
                    nodeid=nodeid,
                    status="error",
                    duration_ms=duration_ms,
                    error_type=error_el.attrib.get("type", "Error"),
                    message=error_el.attrib.get("message", "")[:500],
                    traceback=(error_el.text or "")[:2500],
                )
            )
        elif skipped_el is not None:
            result.skipped += 1
            result.cases.append(
                TestCaseOutcome(nodeid=nodeid, status="skipped", duration_ms=duration_ms)
            )
        else:
            result.passed += 1
            result.cases.append(
                TestCaseOutcome(nodeid=nodeid, status="passed", duration_ms=duration_ms)
            )
        result.total += 1

    return result


def _canonical_nodeid_for_match(nodeid: str) -> str:
    """Normalize pytest collect-only nodeids and JUnit classname::name nodeids into one key."""
    if "::" in nodeid:
        file_or_cls, rest = nodeid.split("::", 1)
        cleaned_file = file_or_cls.replace("\\", "/").removesuffix(".py").replace("/", ".")
        return f"{cleaned_file}.{rest.replace('::', '.')}"
    return nodeid.replace("\\", "/").replace("/", ".")


def diff_test_suites(
    baseline_cases: list[dict],
    upgraded_cases: list[dict],
    all_collected_nodeids: list[str] | None = None,
    *,
    baseline_ran: bool = True,
    upgraded_ran: bool = True,
) -> TestSuiteDiff:
    """Compare baseline and upgraded test case lists with strict error/failure/completeness separation."""
    base_map = {_canonical_nodeid_for_match(c["nodeid"]): c for c in baseline_cases if c.get("nodeid")}
    upg_map = {_canonical_nodeid_for_match(c["nodeid"]): c for c in upgraded_cases if c.get("nodeid")}
    diff = TestSuiteDiff()

    for norm_id, upg in upg_map.items():
        upg_status = upg["status"]
        base_entry = base_map.get(norm_id)
        base_status = base_entry.get("status") if base_entry else None
        outcome = TestCaseOutcome(
            nodeid=str(upg["nodeid"]),
            status=upg_status,
            duration_ms=int(upg.get("duration_ms", 0)),
            error_type=str(upg.get("error_type", "")),
            message=str(upg.get("message", "")),
            traceback=str(upg.get("traceback", "")),
        )
        if base_entry is None and baseline_cases:
            diff.uncomparable_tests.append(outcome.nodeid)
            diff.collection_changed = True
        if upg_status == "failed":
            if base_status == "failed":
                diff.preexisting_failures.append(outcome)
            elif base_status == "error":
                diff.newly_failing.append(outcome)
            else:
                diff.newly_failing.append(outcome)
        elif upg_status == "error":
            if base_status == "error":
                diff.preexisting_errors.append(outcome)
            else:
                diff.newly_errored.append(outcome)
        elif upg_status == "passed":
            if base_status == "failed":
                diff.fixed_failures.append(outcome)
                diff.newly_passing.append(outcome)
            elif base_status == "error":
                diff.fixed_errors.append(outcome)
                diff.newly_passing.append(outcome)
            else:
                diff.still_passing_count += 1
        elif upg_status == "skipped":
            diff.skipped_count += 1

    if baseline_cases:
        missing_from_upgraded = [
            str(c["nodeid"]) for nid, c in base_map.items() if nid not in upg_map and c.get("nodeid")
        ]
        if missing_from_upgraded:
            diff.uncomparable_tests.extend(missing_from_upgraded)
            diff.collection_changed = True

    if all_collected_nodeids:
        executed_canonical = set(upg_map.keys())
        diff.unexecuted_tests = sorted(
            nid
            for nid in all_collected_nodeids
            if nid and _canonical_nodeid_for_match(nid) not in executed_canonical
        )

    if not baseline_ran or not upgraded_ran or not upgraded_cases or (baseline_cases and not upg_map):
        diff.comparison_status = "unavailable"
        diff.comparison_note = (
            "Comparison incomplete — test execution results could not be reliably compared."
        )
    elif diff.unexecuted_tests or diff.collection_changed:
        diff.comparison_status = "incomplete"
        diff.comparison_note = (
            "Comparison incomplete — baseline and upgraded runs did not execute the exact same set of tests."
        )
    elif diff.preexisting_errors and not diff.newly_failing and not diff.newly_errored:
        diff.comparison_status = "incomplete"
        diff.comparison_note = (
            f"Both runs encountered the same {len(diff.preexisting_errors)} pre-existing test setup error(s). "
            "No new failures were detected among comparable executed tests. Upgrade safety is not fully verified."
        )
    else:
        diff.comparison_status = "comparable"
        diff.comparison_note = "Baseline and upgraded test suites executed over comparable test cases."

    return diff
