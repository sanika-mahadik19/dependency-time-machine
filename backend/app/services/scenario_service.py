from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers.api_compat import match_api_changes
from app.analyzers.graph_builder import build_dependency_graph, compute_blast_radius
from app.analyzers.manifest_parser import ParsedRequirement
from app.analyzers.osv_client import query_osv_batch, version_in_osv_ranges
from app.analyzers.pypi_client import compute_outdated_status
from app.analyzers.resolver import ResolutionResult, ResolvedPackage, resolve_requirements
from app.config import get_settings
from app.llm.client import generate_grounded_failure_report
from app.llm.sanitizer import sanitize_untrusted_text
from app.models.analysis import ApiUsage, Finding, VulnerabilityRecord
from app.models.governance import Approval, AuditLog
from app.models.graph import DependencyEdge, PackageNode
from app.models.repository import (
    EvidenceType,
    Repository,
    RiskLevel,
    ScenarioStatus,
    Severity,
    Snapshot,
)
from app.models.simulation import Recommendation, TestRun, UpgradeScenario
from app.risk.rules import StaticRiskInput, evaluate_observed_risk, evaluate_static_risk
from app.sandbox_runner.junit_parser import diff_test_suites
from app.sandbox_runner.traceback_parser import parse_pytest_traceback
from app.sandbox_runner.worktree_manager import temporary_worktree


def _reconstruct_graph(db: Session, snapshot_id: UUID) -> tuple[list[PackageNode], dict]:
    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snapshot_id)).all())
    id_to_name = {n.id: n.name for n in nodes}
    edges = db.scalars(select(DependencyEdge).where(DependencyEdge.snapshot_id == snapshot_id)).all()
    res = ResolutionResult(
        success=True,
        packages={
            n.name: ResolvedPackage(
                name=n.name,
                version=n.resolved_version,
                is_direct=n.is_direct,
                specifier=n.specifier or "",
            )
            for n in nodes
        },
        edges=[
            (
                id_to_name.get(e.parent_node_id) if e.parent_node_id else None,
                id_to_name[e.child_node_id],
                e.constraint_expr,
            )
            for e in edges
            if e.child_node_id in id_to_name
        ],
    )
    gs = build_dependency_graph(res)
    return nodes, {"graph": gs.graph, "node_map": {n.name: n for n in nodes}}


def _extract_pinned_version(specifier: str) -> str | None:
    s = specifier.strip()
    if s.startswith("=="):
        return s[2:].split(",")[0].strip()
    return s if s and s[0].isdigit() else None


def _normalize_target_specifier(package: str, specifier: str) -> tuple[str, str]:
    raw_spec = specifier.strip()
    if raw_spec and raw_spec[0].isdigit():
        raw_spec = f"=={raw_spec}"
    try:
        req = Requirement(f"{package}{raw_spec}")
    except InvalidRequirement as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Invalid target package constraint for '{package}': {specifier!r}",
        ) from exc
    return canonicalize_name(req.name), str(req.specifier) + (f"; {req.marker}" if req.marker else "")


