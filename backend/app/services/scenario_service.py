from __future__ import annotations

import hashlib
import logging
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from packaging.requirements import InvalidRequirement, Requirement
from packaging.utils import canonicalize_name
from packaging.version import InvalidVersion, Version
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers.api_compat import match_api_changes
from app.analyzers.graph_builder import build_dependency_graph, compute_blast_radius
from app.analyzers.manifest_parser import ParsedRequirement
from app.analyzers.osv_client import query_osv_batch, version_in_osv_ranges
from app.analyzers.pypi_client import compute_outdated_status, warm_pypi_project_metadata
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

logger = logging.getLogger(__name__)
_ORIGINAL_RESOLVE_REQUIREMENTS = resolve_requirements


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


def _has_historical_major_failure(
    target_major_versions: dict[str, int],
    prior_scenarios: list[UpgradeScenario],
) -> bool:
    """Match prior high-risk outcomes to the same package and proposed major version."""
    for prior in prior_scenarios:
        prior_versions: dict[str, str] = {}
        prior_result = prior.resolution_result or {}
        transitions = prior_result.get("package_transitions", [])
        if isinstance(transitions, list):
            for transition in transitions:
                if not isinstance(transition, dict):
                    continue
                package = transition.get("package")
                version = transition.get("proposed_version")
                if package and version:
                    prior_versions[canonicalize_name(str(package))] = str(version)

        for package, specifier in (prior.target_packages or {}).items():
            norm_package = canonicalize_name(str(package))
            if norm_package not in prior_versions:
                pinned = _extract_pinned_version(str(specifier))
                if pinned:
                    prior_versions[norm_package] = pinned

        for package, target_major in target_major_versions.items():
            prior_version = prior_versions.get(package)
            if prior_version is None:
                continue
            try:
                if Version(prior_version).major == target_major:
                    return True
            except InvalidVersion:
                continue
    return False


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
    t_total = time.monotonic()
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
    t0 = time.monotonic()
    nodes, graph_info = _reconstruct_graph(db, snap.id)
    node_map: dict[str, PackageNode] = graph_info["node_map"]
    graph_ms = int((time.monotonic() - t0) * 1000)

    # Build combined target requirements for dry-run conflict check if network enabled
    snap_pkg_meta = (snap.lockfile_data or {}).get("packages", {})
    reqs: list[ParsedRequirement] = []
    for n in nodes:
        if n.is_direct:
            spec = norm_targets.get(n.name, n.specifier or (f"=={n.resolved_version}" if n.resolved_version else ""))
            raw_extras = snap_pkg_meta.get(n.name, {}).get("extras", []) if isinstance(snap_pkg_meta, dict) else []
            reqs.append(
                ParsedRequirement(
                    name=n.name,
                    specifier=spec,
                    extras=tuple(str(e) for e in raw_extras) if isinstance(raw_extras, list) else (),
                )
            )
    for pkg, spec in norm_targets.items():
        if pkg not in {r.name for r in reqs}:
            reqs.append(ParsedRequirement(name=pkg, specifier=spec))

    # Pre-warm known snapshot + target PyPI project JSONs concurrently so dry-run resolution
    # avoids 20+ sequential HTTP round trips when the API process cache is cold.
    t0 = time.monotonic()
    if allow_network and resolve_requirements is _ORIGINAL_RESOLVE_REQUIREMENTS:
        warm_pypi_project_metadata(
            {n.name for n in nodes} | set(norm_targets.keys()),
        )
    prefetch_ms = int((time.monotonic() - t0) * 1000)

    settings = get_settings()
    t0 = time.monotonic()
    res = resolve_requirements(
        reqs,
        allow_network=allow_network,
        python_version=repo.python_version,
        target_platform=settings.resolution_target_platform,
        project_requires_python=str((snap.lockfile_data or {}).get("requires_python") or ""),
    )
    resolution_ms = int((time.monotonic() - t0) * 1000)
    resolution_conflict = allow_network and not res.success and bool(res.conflicts)

    # Blast radius & static API checks
    t0 = time.monotonic()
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
    ast_compat_ms = int((time.monotonic() - t0) * 1000)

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

    # Check target OSV advisories & resolved baseline advisories (batched DB query)
    t0 = time.monotonic()
    target_hi_crit = 0
    target_med = 0
    resolved_vulns = 0
    proposed_vulnerabilities: list[dict[str, Any]] = []
    target_osv_status = "not_requested"
    if allow_network:
        target_pairs = [(p, tv) for p, _, tv in upgrades if tv]
        if target_pairs:
            target_osv = query_osv_batch(target_pairs)
            from app.analyzers import osv_client

            target_osv_status = osv_client.last_query_status
            for pkg_key, vulns in target_osv.items():
                for v in vulns:
                    sev_val = (
                        v["severity"].value
                        if hasattr(v["severity"], "value")
                        else str(v["severity"])
                    ).lower()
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

    target_node_ids = [
        node_map[pkg].id for pkg, _, _ in upgrades if pkg in node_map
    ]
    base_vulns_by_node: dict[UUID, list[VulnerabilityRecord]] = {}
    if target_node_ids:
        for bv in db.scalars(
            select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(target_node_ids))
        ).all():
            if bv.package_node_id:
                base_vulns_by_node.setdefault(bv.package_node_id, []).append(bv)

    for pkg, _, to_ver in upgrades:
        base_node = node_map.get(pkg)
        if base_node and to_ver:
            for bv in base_vulns_by_node.get(base_node.id, []):
                try:
                    Version(to_ver)
                except InvalidVersion:
                    continue
                if bv.affected_ranges and not version_in_osv_ranges(to_ver, bv.affected_ranges):
                    resolved_vulns += 1
    osv_ms = int((time.monotonic() - t0) * 1000)

    target_major_versions: dict[str, int] = {}
    for package, from_ver, to_ver in upgrades:
        if not from_ver or not to_ver:
            continue
        try:
            from_version = Version(from_ver)
            to_version = Version(to_ver)
        except InvalidVersion:
            continue
        if to_version.major > from_version.major:
            target_major_versions[package] = to_version.major
    prior_scenarios = (
        list(
            db.scalars(
                select(UpgradeScenario).where(
                    UpgradeScenario.repository_id == repo.id,
                    UpgradeScenario.status == ScenarioStatus.COMPLETED,
                    UpgradeScenario.observed_risk_level.in_([RiskLevel.HIGH, RiskLevel.CRITICAL]),
                )
            ).all()
        )
        if target_major_versions
        else []
    )
    hist_fail = _has_historical_major_failure(target_major_versions, prior_scenarios)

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
        meta = dict(base_node.pypi_metadata or {}) if base_node else {}
        if not meta.get("latest_version") and allow_network:
            from app.analyzers.pypi_client import fetch_pypi_package_info

            fetched_meta = fetch_pypi_package_info(pkg)
            if isinstance(fetched_meta, dict):
                meta = fetched_meta
        pypi_ok = bool(meta.get("latest_version")) and not meta.get("error")
        latest_ver, is_outdated = (
            compute_outdated_status(from_ver, meta) if pypi_ok else (None, False)
        )
        package_transitions.append(
            {
                "package": pkg,
                "current_version": from_ver,
                "is_current_unpinned": from_ver is None,
                "proposed_version": to_ver,
                "target_specifier": norm_targets.get(pkg, ""),
                "is_outdated_in_base": is_outdated,
                "latest_pypi_version": latest_ver,
                "latest_published_version": latest_ver,
                "latest_compatible_version": (
                    res.packages[pkg].version if res.success and pkg in res.packages else None
                ),
                "pypi_metadata_status": "available" if pypi_ok else "unavailable",
                "python_compatible": (
                    res.packages[pkg].requires_python if res.success and pkg in res.packages else meta.get("requires_python", "")
                ),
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
    post_static_score = max(
        0,
        static_risk.score - (resolved_vulns * 10 if resolved_vulns > 0 else 0) + (target_hi_crit * 20),
    )
    post_static_level = (
        "critical"
        if post_static_score >= 65
        else "high"
        if post_static_score >= 35
        else "medium"
        if post_static_score >= 15
        else "low"
    )
    risk_dimensions = {
        "static_pre_upgrade_risk": {"level": static_risk.level, "score": static_risk.score},
        "static_post_upgrade_risk": {"level": post_static_level, "score": post_static_score},
        "observed_sandbox_risk": {"level": None, "summary": "Sandbox tests have not run yet."},
        "vulnerability_risk": {
            "resolved_vulns_count": resolved_vulns,
            "target_high_crit_vulns": target_hi_crit,
            "target_medium_vulns": target_med,
            "target_scan_status": target_osv_status,
        },
        "compatibility_risk": {
            "api_breakages_count": len(removed_files) + len(sig_files),
            "resolution_conflict": resolution_conflict,
            "conflicts": res.conflicts,
        },
        "test_regression_risk": {
            "comparison_status": "not_run",
            "newly_failing": 0,
            "newly_errored": 0,
            "preexisting_errors": 0,
        },
        "score_change_explanation": (
            f"Pre-upgrade static analysis scored {static_risk.score} pts ({static_risk.level}). "
            + (
                f"The target version is affected by {target_hi_crit} high/critical OSV advisory(s)."
                if target_hi_crit > 0
                else f"{resolved_vulns} known baseline advisory(s) no longer affect the target version; target OSV scan status is {target_osv_status}."
                if resolved_vulns > 0
                else "Run the isolated sandbox simulation to verify runtime behavior."
            )
        ),
    }

    total_ms = int((time.monotonic() - t_total) * 1000)
    logger.info(
        "Scenario create timings repo=%s snap=%s total_ms=%s graph_ms=%s prefetch_ms=%s "
        "resolve_ms=%s ast_ms=%s osv_ms=%s dry_run=%s",
        repo.id,
        snap.id,
        total_ms,
        graph_ms,
        prefetch_ms,
        resolution_ms,
        ast_compat_ms,
        osv_ms,
        res.success,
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
            "failure_reasons": res.failure_reasons,
            "blast_radius": blast,
            "package_transitions": package_transitions,
            "proposed_vulnerabilities": proposed_vulnerabilities,
            "resolved_vulns_count": resolved_vulns,
            "target_osv_status": target_osv_status,
            "risk_dimensions": risk_dimensions,
            "timing_ms": {
                "graph_reconstruct_ms": graph_ms,
                "pypi_prefetch_ms": prefetch_ms,
                "resolution_ms": resolution_ms,
                "ast_compat_ms": ast_compat_ms,
                "osv_ms": osv_ms,
                "total_ms": total_ms,
            },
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
            for bv in base_vulns_by_node.get(base_node.id, [])[:2]:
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
    progress_callback: Callable[[str, int], None] | None = None,
) -> UpgradeScenario:
    """Execute baseline vs upgraded sandbox runs, diff JUnit outcomes, and run grounded investigation."""
    from app.sandbox_runner.docker_runner import run_in_hardened_sandbox

    t_sim_start = time.monotonic()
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
    t0 = time.monotonic()
    if progress_callback:
        progress_callback("running_baseline_sandbox_tests", 30)
    base_res = None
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
    baseline_ms = int((time.monotonic() - t0) * 1000)

    t0 = time.monotonic()
    if progress_callback:
        progress_callback("running_upgraded_sandbox_tests", 55)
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
    upgraded_ms = int((time.monotonic() - t0) * 1000)

    if progress_callback:
        progress_callback("evaluating_results_and_risk", 80)
    t0 = time.monotonic()

    base_cases = baseline_run.test_cases if baseline_run else []
    upg_cases = upgraded_run.test_cases if upgraded_run else []
    diff = diff_test_suites(
        base_cases,
        upg_cases,
        all_collected_nodeids=upg_res.collected_nodeids,
        baseline_ran=baseline_run is not None and (base_res.install_exit_code == 0 if base_res else True),
        upgraded_ran=upgraded_run is not None and upg_res.install_exit_code == 0,
    )
    if diff.unexecuted_tests and upgraded_run:
        upgraded_run.unexecuted_tests = diff.unexecuted_tests

    # Persist observed findings for newly failing tests and newly introduced errors
    observed_finding_ids: set[UUID] = set()
    failing_bundle: list[dict[str, Any]] = []
    for tc in diff.newly_failing + diff.newly_errored:
        tb = parse_pytest_traceback(tc.traceback)
        is_setup_err = tc.status == "error"
        finding = Finding(
            snapshot_id=snap.id,
            scenario_id=scenario.id,
            category="test_setup_error" if is_setup_err else "test_failure",
            severity=Severity.HIGH,
            evidence_type=EvidenceType.OBSERVED,
            title=(
                f"Setup error in {tc.nodeid}: {tb.exception_type}"
                if is_setup_err
                else f"Regression in {tc.nodeid}: {tb.exception_type}"
            ),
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

    upg_error_categories = getattr(upg_res, "error_categories", []) or []
    if diff.preexisting_errors and upg_error_categories:
        top_cat = upg_error_categories[0]
        db.add(
            Finding(
                snapshot_id=snap.id,
                scenario_id=scenario.id,
                category="preexisting_test_errors",
                severity=Severity.MEDIUM,
                evidence_type=EvidenceType.OBSERVED,
                title=f"Pre-existing setup errors ({len(diff.preexisting_errors)} tests): {top_cat.get('category', 'setup')}",
                explanation=sanitize_untrusted_text(
                    f"Both baseline and upgraded runs encountered {len(diff.preexisting_errors)} setup errors "
                    f"(primary root cause: {top_cat.get('signature', 'setup error')}). Upgrade safety is not fully verified.",
                    max_chars=800,
                ),
                affected_paths=top_cat.get("sample_nodeids", []),
                evidence_refs=[
                    {
                        "type": "test_run",
                        "id": str(upgraded_run.id),
                        "detail": top_cat.get("category", "setup"),
                    }
                ],
                uncertainty="Verification incomplete because pre-existing test setup errors prevented execution of affected tests.",
            )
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
    result_data = scenario.resolution_result or {}
    target_versions: dict[str, str] = {}
    raw_transitions = result_data.get("package_transitions", [])
    if isinstance(raw_transitions, list):
        for transition in raw_transitions:
            if not isinstance(transition, dict):
                continue
            package = transition.get("package")
            version = transition.get("proposed_version")
            if package and version:
                target_versions[canonicalize_name(str(package))] = str(version)
    for package, specifier in scenario.target_packages.items():
        norm_package = canonicalize_name(package)
        if norm_package not in target_versions:
            pinned = _extract_pinned_version(str(specifier))
            if pinned:
                target_versions[norm_package] = pinned

    unresolved_advisories: set[tuple[str, str]] = set()
    for vuln in snap_vulns:
        sev_val = (
            vuln.severity.value if hasattr(vuln.severity, "value") else str(vuln.severity)
        ).lower()
        if sev_val not in {"high", "critical"}:
            continue
        node = snap_node_ids.get(vuln.package_node_id) if vuln.package_node_id else None
        if node:
            norm_node_name = canonicalize_name(node.name)
            candidate_version = target_versions.get(norm_node_name, node.resolved_version)
            affected = (
                not vuln.affected_ranges
                or version_in_osv_ranges(candidate_version, vuln.affected_ranges)
            )
            if affected:
                unresolved_advisories.add((norm_node_name, vuln.advisory_id))

    target_osv_status = str(result_data.get("target_osv_status", "not_requested"))
    proposed_vulnerabilities = result_data.get("proposed_vulnerabilities", [])
    if isinstance(proposed_vulnerabilities, list):
        for vuln in proposed_vulnerabilities:
            if not isinstance(vuln, dict):
                continue
            severity_value = str(vuln.get("severity", "")).lower()
            advisory_id = str(vuln.get("advisory_id", ""))
            package_name = canonicalize_name(str(vuln.get("package_name", "")))
            if severity_value in {"high", "critical"} and advisory_id and package_name:
                unresolved_advisories.add((package_name, advisory_id))
    unresolved_hi_crit = len(unresolved_advisories)

    obs_level, obs_reasons = evaluate_observed_risk(
        install_exit_code=upg_res.install_exit_code,
        test_error_count=upgraded_run.error_count if upgraded_run else 0,
        newly_failing_count=len(diff.newly_failing),
        unexecuted_tests_count=len(diff.unexecuted_tests),
        unresolved_high_crit_vulns=unresolved_hi_crit,
        baseline_error_count=baseline_run.error_count if baseline_run else 0,
        newly_errored_count=len(diff.newly_errored),
        comparison_status=diff.comparison_status,
        discovery_status=getattr(upg_res, "discovery_status", "discovered"),
        timeout_occurred=getattr(upg_res, "timeout_occurred", False),
        vulnerability_scan_status=target_osv_status,
    )
    scenario.observed_risk_level = RiskLevel(obs_level)
    scenario.observed_risk_reasons = obs_reasons

    # Add sandbox-validated outcome recommendation
    if obs_level == "low" and upg_res.install_exit_code == 0 and diff.comparison_status == "comparable":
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
                    f"Sandbox run passed full comparable test suite ({upgraded_run.passed_count} passed, "
                    "0 newly failing, 0 setup errors) with zero unresolved high/critical OSV advisories."
                ),
                trade_offs={"unexecuted_tests": len(diff.unexecuted_tests)},
            )
        )
    elif len(diff.newly_failing) > 0 or len(diff.newly_errored) > 0 or upg_res.install_exit_code != 0:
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
                    f"Sandbox run detected issues (install_exit={upg_res.install_exit_code}, "
                    f"newly_failing={len(diff.newly_failing)}, newly_errored={len(diff.newly_errored)}). "
                    "Review failure findings before upgrading."
                ),
                trade_offs={"regression_detected": True},
            )
        )
    elif diff.comparison_status != "comparable":
        db.add(
            Recommendation(
                scenario_id=scenario.id,
                rank=1,
                plan_type="verification_incomplete",
                candidate_plan={"target_packages": scenario.target_packages},
                evidence_type=EvidenceType.OBSERVED,
                validation_status="incomplete",
                validation_test_run_id=upgraded_run.id if upgraded_run else None,
                rationale=diff.comparison_note or "Test suite comparison was incomplete; verify setup errors before approving.",
                trade_offs={"comparison_status": diff.comparison_status},
            )
        )
    db.flush()
    diff_ms = int((time.monotonic() - t0) * 1000)

    # Grounded investigation report (inferred)
    t0 = time.monotonic()
    if enable_llm_investigation:
        if progress_callback:
            progress_callback("generating_investigation_summary", 90)
        investigate_scenario_sync(db, scenario)
    investigation_ms = int((time.monotonic() - t0) * 1000)

    if progress_callback:
        progress_callback("saving_scenario", 96)
    sim_total_ms = int((time.monotonic() - t_sim_start) * 1000)
    upgrade_safety_status = (
        "safe_based_on_evidence"
        if obs_level == "low" and upg_res.install_exit_code == 0 and diff.comparison_status == "comparable"
        else "not_recommended"
        if obs_level == "critical" or len(diff.newly_failing) > 0 or len(diff.newly_errored) > 0
        else "verification_incomplete"
        if diff.comparison_status != "comparable"
        or target_osv_status != "available"
        else "safe_with_warnings"
    )
    existing_res = scenario.resolution_result or {}
    static_lvl = scenario.static_risk_level.value if scenario.static_risk_level else "unknown"
    score_delta_note = (
        f"Static pre-upgrade risk was {static_lvl}, while observed sandbox risk is {obs_level} "
        + (
            f"because both runs had {len(diff.preexisting_errors)} pre-existing test setup errors ({diff.comparison_note})."
            if diff.preexisting_errors and not diff.newly_failing and not diff.newly_errored
            else f"because {len(diff.newly_failing)} test(s) regressed and {len(diff.newly_errored)} setup error(s) appeared after the upgrade."
            if diff.newly_failing or diff.newly_errored
            else "because installation or collection failed."
            if upg_res.install_exit_code != 0 or getattr(upg_res, "discovery_status", "") == "collection_failed"
            else "matching full sandbox test verification."
        )
    )
    prev_dims = existing_res.get("risk_dimensions", {})
    updated_dims = {
        **(prev_dims if isinstance(prev_dims, dict) else {}),
        "observed_sandbox_risk": {
            "level": obs_level,
            "summary": obs_reasons[0]["summary"] if obs_reasons else "",
        },
        "test_regression_risk": {
            "comparison_status": diff.comparison_status,
            "newly_failing": len(diff.newly_failing),
            "newly_errored": len(diff.newly_errored),
            "preexisting_errors": len(diff.preexisting_errors),
            "preexisting_failures": len(diff.preexisting_failures),
            "unexecuted": len(diff.unexecuted_tests),
        },
        "vulnerability_risk": {
            **(
                prev_dims.get("vulnerability_risk", {})
                if isinstance(prev_dims.get("vulnerability_risk"), dict)
                else {}
            ),
            "target_scan_status": target_osv_status,
            "unresolved_high_crit_count": unresolved_hi_crit,
        },
        "score_change_explanation": score_delta_note,
    }
    scenario.resolution_result = {
        **existing_res,
        "risk_dimensions": updated_dims,
        "statuses": {
            "processing_status": "completed",
            "resolution_status": "complete" if existing_res.get("dry_run_success") else "incomplete",
            "baseline_execution_status": (
                getattr(base_res, "discovery_status", "discovered")
                if baseline_run is not None
                else "not_run"
            ),
            "upgraded_execution_status": getattr(upg_res, "discovery_status", "discovered"),
            "install_status": getattr(upg_res, "install_status", "completed" if upg_res.install_exit_code == 0 else "failed"),
            "comparison_status": diff.comparison_status,
            "comparison_note": diff.comparison_note,
            "upgrade_safety_status": upgrade_safety_status,
        },
        "test_comparison_summary": {
            "comparison_status": diff.comparison_status,
            "comparison_note": diff.comparison_note,
            "collection_changed": diff.collection_changed,
            "newly_failing_count": len(diff.newly_failing),
            "newly_errored_count": len(diff.newly_errored),
            "preexisting_failures_count": len(diff.preexisting_failures),
            "preexisting_errors_count": len(diff.preexisting_errors),
            "fixed_failures_count": len(diff.fixed_failures),
            "fixed_errors_count": len(diff.fixed_errors),
            "uncomparable_count": len(diff.uncomparable_tests),
            "unexecuted_count": len(diff.unexecuted_tests),
            "upgraded_error_categories": upg_error_categories,
        },
        "simulation_timing_ms": {
            "baseline_ms": baseline_ms,
            "upgraded_ms": upgraded_ms,
            "diff_ms": diff_ms,
            "investigation_ms": investigation_ms,
            "total_ms": sim_total_ms,
        },
    }
    logger.info(
        "Scenario simulation timings scenario=%s total_ms=%s baseline_ms=%s upgraded_ms=%s "
        "diff_ms=%s investigation_ms=%s",
        scenario.id,
        sim_total_ms,
        baseline_ms,
        upgraded_ms,
        diff_ms,
        investigation_ms,
    )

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
        env_metadata={
            "pip_freeze": res.pip_freeze,
            "install_exit_code": res.install_exit_code,
            "deselected_count": getattr(res, "deselected_count", 0),
            "timeout_occurred": getattr(res, "timeout_occurred", False),
            "install_status": getattr(res, "install_status", "completed" if res.install_exit_code == 0 else "failed"),
            "discovery_status": getattr(res, "discovery_status", "discovered"),
            "error_categories": getattr(res, "error_categories", []),
            "stdout_excerpt": sanitize_untrusted_text(getattr(res, "stdout_excerpt", ""), max_chars=4000),
            "stderr_excerpt": sanitize_untrusted_text(getattr(res, "stderr_excerpt", ""), max_chars=4000),
            "junit_xml_present": getattr(res, "junit_xml_present", False),
            "collected_count": len(getattr(res, "collected_nodeids", []) or []),
        },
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


