from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.core.deps import (
    get_current_user,
    require_repository_access,
    require_scenario_access,
)
from app.db.session import get_db
from app.models.analysis import Finding
from app.models.auth import User
from app.models.governance import Approval, AuditLog, Job
from app.models.repository import EvidenceType, Repository, Severity
from app.models.simulation import Recommendation, TestRun, UpgradeScenario
from app.sandbox_runner.junit_parser import diff_test_suites
from app.schemas.common import JobAcceptedResponse
from app.schemas.scenario import (
    FindingDTO,
    ScenarioCreateRequest,
    ScenarioDetail,
    ScenarioRunRequest,
    ScenarioSummary,
)
from app.services.scenario_service import (
    build_partitioned_report,
    create_upgrade_scenario,
    investigate_scenario_sync,
    record_approval,
)
from app.workers.celery_app import is_broker_reachable
from app.workers.tasks import run_simulation_task

router = APIRouter()


class ApprovalCreateRequest(BaseModel):
    action: str = Field(pattern="^(create_branch|push_commit|publish_pr_comment|update_pr)$")
    target_ref: str = Field(min_length=1, max_length=255)
    confirm_payload_hash: str = Field(min_length=64, max_length=64)
    reviewer_comment: str = Field(default="", max_length=2000)


class ApprovalDecisionRequest(BaseModel):
    reviewer_comment: str = Field(default="", max_length=2000)


def _reviewer_identity(
    x_dtm_reviewer: str | None = Header(default=None),
) -> str:
    """Validate explicit reviewer allowlist header when used by non-session callers."""
    settings = get_settings()
    actor = (x_dtm_reviewer or "").strip()
    allowlist = {value.strip() for value in settings.approval_reviewer_allowlist if value.strip()}
    if not actor:
        if settings.app_env == "production":
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="A reviewer identity header is required.",
            )
        actor = "local-reviewer"
    if allowlist and actor not in allowlist:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Reviewer identity is not authorized.",
        )
    return actor


def _require_reviewer_role(current_user: User) -> str:
    if current_user.role == "viewer":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Viewer accounts cannot submit approval decisions.",
        )
    return current_user.email


def _user_repos(db: Session, current_user: User) -> dict[UUID, Repository]:
    stmt = select(Repository)
    if current_user.role != "admin":
        stmt = stmt.where(Repository.owner_id == current_user.id)
    repos = db.scalars(stmt.order_by(Repository.created_at.desc())).all()
    return {r.id: r for r in repos}


@router.get("/scenarios")
def list_portfolio_scenarios(
    repo_id: UUID | None = Query(None),
    status_filter: str | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """List upgrade scenarios across all repositories owned by the authenticated user."""
    repo_map = _user_repos(db, current_user)
    if not repo_map:
        return []
    target_repo_ids = [repo_id] if repo_id and repo_id in repo_map else list(repo_map.keys())
    if repo_id and repo_id not in repo_map:
        require_repository_access(db, repo_id, current_user)

    scenarios = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id.in_(target_repo_ids))
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    if not scenarios:
        return []

    scenario_ids = [s.id for s in scenarios]
    finding_counts = {
        sid: int(cnt)
        for sid, cnt in db.execute(
            select(Finding.scenario_id, func.count())
            .where(Finding.scenario_id.in_(scenario_ids))
            .group_by(Finding.scenario_id)
        ).all()
    }
    latest_approvals: dict[UUID, Approval] = {}
    for app_row in db.scalars(
        select(Approval)
        .where(Approval.scenario_id.in_(scenario_ids))
        .order_by(Approval.approved_at.desc())
    ).all():
        if app_row.scenario_id not in latest_approvals:
            latest_approvals[app_row.scenario_id] = app_row

    items: list[dict] = []
    wanted_status = status_filter.strip().lower() if status_filter else None
    for s in scenarios:
        st_val = s.status.value if hasattr(s.status, "value") else str(s.status)
        if wanted_status and st_val.lower() != wanted_status:
            continue
        repo = repo_map.get(s.repository_id)
        latest_app = latest_approvals.get(s.id)
        items.append(
            {
                "id": str(s.id),
                "repository_id": str(s.repository_id),
                "repository_name": repo.name if repo else "",
                "base_snapshot_id": str(s.base_snapshot_id),
                "name": s.name,
                "status": st_val,
                "target_packages": s.target_packages,
                "static_risk_level": s.static_risk_level.value if s.static_risk_level else None,
                "static_risk_score": s.static_risk_score,
                "observed_risk_level": s.observed_risk_level.value if s.observed_risk_level else None,
                "findings_count": finding_counts.get(s.id, 0),
                "approval_status": latest_app.status if latest_app else "pending",
                "created_at": s.created_at.isoformat(),
                "completed_at": s.completed_at.isoformat() if s.completed_at else None,
            }
        )
    return items