def create_upgrade_scenario(
    db: Session,
    *,
    repo: Repository,
    base_snapshot_id: UUID,
    name: str,
    target_packages: dict[str, str],
    test_selection_mode: str = "full",
    allow_network: bool = True,
) -> UpgradeScenario:
    """Create UpgradeScenario, compute pre-upgrade static risk and static findings."""
    snap = db.get(Snapshot, base_snapshot_id)
    if snap is None or snap.repository_id != repo.id:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Base snapshot not found for repository",
        )

    norm_targets: dict[str, str] = {}
    for k, v in target_packages.items():
        norm_pkg, norm_spec = _normalize_target_specifier(k, v)
        norm_targets[norm_pkg] = norm_spec
    nodes, graph_info = _reconstruct_graph(db, snap.id)
    node_map: dict[str, PackageNode] = graph_info["node_map"]

    # Build combined target requirements for dry-run conflict check if network enabled
    reqs: list[ParsedRequirement] = []
    for n in nodes:
        if n.is_direct:
            spec = norm_targets.get(n.name, n.specifier or (f"=={n.resolved_version}" if n.resolved_version else ""))
            reqs.append(ParsedRequirement(name=n.name, specifier=spec))
    for pkg, spec in norm_targets.items():
        if pkg not in {r.name for r in reqs}:
            reqs.append(ParsedRequirement(name=pkg, specifier=spec))

    settings = get_settings()
    res = resolve_requirements(
        reqs,
        allow_network=allow_network,
        python_version=repo.python_version,
        target_platform=settings.resolution_target_platform,
    )
    resolution_conflict = allow_network and not res.success

    # Blast radius & static API checks
    blast = compute_blast_radius(graph_info["graph"], list(norm_targets.keys()))
    usages = db.scalars(select(ApiUsage).where(ApiUsage.snapshot_id == snap.id)).all()
    usage_dicts = [
        {
            "id": str(u.id),
            "package_name": u.package_name,
            "file_path": u.file_path,
            "line_number": u.line_number,
            "symbol_path": u.symbol_path,
            "snippet": u.snippet,
        }
        for u in usages
    ]

    removed_files: list[str] = []
    sig_files: list[str] = []
    upgrades: list[tuple[str, str | None, str | None]] = []
    static_findings: list[Finding] = []

    for pkg, spec in norm_targets.items():
        base_node = node_map.get(pkg)
        from_ver = base_node.resolved_version if base_node else None
        to_ver = (
            res.packages[pkg].version
            if res.success and pkg in res.packages
            else _extract_pinned_version(spec)
        )
        upgrades.append((pkg, from_ver, to_ver))

        matches = match_api_changes(usage_dicts, pkg, from_ver, to_ver)
        for m in matches:
            ch = m["change"]
            u = m["usage"]
            if ch.change_type in {"removed", "renamed"}:
                removed_files.append(u["file_path"])
                sev = Severity.HIGH
            else:
                sig_files.append(u["file_path"])
                sev = Severity.MEDIUM
            static_findings.append(
                Finding(
                    snapshot_id=snap.id,
                    category="api_compat",
                    severity=sev,
                    evidence_type=EvidenceType.STATIC,
                    title=f"Candidate API breakage: {ch.symbol_path} ({ch.change_type})",
                    explanation=f"{ch.details} Matched in {u['file_path']}:{u['line_number']}.",
                    affected_paths=[f"{u['file_path']}:{u['line_number']}"],
                    evidence_refs=[
                        {
                            "type": "api_usage",
                            "id": u["id"],
                            "detail": f"{u['file_path']}:{u['line_number']}",
                        }
                    ],
                    uncertainty="Static AST match only; runtime reachability requires sandbox simulation.",
                )
            )

    if blast["upstream_packages"] or blast["direct_dependents"]:
        static_findings.append(
            Finding(
                snapshot_id=snap.id,
                category="blast_radius",
                severity=Severity.INFO,
                evidence_type=EvidenceType.STATIC,
                title=f"Static graph reachability for {', '.join(norm_targets.keys())}",
                explanation=(
                    f"Upstream packages: {len(blast['upstream_packages'])}; "
                    f"direct dependents: {len(blast['direct_dependents'])}."
                ),
                affected_paths=blast["sample_paths"],
                evidence_refs=[],
                uncertainty="Graph reachability indicator only; not proof of runtime failure.",
            )
        )

    # Check target OSV advisories & resolved baseline advisories
    target_hi_crit = 0
    target_med = 0
    resolved_vulns = 0
    proposed_vulnerabilities: list[dict[str, Any]] = []
    if allow_network:
        target_pairs = [(p, tv) for p, _, tv in upgrades if tv]
        target_osv = query_osv_batch(target_pairs)
        for pkg_key, vulns in target_osv.items():
            for v in vulns:
                sev_val = v["severity"].value if hasattr(v["severity"], "value") else str(v["severity"])
                if sev_val in {"high", "critical"}:
                    target_hi_crit += 1
                elif sev_val == "medium":
                    target_med += 1
                proposed_vulnerabilities.append(
                    {
                        "package_name": pkg_key,
                        "advisory_id": v.get("advisory_id", ""),
                        "severity": sev_val,
                        "summary": v.get("summary", ""),
                        "fixed_versions": v.get("fixed_versions", []),
                    }
                )

    for pkg, _, to_ver in upgrades:
        base_node = node_map.get(pkg)
        if base_node and to_ver:
            base_vulns = db.scalars(
                select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id == base_node.id)
            ).all()
            for bv in base_vulns:
                if not version_in_osv_ranges(to_ver, bv.affected_ranges):
                    resolved_vulns += 1

    # Check historical major failures in DB
    hist_fail = False
    for _pkg, _, _ in upgrades:
        prior = db.scalar(
            select(UpgradeScenario).where(
                UpgradeScenario.repository_id == repo.id,
                UpgradeScenario.observed_risk_level.in_([RiskLevel.HIGH, RiskLevel.CRITICAL]),
            )
        )
        if prior is not None:
            hist_fail = True
            break

    transitive_churn = 0
    base_versions = {n.name: n.resolved_version for n in nodes}
    expected_added: list[dict[str, Any]] = []
    expected_removed: list[dict[str, Any]] = []
    expected_upgraded: list[dict[str, Any]] = []
    expected_downgraded: list[dict[str, Any]] = []
    expected_unchanged: list[dict[str, Any]] = []

    proposed_packages: dict[str, str | None] = {}
    if res.success and res.packages:
        for name_key, pkg_obj in res.packages.items():
            proposed_packages[name_key] = pkg_obj.version
            if name_key not in norm_targets and base_versions.get(name_key) != pkg_obj.version:
                transitive_churn += 1
    else:
        proposed_packages = dict(base_versions)
        for pkg, _, to_ver in upgrades:
            proposed_packages[pkg] = to_ver

    all_pkg_names = sorted(set(base_versions.keys()) | set(proposed_packages.keys()))
    from packaging.version import InvalidVersion, Version

    for name_key in all_pkg_names:
        old_v = base_versions.get(name_key)
        new_v = proposed_packages.get(name_key)
        base_node = node_map.get(name_key)
        is_direct = base_node.is_direct if base_node else (name_key in norm_targets)
        if name_key not in base_versions:
            expected_added.append({"name": name_key, "old_version": None, "new_version": new_v, "is_direct": is_direct})
        elif name_key not in proposed_packages:
            expected_removed.append({"name": name_key, "old_version": old_v, "new_version": None, "is_direct": is_direct})
        elif old_v == new_v:
            expected_unchanged.append({"name": name_key, "old_version": old_v, "new_version": new_v, "is_direct": is_direct})
        else:
            kind = "upgraded"
            try:
                if old_v and new_v and Version(new_v) < Version(old_v):
                    kind = "downgraded"
            except InvalidVersion:
                pass
            entry = {"name": name_key, "old_version": old_v, "new_version": new_v, "is_direct": is_direct}
            if kind == "downgraded":
                expected_downgraded.append(entry)
            else:
                expected_upgraded.append(entry)

    package_transitions = []
    for pkg, from_ver, to_ver in upgrades:
        base_node = node_map.get(pkg)
        latest_ver, is_outdated = compute_outdated_status(
            from_ver, base_node.pypi_metadata if base_node else None
        )
        package_transitions.append(
            {
                "package": pkg,
                "current_version": from_ver,
                "proposed_version": to_ver,
                "target_specifier": norm_targets.get(pkg, ""),
                "is_outdated_in_base": is_outdated,
                "latest_pypi_version": latest_ver,
            }
        )

    static_risk = evaluate_static_risk(
        StaticRiskInput(
            package_upgrades=upgrades,
            removed_api_files=removed_files,
            signature_or_deprecated_files=sig_files,
            upstream_packages_count=len(blast["upstream_packages"]),
            direct_dependents_count=len(blast["direct_dependents"]),
            resolution_conflict=resolution_conflict,
            transitive_churn_count=transitive_churn,
            target_high_or_crit_vulns=target_hi_crit,
            target_medium_vulns=target_med,
            resolved_vulns_count=resolved_vulns,
            historical_major_failure=hist_fail,
        )
    )

    scenario = UpgradeScenario(
        repository_id=repo.id,
        base_snapshot_id=snap.id,
        name=name,
        target_packages=norm_targets,
        status=ScenarioStatus.PENDING,
        resolution_result={
            "dry_run_success": res.success,
            "conflicts": res.conflicts,
            "blast_radius": blast,
            "package_transitions": package_transitions,
            "proposed_vulnerabilities": proposed_vulnerabilities,
            "resolved_vulns_count": resolved_vulns,
            "dependency_diff": {
                "added": expected_added,
                "removed": expected_removed,
                "upgraded": expected_upgraded,
                "downgraded": expected_downgraded,
                "unchanged": expected_unchanged,
            },
        },
        static_risk_level=RiskLevel(static_risk.level),
        static_risk_score=static_risk.score,
        static_risk_reasons=static_risk.reasons,
        observed_risk_level=None,
        observed_risk_reasons=[],
        test_selection_mode=test_selection_mode,
    )
    db.add(scenario)
    db.flush()

    for f in static_findings:
        f.scenario_id = scenario.id
        db.add(f)

    # Seed deterministic evidence-backed recommendations from static compatibility, conflicts, & OSV
    deterministic_recs: list[Recommendation] = []
    if resolution_conflict:
        deterministic_recs.append(
            Recommendation(
                scenario_id=scenario.id,
                rank=len(deterministic_recs) + 1,
                plan_type="conflict_resolution",
                candidate_plan={"target_packages": norm_targets, "conflicts": res.conflicts},
                evidence_type=EvidenceType.OBSERVED,
                validation_status="unverified",
                rationale=(
                    "Dry-run dependency resolution reported constraint conflicts: "
                    + "; ".join(res.conflicts[:3])
                ),
                trade_offs={"requires_co_upgrade_or_pin_relaxation": True},
            )
        )
    for m_idx, f in enumerate(static_findings):
        if f.category == "api_compat" and m_idx < 3:
            deterministic_recs.append(
                Recommendation(
                    scenario_id=scenario.id,
                    rank=len(deterministic_recs) + 1,
                    plan_type="compatibility_review",
                    candidate_plan={"affected_paths": f.affected_paths},
                    evidence_type=EvidenceType.STATIC,
                    validation_status="unverified",
                    rationale=f"{f.title}. {f.explanation}",
                    trade_offs={"static_candidate_only": True},
                )
            )
    for pkg, _, to_ver in upgrades:
        base_node = node_map.get(pkg)
        if base_node:
            base_vulns = db.scalars(
                select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id == base_node.id)
            ).all()
            for bv in base_vulns[:2]:
                if bv.fixed_versions:
                    deterministic_recs.append(
                        Recommendation(
                            scenario_id=scenario.id,
                            rank=len(deterministic_recs) + 1,
                            plan_type="security_patch",
                            candidate_plan={
                                "package": pkg,
                                "advisory_id": bv.advisory_id,
                                "fixed_versions": bv.fixed_versions,
                                "target_version": to_ver,
                            },
                            evidence_type=EvidenceType.OBSERVED,
                            validation_status="unverified",
                            rationale=(
                                f"Current {pkg}=={base_node.resolved_version} is affected by "
                                f"{bv.advisory_id} ({bv.severity.value if hasattr(bv.severity, 'value') else bv.severity}); "
                                f"fixed in {', '.join(bv.fixed_versions[:3])}."
                            ),
                            trade_offs={"unresolved_if_not_patched": True},
                        )
                    )
    for rec in deterministic_recs:
        db.add(rec)

    db.commit()
    db.refresh(scenario)
    return scenario


