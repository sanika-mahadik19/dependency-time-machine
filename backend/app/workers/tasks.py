from __future__ import annotations

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select

from app.models.governance import Job
from app.models.repository import Repository, ScenarioStatus
from app.models.simulation import UpgradeScenario
from app.workers.celery_app import celery_app


@celery_app.task(name="dtm.ingest_repository")
def ingest_repository_task(
    job_id_str: str,
    repo_id_str: str,
    commit_shas: list[str] | None = None,
    allow_network: bool = True,
) -> dict:
    """Celery task to ingest repository snapshot(s) and update Job status."""
    from app.db.session import SessionLocal
    from app.services.repository_service import ingest_snapshot_sync

    job_id = UUID(job_id_str)
    repo_id = UUID(repo_id_str)

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        repo = db.get(Repository, repo_id)
        if not job or not repo:
            return {"error": "Job or Repository not found"}

        job.status = "running"
        job.started_at = datetime.now(UTC)
        job.progress_pct = 5
        job.current_step = "cloning_repository"
        db.commit()

        try:
            targets = commit_shas or [None]
            snapshot_ids: list[str] = []
            for idx, sha in enumerate(targets, start=1):
                def report_progress(step: str, progress: int) -> None:
                    job.current_step = step
                    job.progress_pct = progress
                    db.commit()

                snap = ingest_snapshot_sync(
                    db,
                    repo,
                    commit_sha=sha,
                    allow_network=allow_network,
                    progress_callback=report_progress,
                )
                snapshot_ids.append(str(snap.id))
                job.progress_pct = min(95, int(15 + (80 * idx / len(targets))))
                db.commit()

            job.status = "completed"
            job.progress_pct = 100
            job.current_step = "completed"
            job.finished_at = datetime.now(UTC)
            job.result_ref = {"snapshot_ids": snapshot_ids}
            db.commit()
            return {"snapshot_ids": snapshot_ids}
        except Exception as exc:
            db.rollback()
            job = db.scalar(select(Job).where(Job.id == job_id))
            if job:
                job.status = "failed"
                job.error_message = str(exc)[:1000]
                job.finished_at = datetime.now(UTC)
                db.commit()
            raise


@celery_app.task(name="dtm.run_simulation")
def run_simulation_task(
    job_id_str: str,
    scenario_id_str: str,
    run_baseline: bool = True,
    enable_llm_investigation: bool = True,
) -> dict:
    """Celery task to execute baseline vs upgraded sandbox simulation and investigation."""
    from app.db.session import SessionLocal
    from app.services.scenario_service import execute_scenario_simulation

    job_id = UUID(job_id_str)
    scenario_id = UUID(scenario_id_str)

    with SessionLocal() as db:
        job = db.get(Job, job_id)
        scenario = db.get(UpgradeScenario, scenario_id)
        if not job or not scenario:
            return {"error": "Job or Scenario not found"}

        job.status = "running"
        job.started_at = datetime.now(UTC)
        job.progress_pct = 15
        job.current_step = "selecting_upgrade_candidates"
        db.commit()

        try:
            def report_sim_progress(step: str, progress: int) -> None:
                job.current_step = step
                job.progress_pct = progress
                db.commit()

            execute_scenario_simulation(
                db,
                scenario,
                run_baseline=run_baseline,
                enable_llm_investigation=enable_llm_investigation,
                progress_callback=report_sim_progress,
            )
            job.status = "completed"
            job.progress_pct = 100
            job.current_step = "completed"
            job.finished_at = datetime.now(UTC)
            job.result_ref = {"scenario_id": str(scenario.id)}
            db.commit()
            return {"scenario_id": str(scenario.id)}
        except Exception as exc:
            db.rollback()
            job = db.scalar(select(Job).where(Job.id == job_id))
            sc = db.scalar(select(UpgradeScenario).where(UpgradeScenario.id == scenario_id))
            if sc:
                sc.status = ScenarioStatus.FAILED
            if job:
                job.status = "failed"
                job.error_message = str(exc)[:1000]
                job.finished_at = datetime.now(UTC)
            db.commit()
            raise
