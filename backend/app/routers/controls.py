from __future__ import annotations

from datetime import date
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.audit.controls import Control, ControlDeficiency, ControlQuestionnaire, ControlService, ControlTest, ReviewPoint
from app.audit.activity import require_auditor
from app.auth.security import get_current_user
from app.audit.planning import Engagement
from app.db.models import User
from app.db.session import get_db


router = APIRouter(tags=["controls"])


class QuestionnaireInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)


class ControlInput(BaseModel):
    code: str = Field(min_length=1, max_length=80)
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    risk: str | None = None
    assertion: str | None = None
    frequency: str | None = None
    owner_user_id: int | None = None


class ControlTestInput(BaseModel):
    procedure: str = Field(min_length=1)
    result: str = "not_started"
    sample_size: int | None = Field(default=None, ge=0)
    evidence_reference: dict[str, Any] = Field(default_factory=dict)
    notes: str | None = None


class DeficiencyInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    severity: str = "moderate"
    description: str | None = None
    remediation_plan: str | None = None
    owner_user_id: int | None = None
    due_date: date | None = None


class DeficiencyPatch(BaseModel):
    status: str | None = None
    remediation_plan: str | None = None
    owner_user_id: int | None = None
    due_date: date | None = None


class ReviewPointInput(BaseModel):
    title: str = Field(min_length=1, max_length=255)
    description: str | None = None
    source_type: str = "manual"
    source_id: int | None = None
    priority: str = "normal"
    blocking: bool = False
    assigned_to_user_id: int | None = None


class ReviewPointPatch(BaseModel):
    status: str
    resolution: str | None = None


