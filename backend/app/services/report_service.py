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


def _risk_counts_from_vulns(vulns: list[VulnerabilityRecord], outdated_count: int) -> dict[str, int]:
    counts = {"critical": 0, "high": 0, "medium": 0, "low": 0}
    for v in vulns:
        sev = (v.severity.value if hasattr(v.severity, "value") else str(v.severity)).lower()
        if sev in counts:
            counts[sev] += 1
        else:
            counts["medium"] += 1
    if outdated_count > 0:
        counts["low"] += outdated_count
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

    risk_dist = _risk_counts_from_vulns(vulns, len(outdated_items))
    direct_count = sum(1 for n in nodes if n.is_direct)
    transitive_count = len(nodes) - direct_count
    osv_status = str((snap.stats or {}).get("vulnerability_data_status", "unknown"))
    generated_at = datetime.now(UTC).isoformat()

    md = [
        f"# Repository Risk Report — {repo.name}",
        f"- **Generated At:** {generated_at}",
        f"- **Source:** {repo.source_type} (`{repo.source_uri}`)",
        f"- **Python Version:** {repo.python_version} • **Test Command:** `{repo.test_command}`",
        f"- **Latest Snapshot:** `{snap.commit_sha[:12]}` ({snap.commit_message or 'Snapshot'})",
        f"- **OSV Scan Status:** `{osv_status}`",
        "",
        "## 1. Dependency Summary",
        f"- Total Resolved Packages: **{len(nodes)}** ({direct_count} direct, {transitive_count} transitive)",
        f"- Outdated Direct Packages: **{len(outdated_items)}**",
        f"- Risk Distribution (Vulnerabilities + Outdated): Critical={risk_dist['critical']}, High={risk_dist['high']}, Medium={risk_dist['medium']}, Low={risk_dist['low']}",
        "",
        "## 2. Vulnerability Findings",
    ]
    if not vulns:
        if osv_status == "available":
            md.append("- No known OSV advisories matched resolved packages in this snapshot.")
        else:
            md.append(f"- OSV scan status was `{osv_status}`; vulnerability absence cannot be verified.")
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
            f"- `{item['package_name']}`: current `{item['current_version']}` -> latest `{item['latest_version']}`"
        )

    md.append("")
    md.append("## 4. Upgrade Scenarios & Recommendations")
    if not scenarios:
        md.append("- No upgrade scenarios have been created for this repository yet.")
    for sc in scenarios:
        st = sc.status.value if hasattr(sc.status, "value") else str(sc.status)
        s_risk = sc.static_risk_level.value if sc.static_risk_level else "—"
        o_risk = sc.observed_risk_level.value if sc.observed_risk_level else "not run"
        md.append(
            f"- **{sc.name}** (`{st}`): targets `{sc.target_packages}`, static=`{s_risk}`, observed=`{o_risk}`"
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
        },
        "risk_distribution": risk_dist,
        "vulnerability_count": len(vulns),
        "outdated_packages": outdated_items,
        "scenario_count": len(scenarios),
        "generated_at": generated_at,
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
    portfolio_risk = _risk_counts_from_vulns(vulns, total_outdated)
    direct_total = sum(1 for n in nodes if n.is_direct)
    completed_scenarios = [
        sc
        for sc in scenarios
        if (sc.status.value if hasattr(sc.status, "value") else str(sc.status)) == "completed"
    ]
    generated_at = datetime.now(UTC).isoformat()

    md = [
        "# Portfolio Dependency & Risk Report",
        f"- **Generated At:** {generated_at}",
        f"- **Owner:** {owner.full_name} ({owner.email})",
        f"- **Total Repositories:** {len(repos)} ({len(latest_by_repo)} with snapshots)",
        f"- **Dependencies Analyzed:** {len(nodes)} total ({direct_total} direct, {len(nodes) - direct_total} transitive)",
        f"- **Outdated Packages:** {total_outdated}",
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
        "vulnerability_count": len(vulns),
        "risk_distribution": portfolio_risk,
        "repository_comparison": repo_comparison,
        "completed_scenarios": len(completed_scenarios),
        "generated_at": generated_at,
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