@router.get("/reports")
def list_portfolio_reports(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    """List partitioned evidence reports across the user's upgrade scenarios."""
    repo_map = _user_repos(db, current_user)
    if not repo_map:
        return []
    scenarios = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id.in_(list(repo_map.keys())))
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    if not scenarios:
        return []
    scenario_ids = [s.id for s in scenarios]
    runs = db.scalars(select(TestRun).where(TestRun.scenario_id.in_(scenario_ids))).all()
    runs_by_sc: dict[UUID, list[TestRun]] = {}
    for run in runs:
        runs_by_sc.setdefault(run.scenario_id, []).append(run)
    approvals = db.scalars(
        select(Approval)
        .where(Approval.scenario_id.in_(scenario_ids))
        .order_by(Approval.approved_at.desc())
    ).all()
    latest_app: dict[UUID, Approval] = {}
    for a in approvals:
        if a.scenario_id not in latest_app:
            latest_app[a.scenario_id] = a

    out: list[dict] = []
    for s in scenarios:
        repo = repo_map.get(s.repository_id)
        sc_runs = {r.run_role: r for r in runs_by_sc.get(s.id, [])}
        upg = sc_runs.get("upgraded")
        base = sc_runs.get("baseline")
        app_row = latest_app.get(s.id)
        out.append(
            {
                "scenario_id": str(s.id),
                "repository_id": str(s.repository_id),
                "repository_name": repo.name if repo else "",
                "scenario_name": s.name,
                "status": s.status.value if hasattr(s.status, "value") else str(s.status),
                "target_packages": s.target_packages,
                "static_risk_level": s.static_risk_level.value if s.static_risk_level else None,
                "static_risk_score": s.static_risk_score,
                "observed_risk_level": s.observed_risk_level.value if s.observed_risk_level else None,
                "baseline_passed": base.passed_count if base else None,
                "baseline_failed": base.failed_count if base else None,
                "upgraded_passed": upg.passed_count if upg else None,
                "upgraded_failed": upg.failed_count if upg else None,
                "approval_status": app_row.status if app_row else "pending",
                "approved_by": app_row.approved_by if app_row else None,
                "created_at": s.created_at.isoformat(),
            }
        )
    return out


