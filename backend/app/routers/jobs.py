from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import require_auditor
from app.auth.security import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.jobs import Job, JobResponse

router = APIRouter(tags=["jobs"])


@router.get("/jobs/{job_id}", response_model=JobResponse)
def get_job(job_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Status of a queued job, and its result or error once it finishes."""
    require_auditor(current_user)
    job = db.scalar(select(Job).where(Job.id == job_id, Job.organization_id == current_user.organization_id))
    if job is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    return job