def _engagement(db: Session, engagement_id: int, user: User) -> Engagement:
    require_auditor(user)
    row = db.scalar(select(Engagement).where(Engagement.id == engagement_id, Engagement.organization_id == user.organization_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found")
    return row


def _serialize_questionnaire(row: ControlQuestionnaire) -> dict[str, Any]:
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "engagement_id": row.engagement_id,
        "title": row.title,
        "status": row.status,
        "owner_user_id": row.owner_user_id,
        "controls": [
            _serialize_control(control)
            for control in row.controls
            if control.organization_id == row.organization_id
            and control.engagement_id == row.engagement_id
            and control.questionnaire_id == row.id
        ],
    }


def _serialize_control(row: Control) -> dict[str, Any]:
    return {
        "id": row.id,
        "questionnaire_id": row.questionnaire_id,
        "engagement_id": row.engagement_id,
        "code": row.code,
        "title": row.title,
        "description": row.description,
        "risk": row.risk,
        "assertion": row.assertion,
        "frequency": row.frequency,
        "owner_user_id": row.owner_user_id,
        "status": row.status,
        "tests": [_serialize_test(test) for test in row.tests if test.organization_id == row.organization_id and test.engagement_id == row.engagement_id],
        "deficiencies": [_serialize_deficiency(deficiency) for deficiency in row.deficiencies if deficiency.organization_id == row.organization_id and deficiency.engagement_id == row.engagement_id],
    }


def _serialize_test(row: ControlTest) -> dict[str, Any]:
    return {key: getattr(row, key) for key in ("id", "control_id", "engagement_id", "procedure", "result", "sample_size", "evidence_reference", "notes", "tested_by_user_id", "tested_at")}


def _serialize_deficiency(row: ControlDeficiency) -> dict[str, Any]:
    return {key: getattr(row, key) for key in ("id", "control_id", "engagement_id", "title", "description", "severity", "status", "remediation_plan", "owner_user_id", "due_date", "resolved_by_user_id", "resolved_at")}


def _serialize_review_point(row: ReviewPoint) -> dict[str, Any]:
    return {key: getattr(row, key) for key in ("id", "engagement_id", "source_type", "source_id", "title", "description", "priority", "blocking", "status", "assigned_to_user_id", "created_by_user_id", "resolution", "resolved_by_user_id", "resolved_at", "reviewer_user_id", "reviewer_decision", "reviewed_at", "created_at", "updated_at")}


@router.get("/engagements/{engagement_id}/controls")
def list_controls(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(
        select(ControlQuestionnaire).options(
            selectinload(ControlQuestionnaire.controls).selectinload(Control.tests),
            selectinload(ControlQuestionnaire.controls).selectinload(Control.deficiencies),
        ).where(ControlQuestionnaire.engagement_id == engagement.id, ControlQuestionnaire.organization_id == engagement.organization_id).order_by(ControlQuestionnaire.id)
    ).all()
    return [_serialize_questionnaire(row) for row in rows]


@router.post("/engagements/{engagement_id}/controls", status_code=status.HTTP_201_CREATED)
@router.post("/engagements/{engagement_id}/controls/questionnaires", status_code=status.HTTP_201_CREATED)
def create_questionnaire(engagement_id: int, payload: QuestionnaireInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _engagement(db, engagement_id, current_user)
    row = ControlService(db).create_questionnaire(engagement_id, title=payload.title, actor_id=current_user.id)
    db.commit()
    return _serialize_questionnaire(row)


@router.post("/engagements/{engagement_id}/controls/questionnaires/{questionnaire_id}/controls", status_code=status.HTTP_201_CREATED)
def create_control(engagement_id: int, questionnaire_id: int, payload: ControlInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    questionnaire = db.get(ControlQuestionnaire, questionnaire_id)
    if questionnaire is None or questionnaire.organization_id != engagement.organization_id or questionnaire.engagement_id != engagement.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Questionnaire not found")
    row = ControlService(db).create_control(questionnaire_id, actor_id=current_user.id, **payload.model_dump())
    if row.engagement_id != engagement_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
    db.commit()
    return _serialize_control(row)


@router.post("/engagements/{engagement_id}/controls/{control_id}/tests", status_code=status.HTTP_201_CREATED)
def create_control_test(engagement_id: int, control_id: int, payload: ControlTestInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    control = db.get(Control, control_id)
    if control is None or control.organization_id != engagement.organization_id or control.engagement_id != engagement.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
    row = ControlService(db).create_test(control_id, actor_id=current_user.id, **payload.model_dump())
    if row.engagement_id != engagement_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control test not found")
    db.commit()
    return _serialize_test(row)


@router.post("/engagements/{engagement_id}/controls/{control_id}/deficiencies", status_code=status.HTTP_201_CREATED)
def create_deficiency(engagement_id: int, control_id: int, payload: DeficiencyInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    control = db.get(Control, control_id)
    if control is None or control.organization_id != engagement.organization_id or control.engagement_id != engagement.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Control not found")
    row = ControlService(db).create_deficiency(control_id, actor_id=current_user.id, **payload.model_dump())
    if row.engagement_id != engagement_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deficiency not found")
    db.commit()
    return _serialize_deficiency(row)


@router.patch("/engagements/{engagement_id}/controls/deficiencies/{deficiency_id}")
def update_deficiency(engagement_id: int, deficiency_id: int, payload: DeficiencyPatch, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    deficiency = db.get(ControlDeficiency, deficiency_id)
    if deficiency is None or deficiency.organization_id != engagement.organization_id or deficiency.engagement_id != engagement.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Deficiency not found")
    row = ControlService(db).update_deficiency(
        deficiency_id,
        actor_id=current_user.id,
        status_value=payload.status,
        remediation_plan=payload.remediation_plan,
        owner_user_id=payload.owner_user_id,
        due_date=payload.due_date,
    )
    db.commit()
    return _serialize_deficiency(row)


@router.get("/engagements/{engagement_id}/review-queue")
def list_review_points(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _engagement(db, engagement_id, current_user)
    return [_serialize_review_point(row) for row in ControlService(db).review_queue(engagement_id, actor_id=current_user.id)]


@router.post("/engagements/{engagement_id}/review-queue", status_code=status.HTTP_201_CREATED)
def create_review_point(engagement_id: int, payload: ReviewPointInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _engagement(db, engagement_id, current_user)
    row = ControlService(db).create_review_point(engagement_id, actor_id=current_user.id, **payload.model_dump())
    db.commit()
    return _serialize_review_point(row)


@router.patch("/engagements/{engagement_id}/review-queue/{review_point_id}")
def transition_review_point(engagement_id: int, review_point_id: int, payload: ReviewPointPatch, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    point = db.get(ReviewPoint, review_point_id)
    if point is None or point.organization_id != engagement.organization_id or point.engagement_id != engagement.id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review point not found")
    row = ControlService(db).transition_review_point(review_point_id, payload.status, resolution=payload.resolution, actor_id=current_user.id)
    if row.engagement_id != engagement_id:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Review point not found")
    db.commit()
    return _serialize_review_point(row)


@router.post("/engagements/{engagement_id}/approve")
def approve_engagement(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = ControlService(db).approve_engagement(engagement_id, actor_id=current_user.id)
    db.commit()
    return {"id": row.id, "status": row.status, "approved_by_user_id": row.approved_by_user_id}


@router.post("/engagements/{engagement_id}/lock")
def lock_engagement(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    row = ControlService(db).lock_engagement(engagement_id, actor_id=current_user.id)
    db.commit()
    return {"id": row.id, "status": row.status, "locked_by_user_id": row.locked_by_user_id}