@router.get("/approvals")
def list_portfolio_approvals(
    status_filter: str | None = Query(None, alias="status"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List governance approval decisions and pending scenarios across user repositories."""
    repo_map = _user_repos(db, current_user)
    if not repo_map:
        return {"pending_scenarios": [], "decisions": []}
    scenarios = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id.in_(list(repo_map.keys())))
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    sc_map = {s.id: s for s in scenarios}
    if not sc_map:
        return {"pending_scenarios": [], "decisions": []}

    decisions = db.scalars(
        select(Approval)
        .where(Approval.scenario_id.in_(list(sc_map.keys())))
        .order_by(Approval.approved_at.desc())
    ).all()
    decided_sc_ids = {d.scenario_id for d in decisions}

    wanted_status = status_filter.strip().lower() if status_filter else None
    pending_scenarios = []
    for s in scenarios:
        st_val = s.status.value if hasattr(s.status, "value") else str(s.status)
        if s.id not in decided_sc_ids and st_val in {"completed", "pending"}:
            if wanted_status and wanted_status != "pending":
                continue
            repo = repo_map.get(s.repository_id)
            pending_scenarios.append(
                {
                    "scenario_id": str(s.id),
                    "repository_id": str(s.repository_id),
                    "repository_name": repo.name if repo else "",
                    "scenario_name": s.name,
                    "status": st_val,
                    "static_risk_level": s.static_risk_level.value if s.static_risk_level else None,
                    "observed_risk_level": s.observed_risk_level.value if s.observed_risk_level else None,
                    "created_at": s.created_at.isoformat(),
                }
            )

    decision_items = []
    for d in decisions:
        if wanted_status and d.status.lower() != wanted_status:
            continue
        sc = sc_map.get(d.scenario_id)
        repo = repo_map.get(sc.repository_id) if sc else None
        decision_items.append(
            {
                "id": str(d.id),
                "scenario_id": str(d.scenario_id),
                "scenario_name": sc.name if sc else "",
                "repository_id": str(repo.id) if repo else None,
                "repository_name": repo.name if repo else "",
                "action": d.action,
                "target_ref": d.target_ref,
                "status": d.status,
                "approved_by": d.approved_by,
                "reviewer_comment": d.reviewer_comment,
                "approved_at": d.approved_at.isoformat(),
            }
        )
    return {
        "pending_scenarios": pending_scenarios,
        "decisions": decision_items,
    }


@router.post(
    "/repositories/{repo_id}/scenarios",
    response_model=ScenarioDetail,
    status_code=status.HTTP_201_CREATED,
)
def create_scenario(
    repo_id: UUID,
    payload: ScenarioCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScenarioDetail:
    repo = require_repository_access(db, repo_id, current_user)
    scenario = create_upgrade_scenario(
        db,
        repo=repo,
        base_snapshot_id=payload.base_snapshot_id,
        name=payload.name,
        target_packages=payload.target_packages,
        test_selection_mode=payload.test_selection_mode,
        allow_network=get_settings().app_env != "test",
    )
    return ScenarioDetail.model_validate(scenario)


@router.get("/repositories/{repo_id}/scenarios", response_model=list[ScenarioSummary])
def list_scenarios(
    repo_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[ScenarioSummary]:
    require_repository_access(db, repo_id, current_user)
    rows = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id == repo_id)
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    return [ScenarioSummary.model_validate(s) for s in rows]


@router.get("/scenarios/compare")
def compare_scenarios(
    scenario_ids: str = Query(..., description="Comma-separated scenario UUIDs"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    ids = [UUID(s.strip()) for s in scenario_ids.split(",") if s.strip()]
    if not ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No scenario_ids provided")
    items = []
    for sid in ids:
        sc = require_scenario_access(db, sid, current_user)
        runs = db.scalars(select(TestRun).where(TestRun.scenario_id == sid)).all()
        items.append(
            {
                "scenario": ScenarioDetail.model_validate(sc).model_dump(mode="json"),
                "test_runs": [
                    {
                        "run_role": r.run_role,
                        "exit_code": r.exit_code,
                        "passed_count": r.passed_count,
                        "failed_count": r.failed_count,
                        "unexecuted_count": len(r.unexecuted_tests),
                    }
                    for r in runs
                ],
            }
        )
    return {"scenarios": items}


@router.get("/scenarios/{scenario_id}", response_model=ScenarioDetail)
def get_scenario(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> ScenarioDetail:
    sc = require_scenario_access(db, scenario_id, current_user)
    return ScenarioDetail.model_validate(sc)


@router.post(
    "/scenarios/{scenario_id}/run",
    response_model=JobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def run_scenario(
    scenario_id: UUID,
    payload: ScenarioRunRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> JobAcceptedResponse:
    sc = require_scenario_access(db, scenario_id, current_user)
    job = Job(
        job_type="simulate",
        repository_id=sc.repository_id,
        scenario_id=sc.id,
        status="queued",
        progress_pct=0,
        current_step="queued",
    )
    db.add(job)
    db.commit()
    db.refresh(job)
    if not is_broker_reachable():
        job.status = "failed"
        job.current_step = "dispatch_failed"
        job.error_message = "Celery broker is unavailable; simulation was not queued."
        db.commit()
        return JobAcceptedResponse(job_id=job.id, status="failed", poll_url=f"/api/v1/jobs/{job.id}")
    try:
        async_res = run_simulation_task.delay(
            str(job.id),
            str(sc.id),
            payload.run_baseline,
            payload.enable_llm_investigation,
        )
        job.celery_task_id = async_res.id
        db.commit()
    except Exception:
        job.status = "failed"
        job.current_step = "dispatch_failed"
        job.error_message = "Simulation task could not be enqueued."
        db.commit()
        return JobAcceptedResponse(job_id=job.id, status="failed", poll_url=f"/api/v1/jobs/{job.id}")
    return JobAcceptedResponse(job_id=job.id, status="queued", poll_url=f"/api/v1/jobs/{job.id}")


@router.post("/scenarios/{scenario_id}/investigate")
def investigate_scenario(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Run or refresh grounded AI/fallback investigation on persisted scenario evidence."""
    sc = require_scenario_access(db, scenario_id, current_user)
    return investigate_scenario_sync(db, sc)


@router.get("/scenarios/{scenario_id}/test-runs")
def get_scenario_test_runs(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    require_scenario_access(db, scenario_id, current_user)
    runs = db.scalars(select(TestRun).where(TestRun.scenario_id == scenario_id)).all()
    by_role = {r.run_role: r for r in runs}
    base = by_role.get("baseline")
    upg = by_role.get("upgraded")
    diff = diff_test_suites(
        base.test_cases if base else [],
        upg.test_cases if upg else [],
    )
    return {
        "baseline": _serialize_run(base) if base else None,
        "upgraded": _serialize_run(upg) if upg else None,
        "newly_failing": [c.__dict__ for c in diff.newly_failing],
        "newly_passing": [c.__dict__ for c in diff.newly_passing],
        "preexisting_failures": [c.__dict__ for c in diff.preexisting_failures],
        "unexecuted_tests": upg.unexecuted_tests if upg else [],
    }


def _serialize_run(r: TestRun) -> dict:
    return {
        "id": str(r.id),
        "run_role": r.run_role,
        "container_image": r.container_image,
        "command": r.command,
        "exit_code": r.exit_code,
        "duration_ms": r.duration_ms,
        "total_tests": r.total_tests,
        "passed_count": r.passed_count,
        "failed_count": r.failed_count,
        "error_count": r.error_count,
        "skipped_count": r.skipped_count,
        "unexecuted_tests": r.unexecuted_tests,
        "logs_excerpt": r.logs_excerpt,
    }


@router.get("/scenarios/{scenario_id}/findings", response_model=list[FindingDTO])
def list_scenario_findings(
    scenario_id: UUID,
    evidence_type: EvidenceType | None = Query(None),
    severity: Severity | None = Query(None),
    category: str | None = Query(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[FindingDTO]:
    require_scenario_access(db, scenario_id, current_user)
    stmt = select(Finding).where(Finding.scenario_id == scenario_id)
    if evidence_type is not None:
        stmt = stmt.where(Finding.evidence_type == evidence_type)
    if severity is not None:
        stmt = stmt.where(Finding.severity == severity)
    if category is not None:
        stmt = stmt.where(Finding.category == category)
    rows = db.scalars(stmt.order_by(Finding.created_at)).all()
    return [FindingDTO.model_validate(f) for f in rows]


@router.get("/scenarios/{scenario_id}/recommendations")
def list_scenario_recommendations(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_scenario_access(db, scenario_id, current_user)
    rows = db.scalars(
        select(Recommendation)
        .where(Recommendation.scenario_id == scenario_id)
        .order_by(Recommendation.rank)
    ).all()
    return [
        {
            "id": str(r.id),
            "rank": r.rank,
            "plan_type": r.plan_type,
            "candidate_plan": r.candidate_plan,
            "evidence_type": r.evidence_type.value if hasattr(r.evidence_type, "value") else str(r.evidence_type),
            "validation_status": r.validation_status,
            "rationale": r.rationale,
            "trade_offs": r.trade_offs,
        }
        for r in rows
    ]


@router.get("/scenarios/{scenario_id}/report")
def export_scenario_report(
    scenario_id: UUID,
    format: str = Query("json", pattern="^(json|markdown)$"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    sc = require_scenario_access(db, scenario_id, current_user)
    report = build_partitioned_report(db, sc)
    if format == "markdown":
        return {"scenario_id": str(sc.id), "markdown": report["markdown"], "payload_hash": report["payload_hash"]}
    return report


@router.post("/scenarios/{scenario_id}/approvals", status_code=status.HTTP_201_CREATED)
def create_scenario_approval(
    scenario_id: UUID,
    payload: ApprovalCreateRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    sc = require_scenario_access(db, scenario_id, current_user)
    reviewer = _require_reviewer_role(current_user)
    report = build_partitioned_report(db, sc)
    approval = record_approval(
        db,
        scenario=sc,
        action=payload.action,
        target_ref=payload.target_ref,
        approved_by=reviewer,
        reviewer_user_id=current_user.id,
        payload_preview=report["markdown"],
        confirm_payload_hash=payload.confirm_payload_hash,
        approval_status="approved",
        reviewer_comment=payload.reviewer_comment,
    )
    return {
        "id": str(approval.id),
        "scenario_id": str(approval.scenario_id),
        "action": approval.action,
        "target_ref": approval.target_ref,
        "payload_hash": approval.payload_hash,
        "approved_by": approval.approved_by,
        "status": approval.status,
        "reviewer_comment": approval.reviewer_comment,
        "approved_at": approval.approved_at.isoformat(),
    }


@router.get("/scenarios/{scenario_id}/approvals")
def list_scenario_approvals(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_scenario_access(db, scenario_id, current_user)
    rows = db.scalars(
        select(Approval)
        .where(Approval.scenario_id == scenario_id)
        .order_by(Approval.approved_at.desc())
    ).all()
    return [
        {
            "id": str(a.id),
            "action": a.action,
            "target_ref": a.target_ref,
            "payload_hash": a.payload_hash,
            "approved_by": a.approved_by,
            "status": a.status,
            "reviewer_comment": a.reviewer_comment,
            "approved_at": a.approved_at.isoformat(),
            "executed_at": a.executed_at.isoformat() if a.executed_at else None,
        }
        for a in rows
    ]


@router.post("/scenarios/{scenario_id}/approvals/reject", status_code=status.HTTP_201_CREATED)
def reject_scenario_approval(
    scenario_id: UUID,
    payload: ApprovalDecisionRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    sc = require_scenario_access(db, scenario_id, current_user)
    reviewer = _require_reviewer_role(current_user)
    approval = Approval(
        scenario_id=sc.id,
        action="reject",
        target_ref=f"scenario:{sc.id}",
        payload_hash="",
        payload_preview="",
        approved_by=reviewer,
        reviewer_user_id=current_user.id,
        status="rejected",
        reviewer_comment=payload.reviewer_comment,
    )
    db.add(approval)
    db.flush()
    db.add(
        AuditLog(
            actor=reviewer,
            event_type="approval.rejected",
            approval_id=approval.id,
            event_metadata={"scenario_id": str(sc.id), "comment": payload.reviewer_comment},
        )
    )
    db.commit()
    db.refresh(approval)
    return {
        "id": str(approval.id),
        "scenario_id": str(approval.scenario_id),
        "status": approval.status,
        "reviewer_comment": approval.reviewer_comment,
        "approved_by": approval.approved_by,
        "approved_at": approval.approved_at.isoformat(),
    }


@router.get("/scenarios/{scenario_id}/audit")
def list_scenario_audit(
    scenario_id: UUID,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> list[dict]:
    require_scenario_access(db, scenario_id, current_user)
    approval_ids = db.scalars(
        select(Approval.id).where(Approval.scenario_id == scenario_id)
    ).all()
    if not approval_ids:
        return []
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.approval_id.in_(approval_ids))
        .order_by(AuditLog.created_at.desc())
    ).all()
    return [
        {
            "id": str(row.id),
            "actor": row.actor,
            "event_type": row.event_type,
            "event_metadata": row.event_metadata,
            "created_at": row.created_at.isoformat(),
        }
        for row in rows
    ]