def execute_scenario_simulation(
    db: Session,
    scenario: UpgradeScenario,
    *,
    run_baseline: bool = True,
    enable_llm_investigation: bool = True,
    runner_fn: Any = None,
) -> UpgradeScenario:
    """Execute baseline vs upgraded sandbox runs, diff JUnit outcomes, and run grounded investigation."""
    from app.sandbox_runner.docker_runner import run_in_hardened_sandbox

    runner = runner_fn or run_in_hardened_sandbox
    repo = db.get(Repository, scenario.repository_id)
    snap = db.get(Snapshot, scenario.base_snapshot_id)
    if not repo or not snap:
        raise RuntimeError("Scenario repository or snapshot missing")

    scenario.status = ScenarioStatus.SIMULATING
    db.commit()

    repo_workspace = Path(repo.storage_path) / "workspace"
    baseline_run: TestRun | None = None
    upgraded_run: TestRun | None = None

    _INFRA_ERRORS = {
        "docker_unavailable",
        "docker_daemon_unavailable",
        "docker_execution_failed",
        "invalid_test_command",
        "invalid_run_id",
        "invalid_target_requirements",
    }
    with temporary_worktree(repo_workspace, f"{scenario.id}-base", snap.commit_sha) as wt_base:
        if run_baseline:
            base_res = runner(
                wt_base,
                f"{scenario.id}-base",
                target_packages=None,
                test_command=repo.test_command,
            )
            baseline_run = _persist_test_run(db, scenario.id, "baseline", base_res)
            if base_res.error_reason in _INFRA_ERRORS:
                scenario.status = ScenarioStatus.FAILED
                db.commit()
                raise RuntimeError(f"Baseline sandbox error ({base_res.error_reason}): {base_res.logs_excerpt}")

    with temporary_worktree(repo_workspace, f"{scenario.id}-upg", snap.commit_sha) as wt_upg:
        upg_res = runner(
            wt_upg,
            f"{scenario.id}-upg",
            target_packages=scenario.target_packages,
            test_command=repo.test_command,
        )
        upgraded_run = _persist_test_run(db, scenario.id, "upgraded", upg_res)
        if upg_res.error_reason in _INFRA_ERRORS:
            scenario.status = ScenarioStatus.FAILED
            db.commit()
            raise RuntimeError(f"Upgraded sandbox error ({upg_res.error_reason}): {upg_res.logs_excerpt}")

    base_cases = baseline_run.test_cases if baseline_run else []
    upg_cases = upgraded_run.test_cases if upgraded_run else []
    diff = diff_test_suites(
        base_cases,
        upg_cases,
        all_collected_nodeids=upg_res.collected_nodeids,
    )
    if diff.unexecuted_tests and upgraded_run:
        upgraded_run.unexecuted_tests = diff.unexecuted_tests

    # Persist observed findings for newly failing tests
    observed_finding_ids: set[UUID] = set()
    failing_bundle: list[dict[str, Any]] = []
    for tc in diff.newly_failing:
        tb = parse_pytest_traceback(tc.traceback)
        finding = Finding(
            snapshot_id=snap.id,
            scenario_id=scenario.id,
            category="test_failure",
            severity=Severity.HIGH,
            evidence_type=EvidenceType.OBSERVED,
            title=f"Regression in {tc.nodeid}: {tb.exception_type}",
            explanation=sanitize_untrusted_text(tc.message or tb.message or tc.traceback, max_chars=800),
            affected_paths=[
                f"{tb.innermost_file}:{tb.innermost_line}"
                if tb.innermost_file and tb.innermost_line
                else tc.nodeid
            ],
            evidence_refs=[
                {
                    "type": "test_run",
                    "id": str(upgraded_run.id),
                    "detail": tc.nodeid,
                }
            ],
        )
        db.add(finding)
        db.flush()
        observed_finding_ids.add(finding.id)
        failing_bundle.append(
            {
                "id": str(finding.id),
                "nodeid": tc.nodeid,
                "error_type": tb.exception_type,
                "message": sanitize_untrusted_text(tc.message or tb.message, max_chars=400),
                "traceback_excerpt": sanitize_untrusted_text(tc.traceback, max_chars=1500),
            }
        )

    snap_nodes = db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all()
    snap_node_ids = {n.id: n for n in snap_nodes}
    snap_vulns = (
        db.scalars(
            select(VulnerabilityRecord).where(
                VulnerabilityRecord.package_node_id.in_(snap_node_ids.keys())
            )
        ).all()
        if snap_node_ids
        else []
    )
    target_pkg_names = {canonicalize_name(p) for p in scenario.target_packages}
    unresolved_hi_crit = 0
    for vuln in snap_vulns:
        sev_val = vuln.severity.value if hasattr(vuln.severity, "value") else str(vuln.severity)
        if sev_val not in {"high", "critical"}:
            continue
        node = snap_node_ids.get(vuln.package_node_id) if vuln.package_node_id else None
        if node and node.name not in target_pkg_names:
            unresolved_hi_crit += 1

    obs_level, obs_reasons = evaluate_observed_risk(
        install_exit_code=upg_res.install_exit_code,
        test_error_count=upgraded_run.error_count if upgraded_run else 0,
        newly_failing_count=len(diff.newly_failing),
        unexecuted_tests_count=len(diff.unexecuted_tests),
        unresolved_high_crit_vulns=unresolved_hi_crit,
    )
    scenario.observed_risk_level = RiskLevel(obs_level)
    scenario.observed_risk_reasons = obs_reasons

    # Add sandbox-validated outcome recommendation
    if obs_level == "low" and upg_res.install_exit_code == 0:
        db.add(
            Recommendation(
                scenario_id=scenario.id,
                rank=1,
                plan_type="target_upgrade",
                candidate_plan={"target_packages": scenario.target_packages},
                evidence_type=EvidenceType.OBSERVED,
                validation_status="validated_pass",
                validation_test_run_id=upgraded_run.id if upgraded_run else None,
                rationale=(
                    f"Sandbox run passed full test suite ({upgraded_run.passed_count} passed, "
                    "0 newly failing) with zero unresolved high/critical OSV advisories."
                ),
                trade_offs={"unexecuted_tests": len(diff.unexecuted_tests)},
            )
        )
    elif len(diff.newly_failing) > 0 or upg_res.install_exit_code != 0:
        db.add(
            Recommendation(
                scenario_id=scenario.id,
                rank=1,
                plan_type="hold_or_remediate",
                candidate_plan={"target_packages": scenario.target_packages},
                evidence_type=EvidenceType.OBSERVED,
                validation_status="validated_fail",
                validation_test_run_id=upgraded_run.id if upgraded_run else None,
                rationale=(
                    f"Sandbox run failed (install_exit={upg_res.install_exit_code}, "
                    f"newly_failing={len(diff.newly_failing)}). Review failure findings before upgrading."
                ),
                trade_offs={"regression_detected": True},
            )
        )
    db.flush()

    # Grounded investigation report (inferred)
    if enable_llm_investigation:
        investigate_scenario_sync(db, scenario)

    scenario.status = ScenarioStatus.COMPLETED
    scenario.completed_at = datetime.now(UTC)
    db.commit()
    db.refresh(scenario)
    return scenario


