from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

from packaging.version import InvalidVersion, Version

RiskLevelStr = Literal["low", "medium", "high", "critical"]


@dataclass(frozen=True)
class StaticRiskInput:
    """Deterministic inputs for pre-upgrade static risk evaluation."""

    package_upgrades: list[tuple[str, str | None, str | None]]  # (name, from_ver, to_ver)
    removed_api_files: list[str] = field(default_factory=list)
    signature_or_deprecated_files: list[str] = field(default_factory=list)
    upstream_packages_count: int = 0
    direct_dependents_count: int = 0
    resolution_conflict: bool = False
    transitive_churn_count: int = 0
    target_high_or_crit_vulns: int = 0
    target_medium_vulns: int = 0
    resolved_vulns_count: int = 0
    historical_major_failure: bool = False


@dataclass(frozen=True)
class StaticRiskResult:
    level: RiskLevelStr
    score: int
    reasons: list[dict]


def _score_to_level(score: int) -> RiskLevelStr:
    if score >= 65:
        return "critical"
    if score >= 35:
        return "high"
    if score >= 15:
        return "medium"
    return "low"


def evaluate_static_risk(inputs: StaticRiskInput) -> StaticRiskResult:
    """Evaluate pre-upgrade static risk using transparent rules R01-R11 (06-risk-engine-spec.md)."""
    reasons: list[dict] = []
    score = 0

    # R01 / R02 / R03: Version change magnitude (take highest bump across target packages)
    max_bump_pts = 0
    bump_rule = "R03_PATCH_OR_NONSEMVER"
    bump_summary = "No SemVer bump detected"
    for pkg, from_v, to_v in inputs.package_upgrades:
        if not from_v or not to_v:
            if max_bump_pts < 5:
                max_bump_pts = 5
                bump_summary = f"{pkg}: missing resolved version ({from_v} -> {to_v})"
            continue
        try:
            fv, tv = Version(from_v), Version(to_v)
            if tv.major > fv.major:
                if max_bump_pts < 25:
                    max_bump_pts = 25
                    bump_rule = "R01_MAJOR_BUMP"
                    bump_summary = f"{pkg}: major bump {from_v} -> {to_v}"
            elif tv.major == fv.major and tv.minor > fv.minor:
                if max_bump_pts < 10:
                    max_bump_pts = 10
                    bump_rule = "R02_MINOR_BUMP"
                    bump_summary = f"{pkg}: minor bump {from_v} -> {to_v}"
            elif tv != fv:
                if max_bump_pts < 2:
                    max_bump_pts = 2
                    bump_rule = "R03_PATCH_OR_NONSEMVER"
                    bump_summary = f"{pkg}: patch bump {from_v} -> {to_v}"
        except InvalidVersion:
            if max_bump_pts < 5:
                max_bump_pts = 5
                bump_rule = "R03_PATCH_OR_NONSEMVER"
                bump_summary = f"{pkg}: non-SemVer version transition {from_v} -> {to_v}"

    if max_bump_pts > 0:
        score += max_bump_pts
        reasons.append(
            {
                "rule_id": bump_rule,
                "signal_name": "Version Bump Magnitude",
                "points": max_bump_pts,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": bump_summary,
            }
        )

    # R04: Removed / renamed API usages
    distinct_removed = sorted(set(inputs.removed_api_files))
    if distinct_removed:
        pts = min(len(distinct_removed) * 15, 35)
        score += pts
        reasons.append(
            {
                "rule_id": "R04_DIRECT_API_REMOVED",
                "signal_name": "Removed/Renamed API Usage",
                "points": pts,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"Removed or renamed API symbols referenced in {len(distinct_removed)} file(s): {', '.join(distinct_removed[:5])}",
            }
        )

    # R05: Signature-changed / deprecated API usages
    distinct_sig = sorted(set(inputs.signature_or_deprecated_files))
    if distinct_sig:
        pts = min(len(distinct_sig) * 8, 20)
        score += pts
        reasons.append(
            {
                "rule_id": "R05_DIRECT_API_SIG",
                "signal_name": "Deprecated/Changed API Usage",
                "points": pts,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"Deprecated or signature-changed symbols referenced in {len(distinct_sig)} file(s): {', '.join(distinct_sig[:5])}",
            }
        )

    # R06: Transitive blast radius
    if inputs.upstream_packages_count >= 5 or inputs.direct_dependents_count >= 3:
        score += 12
        reasons.append(
            {
                "rule_id": "R06_TRANSITIVE_BLAST",
                "signal_name": "Graph Blast Radius",
                "points": 12,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"High upstream reachability ({inputs.upstream_packages_count} upstream packages, {inputs.direct_dependents_count} direct dependents)",
            }
        )
    elif inputs.upstream_packages_count >= 2:
        score += 6
        reasons.append(
            {
                "rule_id": "R06_TRANSITIVE_BLAST",
                "signal_name": "Graph Blast Radius",
                "points": 6,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"Moderate upstream reachability ({inputs.upstream_packages_count} upstream packages)",
            }
        )

    # R07: Dependency resolution conflict
    if inputs.resolution_conflict:
        score += 30
        reasons.append(
            {
                "rule_id": "R07_RES_CONFLICT",
                "signal_name": "Dependency Resolution Conflict",
                "points": 30,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": "pip dry-run resolution reported incompatible dependency constraints",
            }
        )

    # R08: Transitive churn
    if inputs.transitive_churn_count >= 10:
        score += 10
        reasons.append(
            {
                "rule_id": "R08_TRANSITIVE_CHURN",
                "signal_name": "Transitive Package Churn",
                "points": 10,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"{inputs.transitive_churn_count} transitive packages affected",
            }
        )
    elif inputs.transitive_churn_count >= 4:
        score += 5
        reasons.append(
            {
                "rule_id": "R08_TRANSITIVE_CHURN",
                "signal_name": "Transitive Package Churn",
                "points": 5,
                "evidence_type": "static",
                "evidence_refs": [],
                "summary": f"{inputs.transitive_churn_count} transitive packages affected",
            }
        )

    # R09: Target OSV advisories
    if inputs.target_high_or_crit_vulns > 0:
        score += 20
        reasons.append(
            {
                "rule_id": "R09_VULN_TARGET",
                "signal_name": "Unresolved High/Critical OSV Advisory",
                "points": 20,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": f"{inputs.target_high_or_crit_vulns} high/critical OSV advisory affects target version",
            }
        )
    elif inputs.target_medium_vulns > 0:
        score += 10
        reasons.append(
            {
                "rule_id": "R09_VULN_TARGET",
                "signal_name": "Unresolved Medium OSV Advisory",
                "points": 10,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": f"{inputs.target_medium_vulns} medium OSV advisory affects target version",
            }
        )

    # R10: Historical failure
    if inputs.historical_major_failure:
        score += 10
        reasons.append(
            {
                "rule_id": "R10_HISTORICAL_FAIL",
                "signal_name": "Historical Upgrade Failure",
                "points": 10,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": "Prior simulation for this repository/package major version failed in sandbox",
            }
        )

    # R11: Informational advisory mitigation
    if inputs.resolved_vulns_count > 0:
        reasons.append(
            {
                "rule_id": "R11_VULN_RESOLVED",
                "signal_name": "Vulnerability Mitigation",
                "points": 0,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": f"Target upgrade resolves {inputs.resolved_vulns_count} known OSV advisory(s)",
            }
        )

    return StaticRiskResult(level=_score_to_level(score), score=score, reasons=reasons)


