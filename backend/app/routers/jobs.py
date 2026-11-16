"""Status of a background job started by an upload or scrutiny-run route."""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import require_auditor
from app.auth.security import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.jobs.models import BackgroundJob

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}")
def get_job(job_id: str, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    require_auditor(current_user)
    job = db.scalar(select(BackgroundJob).where(
        BackgroundJob.id == job_id,
        BackgroundJob.organization_id == current_user.organization_id,
    ))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found.")
    return {
        "job_id": job.id,
        "kind": job.kind,
        "status": job.status,
        "entity_id": job.entity_id,
        "result": job.result_json,
        "error": {"status_code": job.error_status, "detail": job.error_detail} if job.status == "failed" else None,
        "created_at": job.created_at,
        "started_at": job.started_at,
        "finished_at": job.finished_at,
    }