def investigate_scenario_sync(db: Session, scenario: UpgradeScenario) -> dict[str, Any]:
    """Build sanitized evidence bundle from persisted DB records and run grounded AI investigation."""
    snap = db.get(Snapshot, scenario.base_snapshot_id)
    all_findings = list(db.scalars(select(Finding).where(Finding.scenario_id == scenario.id)).all())
    test_runs = list(db.scalars(select(TestRun).where(TestRun.scenario_id == scenario.id)).all())
    usages = (
        list(db.scalars(select(ApiUsage).where(ApiUsage.snapshot_id == snap.id)).all())
        if snap
        else []
    )
    snap_node_ids = (
        list(db.scalars(select(PackageNode.id).where(PackageNode.snapshot_id == snap.id)).all())
        if snap
        else []
    )
    vulns = (
        list(
            db.scalars(
                select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(snap_node_ids))
            ).all()
        )
        if snap_node_ids
        else []
    )

    # Remove prior llm_explanation finding so on-demand re-runs stay clean
    for existing_f in list(all_findings):
        if existing_f.category == "llm_explanation" and existing_f.evidence_type == EvidenceType.INFERRED:
            db.delete(existing_f)
    all_findings = [
        f
        for f in all_findings
        if not (f.category == "llm_explanation" and f.evidence_type == EvidenceType.INFERRED)
    ]
    db.flush()

    valid_ids = (
        {f.id for f in all_findings}
        | {u.id for u in usages}
        | {v.id for v in vulns}
        | {tr.id for tr in test_runs}
    )

    failing_bundle = [
        {
            "id": str(f.id),
            "nodeid": f.affected_paths[0] if f.affected_paths else f.title,
            "error_type": f.category,
            "message": sanitize_untrusted_text(f.title, max_chars=250),
            "traceback_excerpt": sanitize_untrusted_text(f.explanation, max_chars=1200),
        }
        for f in all_findings
        if f.evidence_type == EvidenceType.OBSERVED and f.category == "test_failure"
    ][:5]

    evidence_bundle = {
        "scenario": {
            "id": str(scenario.id),
            "name": scenario.name,
            "target_packages": scenario.target_packages,
            "static_risk_level": scenario.static_risk_level.value if scenario.static_risk_level else None,
            "static_risk_score": scenario.static_risk_score,
            "observed_risk_level": scenario.observed_risk_level.value if scenario.observed_risk_level else None,
        },
        "conflicts": (scenario.resolution_result or {}).get("conflicts", [])[:10],
        "newly_failing_tests": failing_bundle,
        "test_runs": [
            {
                "id": str(tr.id),
                "run_role": tr.run_role,
                "exit_code": tr.exit_code,
                "passed_count": tr.passed_count,
                "failed_count": tr.failed_count,
                "error_count": tr.error_count,
            }
            for tr in test_runs
        ],
        "static_findings": [
            {
                "id": str(f.id),
                "category": f.category,
                "title": f.title,
                "affected_paths": f.affected_paths,
            }
            for f in all_findings
            if f.evidence_type == EvidenceType.STATIC
        ][:10],
        "api_usages": [
            {
                "id": str(u.id),
                "file_path": u.file_path,
                "line_number": u.line_number,
                "symbol_path": u.symbol_path,
            }
            for u in usages
        ][:15],
        "vulnerabilities": [
            {
                "id": str(v.id),
                "package_name": v.package_name,
                "advisory_id": v.advisory_id,
                "severity": v.severity.value if hasattr(v.severity, "value") else str(v.severity),
                "fixed_versions": v.fixed_versions,
            }
            for v in vulns
        ][:10],
    }

    report = generate_grounded_failure_report(evidence_bundle, valid_ids)
    explanation_parts = [report.get("root_cause_summary", "")]
    for claim in report.get("claims", []):
        explanation_parts.append(f"- {claim['statement']}")
    if report.get("suggested_next_steps"):
        explanation_parts.append(
            "Next steps: " + " | ".join(report["suggested_next_steps"])
        )

    ai_finding = Finding(
        snapshot_id=snap.id if snap else None,
        scenario_id=scenario.id,
        category="llm_explanation",
        severity=Severity.INFO if not failing_bundle else Severity.MEDIUM,
        evidence_type=EvidenceType.INFERRED,
        title=(
            f"AI Failure Investigation Summary ({report.get('provider', 'fallback')})"
            if not report.get("fallback")
            else "Deterministic Investigation Summary (AI Fallback)"
        ),
        explanation="\n".join(p for p in explanation_parts if p),
        affected_paths=[],
        evidence_refs=[
            {"type": "finding", "id": str(f.id), "detail": f.title[:120]}
            for f in all_findings[:5]
        ],
        uncertainty=report.get("limitations_and_uncertainty"),
    )
    db.add(ai_finding)

    existing_recs = db.scalars(
        select(Recommendation).where(Recommendation.scenario_id == scenario.id)
    ).all()
    next_rank = len(existing_recs) + 1
    for hint in report.get("minimal_fix_hints", []):
        db.add(
            Recommendation(
                scenario_id=scenario.id,
                rank=next_rank,
                plan_type="code_change_hint",
                candidate_plan=hint,
                evidence_type=EvidenceType.INFERRED,
                validation_status="unverified",
                rationale=hint.get("description", ""),
                trade_offs={"requires_sandbox_validation": True},
            )
        )
        next_rank += 1

    db.commit()
    return report


