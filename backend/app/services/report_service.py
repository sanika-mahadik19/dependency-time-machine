from __future__ import annotations

import hashlib
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.analyzers.pypi_client import compute_outdated_status
from app.models.analysis import VulnerabilityRecord
from app.models.auth import User
from app.models.governance import GeneratedReport
from app.models.graph import PackageNode
from app.models.repository import Repository, Snapshot
from app.models.simulation import Recommendation, UpgradeScenario


def _risk_counts_from_vulns(vulns: list[VulnerabilityRecord]) -> dict[str, int]:
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if sev in counts:
            counts[sev] += 1
        else:
            counts["medium"] += 1
    return counts


def _latest_snapshot_for_repo(db: Session, repo_id: UUID) -> Snapshot | None:
    return db.scalar(
        select(Snapshot)
        .where(Snapshot.repository_id == repo_id)
        .order_by(Snapshot.created_at.desc())
        .limit(1)
    )


def generate_repository_risk_report(
    db: Session,
    *,
    owner: User,
    repo: Repository,
) -> GeneratedReport:
    """Build and persist an evidence-backed Risk Report for a single repository."""
    snap = _latest_snapshot_for_repo(db, repo.id)
    if snap is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate report: repository has no ingested snapshots yet.",
        )

    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id == snap.id)).all())
    node_ids = [n.id for n in nodes]
    vulns = (
        list(
            db.scalars(
                select(VulnerabilityRecord)
                .where(VulnerabilityRecord.package_node_id.in_(node_ids))
                .order_by(VulnerabilityRecord.package_name, VulnerabilityRecord.advisory_id)
            ).all()
        )
        if node_ids
        else []
    )
    outdated_items: list[dict] = []
    for n in nodes:
        latest_ver, is_outdated = compute_outdated_status(n.resolved_version, n.pypi_metadata)
        if is_outdated:
            outdated_items.append(
                {
                    "package_name": n.name,
                    "current_version": n.resolved_version,
                    "latest_version": latest_ver,
                    "is_direct": n.is_direct,
                }
            )

    scenarios = list(
        db.scalars(
            select(UpgradeScenario)
            .where(UpgradeScenario.repository_id == repo.id)
            .order_by(UpgradeScenario.created_at.desc())
        ).all()
    )
    scenario_ids = [s.id for s in scenarios]
    recs = (
        list(
            db.scalars(
                select(Recommendation)
                .where(Recommendation.scenario_id.in_(scenario_ids))
                .order_by(Recommendation.rank)
            ).all()
        )
        if scenario_ids
        else []
    )

    risk_dist = _risk_counts_from_vulns(vulns)
    direct_count = sum(1 for n in nodes if n.is_direct)
    transitive_count = len(nodes) - direct_count
    osv_status = str((snap.stats or {}).get("vulnerability_data_status", "unknown"))
    unresolved_count = int((snap.stats or {}).get("unresolved_count", 0))
    resolution_ok = (snap.stats or {}).get("resolution_success") is True and unresolved_count == 0
    vulnerable_pkg_count = len({v.package_name for v in vulns})
    generated_at = datetime.now(UTC).isoformat()

    if not resolution_ok or osv_status != "available":
        overall_health = "Verification incomplete"
        health_reason = (
            "Dependency resolution or vulnerability scanning was incomplete, so missing findings cannot guarantee full safety."
        )
    elif risk_dist["critical"] > 0 or risk_dist["high"] > 0:
        overall_health = "Needs review"
        health_reason = (
            f"Found {risk_dist['critical'] + risk_dist['high']} high or critical security issue(s) that should be updated."
        )
    elif outdated_items:
        overall_health = "Safe with warnings"
        health_reason = f"No known critical/high vulnerabilities, though {len(outdated_items)} package(s) have newer versions."
    else:
        overall_health = "Safe based on available evidence"
        health_reason = "All analyzed dependencies resolved cleanly with no known OSV vulnerabilities."

    exec_sentence = (
        f"Your repository contains {len(nodes)} dependencies ({direct_count} direct, {transitive_count} transitive). "
        f"We found {vulnerable_pkg_count} vulnerable package(s), {len(outdated_items)} outdated package(s), and "
        f"{unresolved_count} unresolved package(s). {health_reason}"
    )

    sec_findings_grouped = {"critical": [], "high": [], "medium": [], "low": []}
    node_ver = {n.name: n.resolved_version for n in nodes}
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        bucket = sev if sev in sec_findings_grouped else "medium"
        fixed_str = ", ".join(v.fixed_versions[:3]) if v.fixed_versions else "None reported"
        sec_findings_grouped[bucket].append(
            {
                "package_name": v.package_name,
                "installed_version": node_ver.get(v.package_name) or "unknown",
                "fixed_version": fixed_str,
                "severity": bucket,
                "advisory_id": v.advisory_id,
                "explanation": v.summary or "Security advisory reported by OSV.",
                "recommended_action": (
                    f"Upgrade {v.package_name} to {fixed_str}"
                    if v.fixed_versions
                    else f"Review advisory {v.advisory_id} for mitigation steps"
                ),
            }
        )

    next_steps: list[str] = []
    if not resolution_ok:
        next_steps.append("Review unresolved dependencies or unsupported manifest warnings in Repository Details.")
    if osv_status != "available":
        next_steps.append("Re-run analysis with network access to complete OSV vulnerability verification.")
    if risk_dist["critical"] + risk_dist["high"] > 0:
        next_steps.append("Create an Upgrade Scenario to test updating high/critical vulnerable packages.")
    if outdated_items:
        next_steps.append("Inspect outdated direct packages and evaluate compatibility before upgrading.")
    if not next_steps:
        next_steps.append("Continue monitoring future commits for new advisories or dependency updates.")

    md = [
        f"# Repository Risk Report — {repo.name}",
        "",
        "## Executive Summary",
        exec_sentence,
        f"- **Overall Status:** {overall_health}",
        f"- **Analyzed On:** {generated_at[:19].replace('T', ' ')} UTC",
        f"- **Source:** {repo.source_type} (`{repo.source_uri}`)",
        "",
        "## 1. Dependency Summary",
        f"- Total Analyzed Dependencies: **{len(nodes)}** ({direct_count} direct, {transitive_count} transitive)",
        f"- Outdated Dependencies: **{len(outdated_items)}**",
        f"- Unresolved Dependencies: **{unresolved_count}**",
        f"- Security Risk Counts: Critical={risk_dist['critical']}, High={risk_dist['high']}, Medium={risk_dist['medium']}, Low={risk_dist['low']}",
        "",
        "## 2. Security Findings",
    ]
    if not vulns:
        if osv_status == "available" and resolution_ok:
            md.append("- No known security vulnerabilities matched your resolved packages.")
        else:
            md.append(f"- Vulnerability verification is incomplete (`{osv_status}`); absence of findings cannot be guaranteed.")
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).upper()
        fixed = ", ".join(v.fixed_versions) if v.fixed_versions else "None reported"
        md.append(f"- **[{sev}] {v.package_name} ({v.advisory_id})**: {v.summary} | Fixed in: `{fixed}`")

    md.append("")
    md.append("## 3. Outdated Dependencies")
    if not outdated_items:
        md.append("- No outdated packages detected in cached PyPI metadata.")
    for item in outdated_items:
        md.append(
            f"- `{item['package_name']}`: installed `{item['current_version']}` -> latest `{item['latest_version']}`"
        )

    md.append("")
    md.append("## 4. Upgrade Scenarios & Recommended Next Steps")
    for step in next_steps:
        md.append(f"- **Next Step:** {step}")
    if not scenarios:
        md.append("- No upgrade scenarios have been created for this repository yet.")
    for sc in scenarios:
        st = sc.status.value if hasattr(sc.status, "value") else str(sc.status)
        s_risk = sc.static_risk_level.value if sc.static_risk_level else "—"
        o_risk = sc.observed_risk_level.value if sc.observed_risk_level else "not run"
        md.append(
            f"- **{sc.name}** (`{st}`): targets `{', '.join(f'{k} {v}' for k, v in sc.target_packages.items())}`, initial risk=`{s_risk}`, sandbox result=`{o_risk}`"
        )
    for rec in recs[:6]:
        md.append(f"  - Recommendation #{rec.rank} ({rec.validation_status}): {rec.rationale}")

    markdown = "\n".join(md)
    payload_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    report_data = {
        "repository": {
            "id": str(repo.id),
            "name": repo.name,
            "source_type": repo.source_type,
            "source_uri": repo.source_uri,
            "python_version": repo.python_version,
        },
        "snapshot": {
            "id": str(snap.id),
            "commit_sha": snap.commit_sha,
            "osv_status": osv_status,
        },
        "dependency_summary": {
            "total": len(nodes),
            "direct": direct_count,
            "transitive": transitive_count,
            "outdated": len(outdated_items),
            "unresolved": unresolved_count,
        },
        "risk_distribution": risk_dist,
        "vulnerability_count": len(vulns),
        "outdated_packages": outdated_items,
        "scenario_count": len(scenarios),
        "generated_at": generated_at,
        "structured_report": {
            "executive_summary": {
                "repository_name": repo.name,
                "analysis_date": generated_at,
                "overall_status": overall_health,
                "summary": exec_sentence,
                "total_dependencies": len(nodes),
                "direct_dependencies": direct_count,
                "transitive_dependencies": transitive_count,
                "vulnerable_dependencies": vulnerable_pkg_count,
                "outdated_dependencies": len(outdated_items),
                "unresolved_dependencies": unresolved_count,
                "upgrade_recommendation": overall_health,
            },
            "security_findings": sec_findings_grouped,
            "recommended_next_steps": next_steps,
        },
    }

    row = GeneratedReport(
        owner_id=owner.id,
        report_type="repository",
        repository_id=repo.id,
        title=f"Repository Risk Report: {repo.name}",
        status="completed",
        payload_hash=payload_hash,
        markdown=markdown,
        report_data=report_data,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row


def generate_portfolio_risk_report(db: Session, *, owner: User) -> GeneratedReport:
    """Build and persist one combined Risk Report across all repositories owned by the user."""
    repo_stmt = select(Repository)
    if owner.role != "admin":
        repo_stmt = repo_stmt.where(Repository.owner_id == owner.id)
    repos = list(db.scalars(repo_stmt.order_by(Repository.created_at.desc())).all())
    if not repos:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate portfolio report: no repositories registered yet.",
        )

    repo_ids = [r.id for r in repos]
    snapshots = list(
        db.scalars(
            select(Snapshot)
            .where(Snapshot.repository_id.in_(repo_ids))
            .order_by(Snapshot.created_at.desc())
        ).all()
    )
    latest_by_repo: dict[UUID, Snapshot] = {}
    for s in snapshots:
        if s.repository_id not in latest_by_repo:
            latest_by_repo[s.repository_id] = s
    if not latest_by_repo:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Cannot generate portfolio report: none of your repositories have ingested snapshots yet.",
        )

    latest_snap_ids = [s.id for s in latest_by_repo.values()]
    nodes = list(db.scalars(select(PackageNode).where(PackageNode.snapshot_id.in_(latest_snap_ids))).all())
    node_ids = [n.id for n in nodes]
    vulns = (
        list(
            db.scalars(
                select(VulnerabilityRecord).where(VulnerabilityRecord.package_node_id.in_(node_ids))
            ).all()
        )
        if node_ids
        else []
    )
    scenarios = list(
        db.scalars(
            select(UpgradeScenario).where(UpgradeScenario.repository_id.in_(repo_ids))
        ).all()
    )

    vulns_by_node: dict[UUID, list[VulnerabilityRecord]] = {}
    for v in vulns:
        if v.package_node_id:
            vulns_by_node.setdefault(v.package_node_id, []).append(v)

    nodes_by_snap: dict[UUID, list[PackageNode]] = {}
    for n in nodes:
        nodes_by_snap.setdefault(n.snapshot_id, []).append(n)

    repo_comparison: list[dict] = []
    total_outdated = 0
    for repo in repos:
        snap = latest_by_repo.get(repo.id)
        snap_nodes = nodes_by_snap.get(snap.id, []) if snap else []
        snap_vulns: list[VulnerabilityRecord] = []
        snap_outdated = 0
        for n in snap_nodes:
            snap_vulns.extend(vulns_by_node.get(n.id, []))
            _, is_outdated = compute_outdated_status(n.resolved_version, n.pypi_metadata)
            if is_outdated:
                snap_outdated += 1
        total_outdated += snap_outdated
        crit_high = sum(
            1
            for v in snap_vulns
            if (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
            in {"critical", "high"}
        )
        repo_comparison.append(
            {
                "repository_id": str(repo.id),
                "name": repo.name,
                "dependencies": len(snap_nodes),
                "outdated": snap_outdated,
                "vulnerabilities": len(snap_vulns),
                "critical_high": crit_high,
            }
        )

    repo_comparison.sort(
        key=lambda item: (item["critical_high"], item["vulnerabilities"], item["outdated"]),
        reverse=True,
    )
    portfolio_risk = _risk_counts_from_vulns(vulns)
    direct_total = sum(1 for n in nodes if n.is_direct)
    completed_scenarios = [
        sc
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status)) == "completed"
    ]
    generated_at = datetime.now(UTC).isoformat()
    unresolved_total = sum(int((s.stats or {}).get("unresolved_count", 0)) for s in latest_by_repo.values())
    incomplete_osv_repos = sum(
        1
        for s in latest_by_repo.values()
        if (s.stats or {}).get("vulnerability_data_status") != "available"
    )
    incomplete_resolution_repos = sum(
        1
        for s in latest_by_repo.values()
        if (s.stats or {}).get("resolution_success") is not True
        or int((s.stats or {}).get("unresolved_count", 0)) > 0
    )
    missing_snapshot_repos = len(repos) - len(latest_by_repo)
    vuln_pkg_total = len({v.package_name for v in vulns})
    portfolio_status = (
        "Needs review"
        if portfolio_risk["critical"] + portfolio_risk["high"] > 0
        else "Verification incomplete"
        if incomplete_osv_repos > 0
        or incomplete_resolution_repos > 0
        or missing_snapshot_repos > 0
        else "Safe with warnings"
        if total_outdated > 0
        else "Safe based on available evidence"
    )
    portfolio_sentence = (
        f"Across {len(repos)} repository(s), you have {len(nodes)} dependencies ({direct_total} direct, {len(nodes) - direct_total} transitive), "
        f"{vuln_pkg_total} vulnerable package(s), {total_outdated} outdated package(s), and {unresolved_total} unresolved dependency item(s). "
        f"Vulnerability verification is incomplete for {incomplete_osv_repos} repository(s), dependency resolution is incomplete for {incomplete_resolution_repos}, and {missing_snapshot_repos} repository(s) have no snapshot."
    )

    md = [
        "# Portfolio Dependency & Risk Report",
        f"- **Generated At:** {generated_at}",
        f"- **Owner:** {owner.full_name} ({owner.email})",
        f"- **Total Repositories:** {len(repos)} ({len(latest_by_repo)} with snapshots)",
        f"- **Repositories Without Snapshots:** {missing_snapshot_repos}",
        f"- **Dependencies Analyzed:** {len(nodes)} total ({direct_total} direct, {len(nodes) - direct_total} transitive)",
        f"- **Outdated Packages:** {total_outdated}",
        f"- **Incomplete OSV Scans:** {incomplete_osv_repos}",
        f"- **Incomplete Dependency Resolution:** {incomplete_resolution_repos}",
        f"- **Portfolio Risk Summary:** Critical={portfolio_risk['critical']}, High={portfolio_risk['high']}, Medium={portfolio_risk['medium']}, Low={portfolio_risk['low']}",
        "",
        "## 1. Repository Risk Ranking",
    ]
    for item in repo_comparison:
        md.append(
            f"- **{item['name']}**: {item['dependencies']} deps, {item['vulnerabilities']} CVEs "
            f"({item['critical_high']} critical/high), {item['outdated']} outdated"
        )

    md.append("")
    md.append("## 2. Highest-Severity Vulnerabilities")
    if not vulns:
        md.append("- No OSV advisories recorded across latest snapshots.")
    for v in vulns[:20]:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).upper()
        md.append(f"- **[{sev}] {v.package_name} ({v.advisory_id})**: {v.summary}")

    md.append("")
    md.append("## 3. Completed Upgrade Scenarios")
    if not completed_scenarios:
        md.append("- No completed sandbox upgrade scenarios recorded yet.")
    for sc in completed_scenarios[:15]:
        s_risk = sc.static_risk_level.value if sc.static_risk_level else "—"
        o_risk = sc.observed_risk_level.value if sc.observed_risk_level else "—"
        md.append(f"- **{sc.name}**: targets `{sc.target_packages}`, static=`{s_risk}`, observed=`{o_risk}`")

    markdown = "\n".join(md)
    payload_hash = hashlib.sha256(markdown.encode("utf-8")).hexdigest()
    report_data = {
        "repository_count": len(repos),
        "total_dependencies": len(nodes),
        "direct_dependencies": direct_total,
        "transitive_dependencies": len(nodes) - direct_total,
        "outdated_packages": total_outdated,
        "incomplete_osv_repositories": incomplete_osv_repos,
        "incomplete_resolution_repositories": incomplete_resolution_repos,
        "repositories_without_snapshots": missing_snapshot_repos,
        "vulnerability_count": len(vulns),
        "risk_distribution": portfolio_risk,
        "repository_comparison": repo_comparison,
        "completed_scenarios": len(completed_scenarios),
        "generated_at": generated_at,
        "structured_report": {
            "executive_summary": {
                "repository_name": f"Portfolio ({len(repos)} repositories)",
                "analysis_date": generated_at,
                "overall_status": portfolio_status,
                "summary": portfolio_sentence,
                "total_dependencies": len(nodes),
                "direct_dependencies": direct_total,
                "transitive_dependencies": len(nodes) - direct_total,
                "vulnerable_dependencies": vuln_pkg_total,
                "outdated_dependencies": total_outdated,
                "unresolved_dependencies": unresolved_total,
                "upgrade_recommendation": portfolio_status,
            },
            "recommended_next_steps": [
                "Review repositories ranked highest by critical/high vulnerabilities first.",
                "Run upgrade simulations in isolated sandboxes before approving updates.",
                *(
                    ["Re-run vulnerability scans and resolve remaining dependencies before treating the portfolio as fully verified."]
                    if incomplete_osv_repos > 0 or incomplete_resolution_repos > 0
                    or missing_snapshot_repos > 0
                    else []
                ),
            ],
        },
    }

    row = GeneratedReport(
        owner_id=owner.id,
        report_type="portfolio",
        repository_id=None,
        title=f"Portfolio Risk Report ({len(repos)} repositories)",
        status="completed",
        payload_hash=payload_hash,
        markdown=markdown,
        report_data=report_data,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return row
