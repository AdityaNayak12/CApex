"""Background jobs: a POST queues one, a worker thread runs it, the client polls GET /jobs/{id}."""

import logging
import threading
from datetime import datetime
from typing import Any, Callable, Optional

from fastapi import HTTPException, status
from pydantic import BaseModel, ConfigDict
from sqlalchemy import JSON, CheckConstraint, DateTime, ForeignKey, String, func, select, update
from sqlalchemy.orm import Mapped, Session, mapped_column, sessionmaker

from app.clock import utcnow
from app.db.base import Base
from app.db.models import User
from app.observability import error_origin

logger = logging.getLogger(__name__)

POLL_SECONDS = 3
INTERRUPTED = "Interrupted by a server restart. Run it again."
ACTIVE = ("queued", "running")


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed')", name="ck_jobs_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    organization_id: Mapped[int] = mapped_column(ForeignKey("organizations.id", ondelete="CASCADE"), nullable=False, index=True)
    created_by_user_id: Mapped[Optional[int]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    kind: Mapped[str] = mapped_column(String(50), nullable=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="queued", server_default="queued", index=True)
    params: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    result: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    error: Mapped[Optional[Any]] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, nullable=False, server_default=func.now(), default=utcnow)
    started_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)
    finished_at: Mapped[Optional[datetime]] = mapped_column(DateTime, nullable=True)


class JobResponse(BaseModel):
    id: int
    kind: str
    status: str
    result: Any = None
    error: Any = None
    created_at: datetime
    started_at: Optional[datetime] = None
    finished_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


# kind -> handler(db, user, params) returning the JSON result. The handler must not commit:
# the job's own success write commits the run's rows with it, so a failure leaves nothing behind.
HANDLERS: dict[str, Callable[[Session, User, dict], Any]] = {}

_wake = threading.Event()


def enqueue(db: Session, user: User, kind: str, params: dict) -> Job:
    """Queue a job, or return the queued/running one of the same kind and params."""
    # shortcut: two simultaneous POSTs can both miss the check and queue twice; add a unique partial index if that matters.
    for job in db.scalars(select(Job).where(
        Job.organization_id == user.organization_id, Job.kind == kind, Job.status.in_(ACTIVE),
    ).order_by(Job.id)):
        if job.params == params:
            return job
    job = Job(organization_id=user.organization_id, created_by_user_id=user.id, kind=kind, status="queued", params=params)
    db.add(job)
    db.commit()
    db.refresh(job)
    _wake.set()
    return job


def claim(db: Session, job_id: int) -> bool:
    """Atomically move a queued job to running; False if another worker got it first."""
    claimed = db.execute(
        update(Job).where(Job.id == job_id, Job.status == "queued").values(status="running", started_at=utcnow())
    ).rowcount == 1
    db.commit()
    return claimed


def _fail(db: Session, job_id: int, error: Any) -> None:
    # shortcut: if this write fails too (database gone or locked), the job stays running until the next
    # restart marks it failed; add a retry or a stale-running sweep if that wait becomes a problem.
    try:
        db.rollback()
        db.execute(update(Job).where(Job.id == job_id).values(status="failed", error=error, finished_at=utcnow()))
        db.commit()
    except Exception as exc:
        logger.error("Job %s: could not record its failure: %s", job_id, error_origin(exc))


def run_job(db: Session, job_id: int) -> bool:
    """Claim and run one job. Returns False if it was not queued."""
    if not claim(db, job_id):
        return False
    try:
        job = db.get(Job, job_id)
        user = db.get(User, job.created_by_user_id) if job.created_by_user_id is not None else None
        if user is None or not user.is_active:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="The user who queued this job is no longer active.")
        result = HANDLERS[job.kind](db, user, job.params)
        job.status = "succeeded"
        job.result = result
        job.finished_at = utcnow()
        db.commit()
    except HTTPException as exc:
        _fail(db, job_id, exc.detail)
    except Exception as exc:
        logger.error("Job %s failed: %s", job_id, error_origin(exc))
        _fail(db, job_id, f"Job {job_id} failed unexpectedly. Try again, or report job {job_id} if it keeps failing.")
    return True


def run_pending(session_factory: sessionmaker) -> int:
    """Run queued jobs oldest first, one session per job, until none are left. Returns how many ran."""
    ran = 0
    while True:
        with session_factory() as db:
            job_id = db.scalar(select(Job.id).where(Job.status == "queued").order_by(Job.created_at, Job.id).limit(1))
            if job_id is None:
                return ran
            ran += run_job(db, job_id)


def recover_interrupted(session_factory: sessionmaker) -> int:
    """At startup no job can really be running: those rows were cut off by a restart."""
    with session_factory() as db:
        count = db.execute(
            update(Job).where(Job.status == "running").values(status="failed", error=INTERRUPTED, finished_at=utcnow())
        ).rowcount
        db.commit()
    return count


# shortcut: the worker runs inside the API process; move it to a separate worker process when runs slow
# requests down or when the API runs more than one replica.
class JobWorker:
    def __init__(self, session_factory: sessionmaker):
        self._session_factory = session_factory
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        recover_interrupted(self._session_factory)
        self._stop.clear()
        self._thread = threading.Thread(target=self._loop, name="job-worker", daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        _wake.set()
        if self._thread is not None:
            self._thread.join(timeout=30)

    def _loop(self) -> None:
        while not self._stop.is_set():
            _wake.clear()  # before the pass, so a job queued during it wakes the next one
            try:
                run_pending(self._session_factory)
            except Exception as exc:
                logger.error("Job worker pass failed: %s", error_origin(exc))
            _wake.wait(POLL_SECONDS)