def _persist_test_run(
    db: Session,
    scenario_id: UUID,
    run_role: str,
    res: Any,
) -> TestRun:
    tr = TestRun(
        scenario_id=scenario_id,
        run_role=run_role,
        container_image=res.container_image,
        command=res.command,
        env_metadata={"pip_freeze": res.pip_freeze, "install_exit_code": res.install_exit_code},
        exit_code=res.test_exit_code,
        duration_ms=res.duration_ms,
        total_tests=res.junit.total,
        passed_count=res.junit.passed,
        failed_count=res.junit.failed,
        error_count=res.junit.errors,
        skipped_count=res.junit.skipped,
        unexecuted_tests=[],
        test_cases=[
            {
                "nodeid": c.nodeid,
                "status": c.status,
                "duration_ms": c.duration_ms,
                "error_type": c.error_type,
                "message": c.message,
                "traceback": c.traceback,
            }
            for c in res.junit.cases
        ],
        coverage_summary=res.coverage_summary,
        logs_excerpt=sanitize_untrusted_text(res.logs_excerpt, max_chars=4000),
    )
    db.add(tr)
    db.flush()
    return tr


def build_partitioned_report(db: Session, scenario: UpgradeScenario) -> dict[str, Any]:
    """Build strictly partitioned report (Observed vs Static vs Inferred & Limitations)."""
    findings = list(db.scalars(select(Finding).where(Finding.scenario_id == scenario.id)).all())
    test_runs = list(db.scalars(select(TestRun).where(TestRun.scenario_id == scenario.id)).all())
    recs = list(
        db.scalars(
            select(Recommendation)
            .where(Recommendation.scenario_id == scenario.id)
            .order_by(Recommendation.rank)
        ).all()
    )

    observed = [f for f in findings if f.evidence_type == EvidenceType.OBSERVED]
    static = [f for f in findings if f.evidence_type == EvidenceType.STATIC]
    inferred = [f for f in findings if f.evidence_type == EvidenceType.INFERRED]

    md_lines = [
        f"# Dependency Time Machine Report: {scenario.name}",
        f"- **Target Packages:** `{scenario.target_packages}`",
        f"- **Pre-Upgrade Static Risk:** `{scenario.static_risk_level.value if scenario.static_risk_level else 'unknown'}` ({scenario.static_risk_score} pts)",
        f"- **Post-Simulation Observed Risk:** `{scenario.observed_risk_level.value if scenario.observed_risk_level else 'not_run'}`",
        "",
        "## 1. Observed Sandbox Evidence",
    ]
    for tr in test_runs:
        md_lines.append(
            f"- **{tr.run_role.title()} TestRun** (`{tr.container_image}`, exit={tr.exit_code}): "
            f"{tr.passed_count} passed, {tr.failed_count} failed, {tr.error_count} errors, "
            f"{len(tr.unexecuted_tests)} omitted"
        )
    for f in observed:
        md_lines.append(f"- **[{f.severity.value.upper()}] {f.title}**: {f.explanation}")

    md_lines.append("\n## 2. Static & Graph Analysis (Candidates Requiring Verification)")
    if not static:
        md_lines.append("- None flagged.")
    for f in static:
        md_lines.append(f"- **[{f.severity.value.upper()}] {f.title}**: {f.explanation} *(Uncertainty: {f.uncertainty})*")

    md_lines.append("\n## 3. Inferred Summary, Recommendations & Limitations")
    for f in inferred:
        md_lines.append(f"- **{f.title}**: {f.explanation}\n  - *Limitations:* {f.uncertainty}")
    for r in recs:
        md_lines.append(f"- **Recommendation #{r.rank}** (`{r.validation_status}`, `{r.evidence_type.value}`): {r.rationale}")

    markdown = "\n".join(md_lines)
    return {
        "scenario_id": str(scenario.id),
        "static_risk": {
            "level": scenario.static_risk_level.value if scenario.static_risk_level else None,
            "score": scenario.static_risk_score,
            "reasons": scenario.static_risk_reasons,
        },
        "observed_risk": {
            "level": scenario.observed_risk_level.value if scenario.observed_risk_level else None,
            "reasons": scenario.observed_risk_reasons,
        },
        "observed_findings": [f.title for f in observed],
        "static_findings": [f.title for f in static],
        "inferred_findings": [f.title for f in inferred],
        "markdown": markdown,
        "payload_hash": hashlib.sha256(markdown.encode("utf-8")).hexdigest(),
    }


