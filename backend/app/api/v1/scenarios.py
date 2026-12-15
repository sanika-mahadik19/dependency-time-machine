from __future__ import annotations

from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.config import get_settings
from app.db.session import get_db
from app.models.analysis import Finding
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


@router.post(
    "/repositories/{repo_id}/scenarios",
    response_model=ScenarioDetail,
    status_code=status.HTTP_201_CREATED,
)
def create_scenario(
    repo_id: UUID,
    payload: ScenarioCreateRequest,
    db: Session = Depends(get_db),
) -> ScenarioDetail:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Repository not found")
    scenario = create_upgrade_scenario(
        db,
        repo=repo,
        base_snapshot_id=payload.base_snapshot_id,
        name=payload.name,
        target_packages=payload.target_packages,
        test_selection_mode=payload.test_selection_mode,
        allow_network=False,
    )
    return ScenarioDetail.model_validate(scenario)


@router.get("/repositories/{repo_id}/scenarios", response_model=list[ScenarioSummary])
def list_scenarios(repo_id: UUID, db: Session = Depends(get_db)) -> list[ScenarioSummary]:
    rows = db.scalars(
        select(UpgradeScenario)
        .where(UpgradeScenario.repository_id == repo_id)
        .order_by(UpgradeScenario.created_at.desc())
    ).all()
    return [ScenarioSummary.model_validate(s) for s in rows]


@router.get("/scenarios/compare")
def compare_scenarios(
    scenario_ids: str = Query(..., description="Comma-separated scenario UUIDs"),
    db: Session = Depends(get_db),
) -> dict:
    ids = [UUID(s.strip()) for s in scenario_ids.split(",") if s.strip()]
    if not ids:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No scenario_ids provided")
    items = []
    for sid in ids:
        sc = db.get(UpgradeScenario, sid)
        if sc is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Scenario {sid} not found")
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
def get_scenario(scenario_id: UUID, db: Session = Depends(get_db)) -> ScenarioDetail:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    return ScenarioDetail.model_validate(sc)


@router.post(
    "/scenarios/{scenario_id}/run",
    response_model=JobAcceptedResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
def run_scenario(
    scenario_id: UUID,
    payload: ScenarioRunRequest,
    db: Session = Depends(get_db),
) -> JobAcceptedResponse:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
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


@router.get("/scenarios/{scenario_id}/test-runs")
def get_scenario_test_runs(scenario_id: UUID, db: Session = Depends(get_db)) -> dict:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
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
    db: Session = Depends(get_db),
) -> list[FindingDTO]:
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
def list_scenario_recommendations(scenario_id: UUID, db: Session = Depends(get_db)) -> list[dict]:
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
    db: Session = Depends(get_db),
) -> dict:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    report = build_partitioned_report(db, sc)
    if format == "markdown":
        return {"scenario_id": str(sc.id), "markdown": report["markdown"], "payload_hash": report["payload_hash"]}
    return report


@router.post("/scenarios/{scenario_id}/approvals", status_code=status.HTTP_201_CREATED)
def create_scenario_approval(
    scenario_id: UUID,
    payload: ApprovalCreateRequest,
    reviewer: str = Depends(_reviewer_identity),
    db: Session = Depends(get_db),
) -> dict:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    report = build_partitioned_report(db, sc)
    approval = record_approval(
        db,
        scenario=sc,
        action=payload.action,
        target_ref=payload.target_ref,
        approved_by=reviewer,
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
def list_scenario_approvals(scenario_id: UUID, db: Session = Depends(get_db)) -> list[dict]:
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
    reviewer: str = Depends(_reviewer_identity),
    db: Session = Depends(get_db),
) -> dict:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
    approval = Approval(
        scenario_id=sc.id,
        action="reject",
        target_ref=f"scenario:{sc.id}",
        payload_hash="",
        payload_preview="",
        approved_by=reviewer,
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
def list_scenario_audit(scenario_id: UUID, db: Session = Depends(get_db)) -> list[dict]:
    sc = db.get(UpgradeScenario, scenario_id)
    if sc is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Scenario not found")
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
