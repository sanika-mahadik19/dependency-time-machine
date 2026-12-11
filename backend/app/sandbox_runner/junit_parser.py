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
    cases: list[TestCaseOutcome] = field(default_factory=list)


@dataclass
class TestSuiteDiff:
    newly_failing: list[TestCaseOutcome] = field(default_factory=list)
    newly_passing: list[TestCaseOutcome] = field(default_factory=list)
    preexisting_failures: list[TestCaseOutcome] = field(default_factory=list)
    still_passing_count: int = 0
    unexecuted_tests: list[str] = field(default_factory=list)


def parse_junit_xml(junit_path: Path) -> ParsedJUnitResult:
    """Parse pytest JUnit XML output into structured per-testcase outcomes."""
    if not junit_path.is_file():
        return ParsedJUnitResult()

    tree = ET.parse(junit_path)
    root = tree.getroot()
    result = ParsedJUnitResult()

    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        nodeid = f"{classname}::{name}" if classname else name
        duration_ms = int(float(tc.attrib.get("time", "0") or 0) * 1000)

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


def diff_test_suites(
    baseline_cases: list[dict],
    upgraded_cases: list[dict],
    all_collected_nodeids: list[str] | None = None,
) -> TestSuiteDiff:
    """Compare baseline and upgraded test case lists and track unexecuted tests."""
    base_map = {c["nodeid"]: c for c in baseline_cases}
    upg_map = {c["nodeid"]: c for c in upgraded_cases}
    diff = TestSuiteDiff()

    for nodeid, upg in upg_map.items():
        upg_status = upg["status"]
        base_status = base_map.get(nodeid, {}).get("status")
        outcome = TestCaseOutcome(
            nodeid=nodeid,
            status=upg_status,
            duration_ms=int(upg.get("duration_ms", 0)),
            error_type=str(upg.get("error_type", "")),
            message=str(upg.get("message", "")),
            traceback=str(upg.get("traceback", "")),
        )
        if upg_status in {"failed", "error"}:
            if base_status in {"failed", "error"}:
                diff.preexisting_failures.append(outcome)
            else:
                diff.newly_failing.append(outcome)
        elif upg_status == "passed":
            if base_status in {"failed", "error"}:
                diff.newly_passing.append(outcome)
            else:
                diff.still_passing_count += 1

    if all_collected_nodeids:
        executed_set = set(upg_map.keys())
        diff.unexecuted_tests = sorted(
            nid for nid in all_collected_nodeids if nid and nid not in executed_set
        )

    return diff