def record_approval(
    db: Session,
    *,
    scenario: UpgradeScenario,
    action: str,
    target_ref: str,
    approved_by: str,
    payload_preview: str,
    confirm_payload_hash: str,
    approval_status: str = "approved",
    reviewer_comment: str = "",
    reviewer_user_id: UUID | None = None,
) -> Approval:
    """Persist explicit human approval + immutable AuditLog before external GitHub side effects."""
    computed_hash = hashlib.sha256(payload_preview.encode("utf-8")).hexdigest()
    if computed_hash != confirm_payload_hash:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Approval payload hash mismatch; preview changed before confirmation.",
        )
    approval = Approval(
        scenario_id=scenario.id,
        action=action,
        target_ref=target_ref,
        payload_hash=computed_hash,
        payload_preview=payload_preview,
        approved_by=approved_by,
        reviewer_user_id=reviewer_user_id,
        status=approval_status,
        reviewer_comment=reviewer_comment,
    )
    db.add(approval)
    db.flush()
    db.add(
        AuditLog(
            actor=approved_by,
            event_type=f"approval.{action}",
            approval_id=approval.id,
            event_metadata={"scenario_id": str(scenario.id), "target_ref": target_ref},
        )
    )
    db.commit()
    db.refresh(approval)
    return approval