def evaluate_observed_risk(
    *,
    install_exit_code: int,
    test_error_count: int,
    newly_failing_count: int,
    unexecuted_tests_count: int,
    unresolved_high_crit_vulns: int,
    baseline_error_count: int = 0,
    newly_errored_count: int | None = None,
    comparison_status: str = "comparable",
    discovery_status: str = "discovered",
    timeout_occurred: bool = False,
    vulnerability_scan_status: str = "available",
) -> tuple[RiskLevelStr, list[dict]]:
    """Evaluate post-simulation observed risk strictly from sandbox TestRun outcomes."""
    effective_new_errors = (
        newly_errored_count
        if newly_errored_count is not None
        else max(0, test_error_count - baseline_error_count)
    )
    if (
        install_exit_code != 0
        or timeout_occurred
        or discovery_status == "collection_failed"
        or effective_new_errors > 0
        or (newly_failing_count >= 1 and test_error_count > 0 and baseline_error_count == 0)
    ):
        return (
            "critical",
            [
                {
                    "rule_id": "OBS_INSTALL_OR_COLLECT_FAIL",
                    "signal_name": "Install, Timeout, or New Setup Failure",
                    "points": 0,
                    "evidence_type": "observed",
                    "evidence_refs": [],
                    "summary": (
                        f"Install exit_code={install_exit_code}, "
                        f"timeout={timeout_occurred}, discovery={discovery_status}, "
                        f"new_errors={effective_new_errors}, newly_failing={newly_failing_count}"
                    ),
                }
            ],
        )

    if newly_failing_count >= 1:
        return (
            "high",
            [
                {
                    "rule_id": "OBS_NEW_TEST_FAILURES",
                    "signal_name": "Newly Failing Tests",
                    "points": 0,
                    "evidence_type": "observed",
                    "evidence_refs": [],
                    "summary": f"{newly_failing_count} test(s) passed in baseline but failed after upgrade",
                }
            ],
        )

    if (
        test_error_count > 0
        and baseline_error_count > 0
        and effective_new_errors == 0
    ):
        return (
            "medium",
            [
                {
                    "rule_id": "OBS_PREEXISTING_SETUP_ERRORS",
                    "signal_name": "Pre-Existing Test Setup Errors",
                    "points": 0,
                    "evidence_type": "observed",
                    "evidence_refs": [],
                    "summary": (
                        f"Both runs encountered the same pre-existing test setup errors ({test_error_count}). "
                        "No new failures were detected among comparable executed tests. "
                        "Upgrade safety is not fully verified."
                    ),
                }
            ],
        )

    if (
        unexecuted_tests_count > 0
        or unresolved_high_crit_vulns > 0
        or comparison_status != "comparable"
        or discovery_status == "empty_test_suite"
        or vulnerability_scan_status != "available"
    ):
        return (
            "medium",
            [
                {
                    "rule_id": "OBS_PARTIAL_COVERAGE_OR_VULN",
                    "signal_name": "Partial Coverage or Unresolved High/Crit Vulnerability",
                    "points": 0,
                    "evidence_type": "observed",
                    "evidence_refs": [],
                    "summary": (
                        f"0 newly failing tests, but comparison={comparison_status}, "
                        f"discovery={discovery_status}, {unexecuted_tests_count} unexecuted tests, "
                        f"{unresolved_high_crit_vulns} unresolved high/critical OSV advisories, "
                        f"and target OSV scan status={vulnerability_scan_status}"
                    ),
                }
            ],
        )

    return (
        "low",
        [
            {
                "rule_id": "OBS_FULL_SUITE_PASS",
                "signal_name": "Full Suite Passed",
                "points": 0,
                "evidence_type": "observed",
                "evidence_refs": [],
                "summary": "Install succeeded and full test suite passed with zero newly failing tests",
            }
        ],
    )
