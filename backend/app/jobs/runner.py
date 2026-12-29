"""Runs one background job in its own database session: the same functions the inline routes call."""

import logging
from datetime import date, timedelta
from typing import Any

from fastapi import HTTPException, status
from fastapi.encoders import jsonable_encoder
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.activity import require_auditor
from app.clock import utcnow
from app.db import registry  # noqa: F401 - every table mapped before the first job runs
from app.db.models import Entity, User
from app.db.session import SessionLocal
from app.jobs import JOB_TIMEOUT_SECONDS
from app.jobs.models import BackgroundJob

logger = logging.getLogger(__name__)

# Kinds that run in a thread of the API process without Redis, and what to say when a restart cuts one off.
THREAD_KINDS = {
    "tally_sync": {"code": "import_interrupted", "message": "The server restarted during the import. Sync again."},
    "head_suggestions": {"code": "suggestions_interrupted", "message": "The server restarted before every ledger was looked at. Start the suggestions again to do the rest."},
}


def _date(value: str | None) -> date | None:
    return date.fromisoformat(value) if value else None


def _execute(db: Session, job: BackgroundJob) -> Any:
    from app.routers.scrutiny import execute_scrutiny_run  # routers import app.jobs to enqueue
    from app.routers.uploads import ingest_gl_xlsx_confirm, ingest_tally_upload

    entity = db.scalar(select(Entity).where(Entity.id == job.entity_id, Entity.organization_id == job.organization_id))
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {job.entity_id} not found.")
    user = db.get(User, job.user_id)
    # Access is checked again when the job runs: it may have been revoked while the job was queued.
    if user is None or not user.is_active or user.organization_id != job.organization_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
    require_auditor(user)
    params = job.params_json
    if job.kind == "tally_upload":
        return ingest_tally_upload(
            db, entity, user, job.payload,
            filename=params["filename"],
            clear_only_period=params["clear_only_period"],
            target_period_start=_date(params["target_period_start"]),
            target_period_end=_date(params["target_period_end"]),
        )
    if job.kind == "gl_xlsx_confirm":
        return ingest_gl_xlsx_confirm(
            db, entity, user, job.payload,
            filename=params["filename"],
            column_mapping=params["column_mapping"],
            sign_convention=params["sign_convention"],
            target_period_start=_date(params["target_period_start"]),
            target_period_end=_date(params["target_period_end"]),
            clear_only_period=params["clear_only_period"],
        )
    if job.kind == "tally_sync":
        from app.ingestion.connector_upload import run_background_import

        return run_background_import(db, entity, user, params)
    if job.kind == "scrutiny_run":
        return execute_scrutiny_run(
            db, entity, user,
            period_start=_date(params["period_start"]),
            period_end=_date(params["period_end"]),
            engagement_id=params["engagement_id"],
        )
    if job.kind == "head_suggestions":
        from app.routers.financials import suggest_heads

        return suggest_heads(db, user, params["engagement_id"])
    raise ValueError(f"Unknown job kind {job.kind!r}")


def run_job(job_id: str) -> None:
    """Idempotent: a job id delivered again after it left `queued` is a no-op."""
    with SessionLocal() as db:
        claimed = db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.id == job_id, BackgroundJob.status == "queued")
            .values(status="running", started_at=utcnow())
        ).rowcount
        db.commit()
        if not claimed:
            return

        result = error_status = error_detail = None
        try:
            result = jsonable_encoder(_execute(db, db.get(BackgroundJob, job_id)))
        except HTTPException as exc:
            db.rollback()
            error_status, error_detail = exc.status_code, jsonable_encoder(exc.detail)
        except IntegrityError:  # as app/main.py's handler answers it inline
            logger.warning("Background job %s hit an integrity conflict", job_id)
            db.rollback()
            error_status, error_detail = status.HTTP_409_CONFLICT, "Conflict: the request conflicts with existing data"
        except Exception:
            logger.exception("Background job %s failed", job_id)
            db.rollback()
            error_status, error_detail = status.HTTP_500_INTERNAL_SERVER_ERROR, "The background job failed."

        job = db.get(BackgroundJob, job_id)
        job.status = "failed" if error_status is not None else "succeeded"
        job.result_json, job.error_status, job.error_detail = result, error_status, error_detail
        job.finished_at = utcnow()
        job.payload = None
        db.commit()


def fail_stuck_jobs(db: Session) -> int:
    """Fail jobs no worker will finish: running past the RQ timeout (the worker died) or queued for a day
    (Redis lost the id). The caller commits."""
    now = utcnow()
    return db.execute(
        update(BackgroundJob)
        .where(or_(
            (BackgroundJob.status == "running")
            & (BackgroundJob.started_at < now - timedelta(seconds=JOB_TIMEOUT_SECONDS + 5 * 60)),
            (BackgroundJob.status == "queued") & (BackgroundJob.created_at < now - timedelta(hours=24)),
        ))
        .values(status="failed", error_status=status.HTTP_500_INTERNAL_SERVER_ERROR,
                error_detail="The background job did not finish.", finished_at=now, payload=None)
    ).rowcount


def fail_orphaned_thread_jobs() -> int:
    """At API start without Redis: a job of these kinds still queued or running ran in a thread of the process that stopped."""
    from app.jobs import async_enabled

    if async_enabled():
        return 0
    with SessionLocal() as db:
        closed = sum(db.execute(
            update(BackgroundJob)
            .where(BackgroundJob.kind == kind, BackgroundJob.status.in_(("queued", "running")))
            .values(status="failed", error_status=status.HTTP_503_SERVICE_UNAVAILABLE, error_detail=detail, finished_at=utcnow(), payload=None)
        ).rowcount for kind, detail in THREAD_KINDS.items())
        db.commit()
    if closed:
        logger.warning("Closed %s background jobs interrupted by a restart", closed)
    return closed


def sweep_stuck_jobs() -> int:
    """Run when a worker starts."""
    with SessionLocal() as db:
        swept = fail_stuck_jobs(db)
        db.commit()
    if swept:
        logger.warning("Marked %s stuck background jobs as failed", swept)
    return swept
