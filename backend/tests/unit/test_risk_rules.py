from __future__ import annotations

from types import SimpleNamespace

from app.risk.rules import StaticRiskInput, evaluate_observed_risk, evaluate_static_risk
from app.services.scenario_service import _has_historical_major_failure


def test_worked_example_a_clean_patch() -> None:
    res = evaluate_static_risk(
        StaticRiskInput(
            package_upgrades=[("requests", "2.32.0", "2.32.3")],
            upstream_packages_count=0,
            direct_dependents_count=0,
            resolved_vulns_count=1,
        )
    )
    assert res.score == 2
    assert res.level == "low"
    rule_ids = {r["rule_id"] for r in res.reasons}
    assert "R03_PATCH_OR_NONSEMVER" in rule_ids
    assert "R11_VULN_RESOLVED" in rule_ids


def test_minor_bump_clean_upgrade() -> None:
    res = evaluate_static_risk(
        StaticRiskInput(
            package_upgrades=[("requests", "2.31.0", "2.32.3")],
            resolved_vulns_count=1,
        )
    )
    assert res.score == 10
    assert res.level == "low"
    assert any(r["rule_id"] == "R02_MINOR_BUMP" for r in res.reasons)


def test_worked_example_b_pydantic_major() -> None:
    res = evaluate_static_risk(
        StaticRiskInput(
            package_upgrades=[("pydantic", "1.10.15", "2.8.2")],
            removed_api_files=["app/schemas/user.py", "app/config.py"],
            signature_or_deprecated_files=["app/schemas/user.py"],
            upstream_packages_count=3,
            transitive_churn_count=5,
        )
    )
    assert res.score == 74
    assert res.level == "critical"


def test_worked_example_c_conflict() -> None:
    res = evaluate_static_risk(
        StaticRiskInput(
            package_upgrades=[("sqlalchemy", "2.0.10", "2.0.35")],
            upstream_packages_count=2,
            resolution_conflict=True,
        )
    )
    assert res.score == 38
    assert res.level == "high"


def test_observed_risk_separation() -> None:
    lvl, reasons = evaluate_observed_risk(
        install_exit_code=0,
        test_error_count=0,
        newly_failing_count=0,
        unexecuted_tests_count=3,
        unresolved_high_crit_vulns=0,
    )
    assert lvl == "medium"
    assert reasons[0]["rule_id"] == "OBS_PARTIAL_COVERAGE_OR_VULN"


def test_observed_risk_is_incomplete_without_target_osv_verification() -> None:
    level, reasons = evaluate_observed_risk(
        install_exit_code=0,
        test_error_count=0,
        newly_failing_count=0,
        unexecuted_tests_count=0,
        unresolved_high_crit_vulns=0,
        vulnerability_scan_status="not_requested",
    )
    assert level == "medium"
    assert reasons[0]["rule_id"] == "OBS_PARTIAL_COVERAGE_OR_VULN"
    assert "target OSV scan status=not_requested" in reasons[0]["summary"]


def test_historical_major_failure_matches_same_package_and_major_only() -> None:
    previous = SimpleNamespace(
        resolution_result={
            "package_transitions": [
                {"package": "Requests", "proposed_version": "3.1.0"}
            ]
        },
        target_packages={"requests": ">=3"},
    )
    unrelated = SimpleNamespace(
        resolution_result={"package_transitions": [{"package": "urllib3", "proposed_version": "3.1.0"}]},
        target_packages={},
    )
    assert _has_historical_major_failure({"requests": 3}, [unrelated, previous])
    assert not _has_historical_major_failure({"requests": 4}, [previous])
    assert not _has_historical_major_failure({"urllib3": 3}, [previous])
