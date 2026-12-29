"""Slow uploads and scrutiny runs on an RQ worker when REDIS_URL is set; inline in the request when it is not.

Connector sync imports and statement head suggestions always run in the background: on the worker, or without Redis in a thread of the API process.
"""

import logging
import threading
from typing import Any

from fastapi import HTTPException, status
from fastapi.responses import JSONResponse
from redis import Redis
from rq import Queue
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import settings
from app.clock import utcnow
from app.db.base import lock_row
from app.db.models import Entity, User
from app.jobs.models import BackgroundJob

logger = logging.getLogger(__name__)

QUEUE_NAME = "capex"
JOB_TIMEOUT_SECONDS = 30 * 60
MAX_OUTSTANDING_JOBS_PER_USER = 5

_redis: Redis | None = None


def async_enabled() -> bool:
    return settings.redis_url() is not None


def _redis_client() -> Redis:
    """One client (and connection pool) per process."""
    global _redis
    if _redis is None:
        _redis = Redis.from_url(settings.redis_url())
    return _redis


def get_queue() -> Queue:
    return Queue(QUEUE_NAME, connection=_redis_client())


def start_thread(job_id: str) -> None:
    """Without Redis: run the job in this process. A restart loses it; `fail_orphaned_thread_jobs` closes it then."""
    from app.jobs.runner import run_job

    threading.Thread(target=run_job, args=(job_id,), name=f"job-{job_id}", daemon=True).start()


def enqueue_job(
    db: Session,
    *,
    kind: str,
    user: User,
    entity: Entity,
    params: dict[str, Any],
    payload: bytes | None = None,
    status_path: str = "/jobs",
    reply: dict[str, Any] | None = None,
) -> JSONResponse:
    """Record the job, hand its id to Redis (or, without Redis, to a thread), and answer 202 with where to poll."""
    from app.jobs.runner import fail_stuck_jobs  # runner imports this module

    try:  # a hard-killed job stays `running` until swept; it must not count toward the cap
        fail_stuck_jobs(db)
        db.commit()
    except Exception:
        logger.exception("Could not sweep stuck background jobs before enqueueing")
        db.rollback()
    lock_row(db, User, user.id)  # serialise this user's check-then-insert so concurrent requests cannot exceed the cap
    outstanding = db.scalar(select(func.count()).select_from(BackgroundJob).where(
        BackgroundJob.user_id == user.id,
        BackgroundJob.status.in_(("queued", "running")),
    ))
    if outstanding >= MAX_OUTSTANDING_JOBS_PER_USER:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"You already have {MAX_OUTSTANDING_JOBS_PER_USER} uploads or scrutiny runs in progress. Wait for one to finish.",
        )
    job = BackgroundJob(
        organization_id=user.organization_id,
        entity_id=entity.id,
        user_id=user.id,
        kind=kind,
        status="queued",
        payload=payload,
        params_json=params,
    )
    db.add(job)
    db.commit()
    job_id = job.id
    try:
        if async_enabled():
            get_queue().enqueue("app.jobs.runner.run_job", job_id, job_id=job_id, job_timeout=JOB_TIMEOUT_SECONDS)
        else:
            start_thread(job_id)
    except Exception:
        logger.exception("Could not enqueue background job %s", job_id)
        job.status, job.payload, job.finished_at = "failed", None, utcnow()
        job.error_status, job.error_detail = status.HTTP_503_SERVICE_UNAVAILABLE, "The background queue is unavailable."
        db.commit()
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The background queue is unavailable.") from None
    return JSONResponse(
        status_code=status.HTTP_202_ACCEPTED,
        content={**(reply or {}), "job_id": job_id, "status": "queued", "status_url": f"{status_path}/{job_id}"},
    )