def _simple_upgrade_result(
    *,
    scenario: UpgradeScenario,
    diff_summary: dict[str, Any],
    statuses: dict[str, Any],
    has_runs: bool,
) -> tuple[str, str, str]:
    """Map technical signals into a beginner-friendly status (never 'Safe' when incomplete)."""
    obs = scenario.observed_risk_level.value if scenario.observed_risk_level else None
    comp_status = str(diff_summary.get("comparison_status") or statuses.get("comparison_status") or ("comparable" if has_runs else "unavailable"))
    new_fail = int(diff_summary.get("newly_failing_count", 0))
    new_err = int(diff_summary.get("newly_errored_count", 0))
    pre_err = int(diff_summary.get("preexisting_errors_count", 0))
    resolution_result = scenario.resolution_result or {}
    conflicts = resolution_result.get("conflicts", [])

    if not has_runs:
        return (
            "Verification incomplete",
            "Automated test simulation has not run yet. Run the sandbox simulation before deciding.",
            "amber",
        )
    if new_fail > 0 or new_err > 0 or statuses.get("install_status") == "failed":
        return (
            "Not recommended",
            f"This upgrade introduced {new_fail} new test failure(s) and {new_err} new setup error(s) in the sandbox.",
            "rose",
        )
    if comp_status != "comparable" or pre_err > 0:
        return (
            "Verification incomplete",
            diff_summary.get("comparison_note")
            or f"Test comparison is incomplete ({pre_err} pre-existing setup error(s)), so safety cannot be fully verified.",
            "amber",
        )
    if conflicts or resolution_result.get("dry_run_success") is False:
        return (
            "Needs review",
            "Dependency resolution reported conflicts or could not verify the proposed package set. Review the resolver evidence before approving.",
            "amber",
        )
    target_osv_status = resolution_result.get("target_osv_status", "not_requested")
    if target_osv_status != "available":
        return (
            "Verification incomplete",
            f"Sandbox tests completed, but target-version OSV verification is {target_osv_status}. Security status cannot be fully confirmed.",
            "amber",
        )
    if obs == "medium":
        return (
            "Safe with warnings",
            "Comparable tests passed without new failures, but dependency warnings or unresolved advisories remain.",
            "amber",
        )
    if obs == "low" and comp_status == "comparable":
        return (
            "Safe based on available evidence",
            "All comparable tests passed after the upgrade with no new failures, conflicts, or critical advisories.",
            "emerald",
        )
    return (
        "Needs review",
        "Review static compatibility warnings and test findings with a developer before approving.",
        "amber",
    )


def build_partitioned_report(db: Session, scenario: UpgradeScenario) -> dict[str, Any]:
    """Build beginner-friendly executive summary + strictly partitioned technical evidence."""
    repo = db.get(Repository, scenario.repository_id)
    snap = db.get(Snapshot, scenario.base_snapshot_id)
    findings = list(db.scalars(select(Finding).where(Finding.scenario_id == scenario.id)).all())
    test_runs = list(db.scalars(select(TestRun).where(TestRun.scenario_id == scenario.id)).all())
    recs = list(
        db.scalars(
            select(Recommendation)
            .where(Recommendation.scenario_id == scenario.id)
            .order_by(Recommendation.rank)
        ).all()
    )
    snap_nodes = (
        list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all())
        if snap
        else []
    )
    node_ids = [n.id for n in snap_nodes]
    snap_vulns = (
        list(db.scalars(select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(node_ids))).all())
        if node_ids
        else []
    )

    observed = [f for f in findings if f.evidence_type == EvidenceType.OBSERVED]
    static = [f for f in findings if f.evidence_type == EvidenceType.STATIC]
    inferred = [f for f in findings if f.evidence_type == EvidenceType.INFERRED]

    res_data = scenario.resolution_result or {}
    statuses = res_data.get("statuses", {}) if isinstance(res_data, dict) else {}
    diff_summary = res_data.get("test_comparison_summary", {}) if isinstance(res_data, dict) else {}
    dep_diff = res_data.get("dependency_diff", {}) if isinstance(res_data, dict) else {}
    transitions = res_data.get("package_transitions", []) if isinstance(res_data, dict) else []
    risk_dims = res_data.get("risk_dimensions", {}) if isinstance(res_data, dict) else {}

    by_role = {r.run_role: r for r in test_runs}
    base_tr = by_role.get("baseline")
    upg_tr = by_role.get("upgraded")

    result_label, result_reason, result_tone = _simple_upgrade_result(
        scenario=scenario,
        diff_summary=diff_summary,
        statuses=statuses,
        has_runs=bool(test_runs),
    )

    direct_count = sum(1 for n in snap_nodes if n.is_direct)
    transitive_count = max(0, len(snap_nodes) - direct_count)
    outdated_count = sum(
        1
        for n in snap_nodes
        if compute_outdated_status(n.resolved_version, n.pypi_metadata)[1]
    )
    vuln_pkg_count = len({v.package_name for v in snap_vulns})
    unresolved_count = int((snap.stats or {}).get("unresolved_count", 0)) if snap else 0

    if transitions:
        pkg_before = "; ".join(
            f"{item.get('package', 'package')} {item.get('current_version') or 'unpinned / unknown'}"
            for item in transitions
            if isinstance(item, dict)
        )
        pkg_after = "; ".join(
            f"{item.get('package', 'package')} {item.get('proposed_version') or 'unresolved'}"
            for item in transitions
            if isinstance(item, dict)
        )
    else:
        pkg_before = "Current versions unavailable"
        pkg_after = ", ".join(f"{k} {v}" for k, v in scenario.target_packages.items())
    proposed_vulns = res_data.get("proposed_vulnerabilities", [])
    resolved_vulns = int(res_data.get("resolved_vulns_count", 0))
    after_vuln_count = max(0, len(snap_vulns) - resolved_vulns + len(proposed_vulns))

    if any(key in dep_diff for key in ("added", "removed", "upgraded", "downgraded", "unchanged")):
        total_after_deps = (
            len(dep_diff.get("added", []))
            + len(dep_diff.get("upgraded", []))
            + len(dep_diff.get("downgraded", []))
            + len(dep_diff.get("unchanged", []))
        )
    else:
        total_after_deps = len(snap_nodes)

    upgrade_overview = [
        {"item": "Package version", "before": str(pkg_before), "after": str(pkg_after)},
        {"item": "Vulnerabilities", "before": str(len(snap_vulns)), "after": str(after_vuln_count)},
        {"item": "Dependencies", "before": str(len(snap_nodes)), "after": str(total_after_deps)},
        {
            "item": "Test failures",
            "before": str(base_tr.failed_count) if base_tr else "Not run",
            "after": str(upg_tr.failed_count) if upg_tr else "Not run",
        },
        {
            "item": "Test setup errors",
            "before": str(base_tr.error_count) if base_tr else "Not run",
            "after": str(upg_tr.error_count) if upg_tr else "Not run",
        },
        {
            "item": "Risk level",
            "before": scenario.static_risk_level.value if scenario.static_risk_level else "Unknown",
            "after": scenario.observed_risk_level.value if scenario.observed_risk_level else "Pending sandbox",
        },
    ]

    sec_groups: dict[str, list[dict[str, Any]]] = {"critical": [], "high": [], "medium": [], "low": []}
    node_ver_map = {n.name: n.resolved_version for n in snap_nodes}
    for v in snap_vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        bucket = sev if sev in sec_groups else "medium"
        fixed_txt = ", ".join(v.fixed_versions[:3]) if v.fixed_versions else "Not yet listed"
        sec_groups[bucket].append(
            {
                "package_name": v.package_name,
                "installed_version": node_ver_map.get(v.package_name) or "unknown",
                "fixed_version": fixed_txt,
                "severity": bucket,
                "advisory_id": v.advisory_id,
                "explanation": v.summary or "Security advisory reported by OSV.",
                "recommended_action": (
                    f"Update {v.package_name} to {fixed_txt}"
                    if v.fixed_versions
                    else f"Review advisory {v.advisory_id} and monitor for a patched release"
                ),
            }
        )

    next_steps: list[str] = []
    if not test_runs:
        next_steps.append("Run the isolated sandbox simulation to verify real test behavior before upgrading.")
    if int(diff_summary.get("preexisting_errors_count", 0)) > 0:
        next_steps.append("Fix the project's test setup configuration (such as missing test fixtures or plugins) and rerun the simulation.")
    if unresolved_count > 0:
        next_steps.append("Review unresolved dependencies so the complete dependency tree can be verified.")
    if int(diff_summary.get("newly_failing_count", 0)) > 0 or int(diff_summary.get("newly_errored_count", 0)) > 0:
        next_steps.append("Investigate tests that started failing after this upgrade and adjust application code or constraints.")
    if (res_data.get("target_osv_status") or "not_requested") != "available":
        next_steps.append("Re-run target-version vulnerability verification with network access before treating the upgrade as security-verified.")
    if len(sec_groups["critical"]) + len(sec_groups["high"]) > 0:
        next_steps.append("Update critical and high-risk vulnerable packages to patched versions.")
    if result_label == "Safe based on available evidence":
        next_steps.append("Request human approval in Governance & Approvals to proceed cleanly.")
    elif not next_steps:
        next_steps.append("Review the findings below and request human review when ready.")

    exec_sentence = (
        f"Your repository contains {len(snap_nodes)} dependencies ({direct_count} direct, {transitive_count} transitive). "
        f"We found {vuln_pkg_count} vulnerable package(s), {outdated_count} outdated package(s), "
        f"and {unresolved_count} unresolved dependency item(s). "
        f"{result_reason}"
    )

    structured_report = {
        "executive_summary": {
            "repository_name": repo.name if repo else "Repository",
            "analysis_date": (scenario.completed_at or scenario.created_at).isoformat(),
            "overall_status": result_label,
            "summary": exec_sentence,
            "total_dependencies": len(snap_nodes),
            "direct_dependencies": direct_count,
            "transitive_dependencies": transitive_count,
            "vulnerable_dependencies": vuln_pkg_count,
            "outdated_dependencies": outdated_count,
            "unresolved_dependencies": unresolved_count,
            "upgrade_recommendation": result_label,
        },
        "upgrade_overview": upgrade_overview,
        "upgrade_result": {
            "status": result_label,
            "reason": result_reason,
            "tone": result_tone,
        },
        "dependency_changes": {
            "added": dep_diff.get("added", []),
            "updated": dep_diff.get("upgraded", []),
            "removed": dep_diff.get("removed", []),
            "downgraded": dep_diff.get("downgraded", []),
            "unchanged_count": len(dep_diff.get("unchanged", [])),
        },
        "security_findings": sec_groups,
        "test_results": {
            "comparison_status": diff_summary.get("comparison_status", "comparable" if test_runs else "unavailable"),
            "comparison_note": diff_summary.get("comparison_note", ""),
            "baseline": (
                {
                    "passed": base_tr.passed_count,
                    "failed": base_tr.failed_count,
                    "errors": base_tr.error_count,
                    "skipped": base_tr.skipped_count,
                    "deselected": (base_tr.env_metadata or {}).get("deselected_count", 0),
                    "not_executed": len(base_tr.unexecuted_tests or []),
                }
                if base_tr
                else None
            ),
            "upgraded": (
                {
                    "passed": upg_tr.passed_count,
                    "failed": upg_tr.failed_count,
                    "errors": upg_tr.error_count,
                    "skipped": upg_tr.skipped_count,
                    "deselected": (upg_tr.env_metadata or {}).get("deselected_count", 0),
                    "not_executed": len(upg_tr.unexecuted_tests or []),
                }
                if upg_tr
                else None
            ),
            "error_categories": (upg_tr.env_metadata or {}).get("error_categories", []) if upg_tr else [],
        },
        "recommended_next_steps": next_steps,
        "risk_dimensions": risk_dims,
        "statuses": statuses,
    }

    md_lines = [
        f"# Dependency Upgrade Report: {scenario.name}",
        "",
        "### Executive Summary",
        exec_sentence,
        f"- **Repository:** {repo.name if repo else 'Repository'}",
        f"- **Upgrade Result:** **{result_label}** — {result_reason}",
        f"- **Targets:** {', '.join(f'{k} {v}'.strip() for k, v in scenario.target_packages.items())}",
        "",
        "### Upgrade Overview",
        "| Check | Before | After |",
        "|---|---|---|",
        *[f"| {row['item']} | {row['before']} | {row['after']} |" for row in upgrade_overview],
        "",
        "### Recommended Next Steps",
        *[f"- {step}" for step in next_steps],
        "",
        "---",
        "## 1. Observed Sandbox Evidence",
    ]
    if not test_runs:
        md_lines.append("- Sandbox tests have not been executed for this scenario yet.")
    for tr in test_runs:
        desel = (tr.env_metadata or {}).get("deselected_count", 0)
        md_lines.append(
            f"- **{tr.run_role.title()} TestRun** (`{tr.container_image}`, exit={tr.exit_code}): "
            f"{tr.passed_count} passed, {tr.failed_count} failed, {tr.error_count} errors, "
            f"{tr.skipped_count} skipped, {desel} deselected, {len(tr.unexecuted_tests)} omitted"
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
        "structured_report": structured_report,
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
