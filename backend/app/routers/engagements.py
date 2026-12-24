from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, client_engagement_ids, require_role, get_engagement as _engagement  # this module has a get_engagement route
from app.audit.planning import (
    AuditTask,
    Engagement,
    EngagementMember,
    MaterialityAssessment,
    PlanningChecklist,
    RiskAssessment,
    SamplingPlan,
    calculate_materiality,
    calculate_sample_size,
    transition_planning,
)
from app.auth.security import get_current_user
from app.db.models import AuditActivity, Entity, FinancialPeriod, User
from app.db.session import get_db
from app.prepared_reports import prepare_after_commit
from app.rules.rulepack import get_pack
from app.clock import utcnow


router = APIRouter(tags=["engagements"])


def _json_safe(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value


class EngagementCreate(BaseModel):
    entity_id: int
    financial_period_id: Optional[int] = None
    name: str = "Audit engagement"
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    scope: Any = Field(default_factory=dict)
    letter_metadata: dict[str, Any] = Field(default_factory=dict)
    engagement_letter_metadata: Optional[dict[str, Any]] = None


class EngagementUpdate(BaseModel):
    name: Optional[str] = None
    period_start: Optional[date] = None
    period_end: Optional[date] = None
    scope: Optional[Any] = None
    letter_metadata: Optional[dict[str, Any]] = None
    engagement_letter_metadata: Optional[dict[str, Any]] = None
    partner_user_id: Optional[int] = None


class EngagementResponse(BaseModel):
    id: int
    organization_id: int
    entity_id: int
    financial_period_id: Optional[int]
    name: str
    period_start: Optional[date]
    period_end: Optional[date]
    scope: Any
    letter_metadata: dict[str, Any]
    status: str
    partner_review_state: str
    rejection_note: Optional[str]
    created_by_user_id: Optional[int]
    partner_user_id: Optional[int]
    prepared_by_user_id: Optional[int]
    reviewed_by_user_id: Optional[int]
    approved_by_user_id: Optional[int]
    locked_by_user_id: Optional[int]
    rule_pack_snapshot: Optional[dict[str, Any]] = None
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TransitionRequest(BaseModel):
    note: Optional[str] = None


class MemberCreate(BaseModel):
    user_id: int
    role: Literal["admin", "partner", "manager", "preparer", "client"] = "preparer"


class MemberResponse(BaseModel):
    id: int
    engagement_id: int
    user_id: int
    role: str
    member_role: Optional[str]
    is_active: bool
    added_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ChecklistInput(BaseModel):
    item_key: Optional[str] = None
    key: Optional[str] = None
    title: str
    is_complete: bool = False
    notes: Optional[str] = None


class ChecklistResponse(BaseModel):
    id: int
    engagement_id: int
    item_key: str
    title: str
    is_complete: bool
    notes: Optional[str]
    completed_by_user_id: Optional[int]
    completed_at: Optional[datetime]

    model_config = ConfigDict(from_attributes=True)


class RiskInput(BaseModel):
    risk_area: str = "General"
    description: Optional[str] = None
    inherent_risk: Optional[str] = None
    control_risk: Optional[str] = None
    residual_risk: Optional[str] = None
    risk_rating: Optional[str] = None
    response: Optional[str] = None
    rationale: Optional[str] = None
    inputs: dict[str, Any] = Field(default_factory=dict)


class RiskResponse(BaseModel):
    id: int
    engagement_id: int
    risk_area: str
    description: Optional[str]
    inherent_risk: Optional[str]
    control_risk: Optional[str]
    residual_risk: Optional[str]
    risk_rating: Optional[str]
    response: Optional[str]
    rationale: Optional[str]
    inputs_json: dict[str, Any]
    calculation_result: dict[str, Any]
    assessed_by_user_id: Optional[int]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class MaterialityInput(BaseModel):
    benchmark: str = "profit_before_tax"
    benchmark_value: Optional[Decimal] = None
    benchmark_amount: Optional[Decimal] = None
    percentage: Optional[Decimal] = None
    benchmark_percentage: Optional[Decimal] = None
    performance_percentage: Optional[Decimal] = None
    trivial_error_percentage: Optional[Decimal] = None
    overall_materiality: Optional[Decimal] = None
    performance_materiality: Optional[Decimal] = None
    trivial_error: Optional[Decimal] = None
    inputs: dict[str, Any] = Field(default_factory=dict)


class MaterialityResponse(BaseModel):
    id: int
    engagement_id: int
    benchmark: str
    benchmark_value: Optional[Decimal]
    percentage: Optional[Decimal]
    performance_percentage: Optional[Decimal]
    trivial_error_percentage: Optional[Decimal]
    overall_materiality: Optional[Decimal]
    performance_materiality: Optional[Decimal]
    trivial_error: Optional[Decimal]
    inputs_json: dict[str, Any]
    calculation_result: dict[str, Any]
    calculation_version: str
    prepared_by_user_id: Optional[int]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SamplingInput(BaseModel):
    population_name: str = "Population"
    population_size: int
    method: str = "random"
    sampling_method: Optional[str] = None
    confidence_level: Decimal = Decimal("95")
    tolerable_error: Decimal = Decimal("5")
    expected_error: Decimal = Decimal("0")
    sample_size: Optional[int] = None
    random_seed: Optional[str] = None
    inputs: dict[str, Any] = Field(default_factory=dict)


class SamplingResponse(BaseModel):
    id: int
    engagement_id: int
    population_name: str
    population_size: int
    method: str
    sampling_method: Optional[str]
    confidence_level: Decimal
    tolerable_error: Decimal
    expected_error: Decimal
    sample_size: int
    random_seed: Optional[str]
    inputs_json: dict[str, Any]
    calculation_result: dict[str, Any]
    calculation_version: str
    prepared_by_user_id: Optional[int]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class TaskInput(BaseModel):
    title: str
    description: Optional[str] = None
    status: str = "todo"
    priority: str = "normal"
    assigned_to_user_id: Optional[int] = None
    reviewer_user_id: Optional[int] = None
    due_date: Optional[date] = None
    notes: Optional[str] = None


class TaskUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    status: Optional[str] = None
    priority: Optional[str] = None
    assigned_to_user_id: Optional[int] = None
    reviewer_user_id: Optional[int] = None
    due_date: Optional[date] = None
    notes: Optional[str] = None


class TaskResponse(BaseModel):
    id: int
    engagement_id: int
    title: str
    description: Optional[str]
    status: str
    priority: str
    assigned_to_user_id: Optional[int]
    reviewer_user_id: Optional[int]
    due_date: Optional[date]
    notes: Optional[str]
    completed_at: Optional[datetime]
    created_at: datetime
    updated_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ActivityResponse(BaseModel):
    id: int
    actor_id: Optional[int]
    organization_id: int
    entity_id: Optional[int]
    engagement_id: Optional[int]
    action: str
    object_type: str
    object_id: int
    metadata_json: dict[str, Any]
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class PersonResponse(BaseModel):
    id: int
    email: str
    role: str
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


def firm_people(db: Session, organization_id: int) -> list[User]:
    return db.scalars(select(User).where(User.organization_id == organization_id).order_by(User.email)).all()


class PlanningResponse(BaseModel):
    engagement: EngagementResponse
    status: str
    allowed_transitions: list[str]
    members: list[MemberResponse]
    checklist: list[ChecklistResponse]
    risks: list[RiskResponse]
    materiality: Optional[MaterialityResponse]
    sampling: Optional[SamplingResponse]
    tasks: list[TaskResponse]
    people: list[PersonResponse]  # the whole firm, so past members and history actors can be named too


def _mutable(engagement: Engagement) -> None:
    if engagement.status == "locked":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Locked engagement cannot be modified")


def _actor_in_org(db: Session, user_id: int, user: User) -> User:
    row = db.scalar(select(User).where(User.id == user_id, User.organization_id == user.organization_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return row


def _entity_in_org(db: Session, entity_id: int, user: User) -> Entity:
    row = db.scalar(select(Entity).where(Entity.id == entity_id, Entity.organization_id == user.organization_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entity not found")
    return row


def _add_change_activity(db: Session, engagement: Engagement, actor: User, action: str, metadata: dict[str, Any] | None = None):
    append_activity(
        db,
        actor_id=actor.id,
        organization_id=actor.organization_id,
        entity_id=engagement.entity_id,
        engagement_id=engagement.id,
        action=action,
        object_type="engagement",
        object_id=engagement.id,
        metadata=metadata,
    )


@router.get("/engagements", response_model=list[EngagementResponse])
def list_engagements(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    query = select(Engagement).where(Engagement.organization_id == current_user.organization_id)
    if current_user.role == "client":
        query = query.where(Engagement.id.in_(client_engagement_ids(current_user)))
    return db.scalars(query.order_by(Engagement.id.desc())).all()


@router.post("/engagements", response_model=EngagementResponse, status_code=status.HTTP_201_CREATED)
def create_engagement(
    payload: EngagementCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_role(current_user, "admin", "partner", "manager", "preparer")
    entity = _entity_in_org(db, payload.entity_id, current_user)
    period_id = payload.financial_period_id
    if period_id is not None:
        period = db.scalar(
            select(FinancialPeriod).where(
                FinancialPeriod.id == period_id,
                FinancialPeriod.entity_id == entity.id,
            )
        )
        if period is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Financial period not found")
        if payload.period_start is not None and payload.period_start != period.period_start or payload.period_end is not None and payload.period_end != period.period_end:
            raise HTTPException(status_code=422, detail="Engagement dates must exactly match the financial period")
        period_start = period.period_start
        period_end = period.period_end
    else:
        period_start = payload.period_start
        period_end = payload.period_end
        if period_start is not None and period_end is not None:
            period = db.scalar(
                select(FinancialPeriod).where(
                    FinancialPeriod.entity_id == entity.id,
                    FinancialPeriod.period_start == period_start,
                    FinancialPeriod.period_end == period_end,
                )
            )
            if period is None:
                period = FinancialPeriod(entity_id=entity.id, period_start=period_start, period_end=period_end, source="planning")
                db.add(period)
                db.flush()
            period_id = period.id

    if (period_start is None) != (period_end is None) or (period_start is not None and period_end is not None and period_start > period_end):
        raise HTTPException(status_code=422, detail="Engagement period_start and period_end must be provided in chronological order")
    pack = get_pack(entity.rule_pack)
    row = Engagement(
        organization_id=current_user.organization_id,
        entity_id=entity.id,
        financial_period_id=period_id,
        name=payload.name,
        period_start=period_start,
        period_end=period_end,
        scope=payload.scope,
        letter_metadata=payload.engagement_letter_metadata or payload.letter_metadata,
        created_by_user_id=current_user.id,
        rule_pack_snapshot=pack.snapshot() if pack else None,
    )
    db.add(row)
    try:
        db.flush()
    except IntegrityError:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An engagement with this name and period already exists for the entity") from None
    db.add(EngagementMember(engagement_id=row.id, user_id=current_user.id, role=current_user.role, member_role=current_user.role))
    prepare_after_commit(db, entity.id)  # the books may have been imported first
    _add_change_activity(db, row, current_user, "engagement.created", {"status": row.status, "rule_pack": pack.name if pack else None})
    db.commit()
    db.refresh(row)
    return row


@router.get("/engagements/{engagement_id}", response_model=EngagementResponse)
def get_engagement(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _engagement(db, engagement_id, current_user)


@router.patch("/engagements/{engagement_id}", response_model=EngagementResponse)
def update_engagement(
    engagement_id: int,
    payload: EngagementUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    changes = payload.model_dump(exclude_unset=True)
    if "engagement_letter_metadata" in changes:
        changes["letter_metadata"] = changes.pop("engagement_letter_metadata")
    if "partner_user_id" in changes and changes["partner_user_id"] is not None:
        target = _actor_in_org(db, changes["partner_user_id"], current_user)
        if target.role not in {"partner", "admin"}:
            raise HTTPException(status_code=422, detail="partner_user_id must refer to a partner or administrator")
    final_start = changes.get("period_start", row.period_start)
    final_end = changes.get("period_end", row.period_end)
    if (final_start is None) != (final_end is None) or (final_start is not None and final_end is not None and final_start > final_end):
        raise HTTPException(status_code=422, detail="Engagement period_start and period_end must be provided in chronological order")
    if row.financial_period_id is not None:
        period = db.get(FinancialPeriod, row.financial_period_id)
        if period is not None and (final_start != period.period_start or final_end != period.period_end):
            raise HTTPException(status_code=422, detail="Engagement dates must exactly match the financial period")
    for key, value in changes.items():
        setattr(row, key, value)
    row.updated_at = utcnow()
    _add_change_activity(db, row, current_user, "engagement.updated", {"fields": sorted(changes)})
    db.commit()
    db.refresh(row)
    return row


@router.get("/engagements/{engagement_id}/planning", response_model=PlanningResponse)
def get_planning(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    materiality = db.scalar(
        select(MaterialityAssessment).where(MaterialityAssessment.engagement_id == row.id).order_by(MaterialityAssessment.id.desc())
    )
    sampling = db.scalar(select(SamplingPlan).where(SamplingPlan.engagement_id == row.id).order_by(SamplingPlan.id.desc()))
    from app.audit.planning import PLANNING_TRANSITIONS

    return PlanningResponse(
        engagement=row,
        status=row.status,
        allowed_transitions=sorted(PLANNING_TRANSITIONS.get(row.status, set())),
        members=db.scalars(select(EngagementMember).where(EngagementMember.engagement_id == row.id).order_by(EngagementMember.id)).all(),
        checklist=db.scalars(select(PlanningChecklist).where(PlanningChecklist.engagement_id == row.id).order_by(PlanningChecklist.id)).all(),
        risks=db.scalars(select(RiskAssessment).where(RiskAssessment.engagement_id == row.id).order_by(RiskAssessment.id)).all(),
        materiality=materiality,
        sampling=sampling,
        tasks=db.scalars(select(AuditTask).where(AuditTask.engagement_id == row.id).order_by(AuditTask.id)).all(),
        people=firm_people(db, row.organization_id),
    )


def planning_action(
    engagement_id: int,
    action: str,
    payload: TransitionRequest | None = None,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    target = {
        "prepare": "prepared",
        "submit": "under_review",
        "submit-for-review": "under_review",
        "submit_for_review": "under_review",
        "send-for-review": "under_review",
        "review": "under_review",
        "under-review": "under_review",
        "approve": "approved",
        "reject": "draft",
        "lock": "locked",
    }.get(action)
    if target is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Unknown planning action")
    transition_planning(db, row, target, current_user, payload.note if payload else None)
    db.commit()
    db.refresh(row)
    return row


@router.get("/engagements/{engagement_id}/planning/history", response_model=list[ActivityResponse])
def planning_history(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalars(
        select(AuditActivity).where(AuditActivity.engagement_id == row.id).order_by(AuditActivity.id)
    ).all()


@router.post("/engagements/{engagement_id}/planning/members", response_model=MemberResponse, status_code=status.HTTP_201_CREATED)
def add_member(
    engagement_id: int,
    payload: MemberCreate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager")
    _mutable(row)
    user = _actor_in_org(db, payload.user_id, current_user)
    if payload.role in {"admin", "partner"} and user.role not in {"admin", "partner"}:
        raise HTTPException(status_code=422, detail="Assigned partner/admin role requires a partner or administrator account")
    member = db.scalar(select(EngagementMember).where(EngagementMember.engagement_id == row.id, EngagementMember.user_id == user.id))
    if member is None:
        member = EngagementMember(engagement_id=row.id, user_id=user.id, role=payload.role, member_role=payload.role)
        db.add(member)
    else:
        member.role = payload.role
        member.member_role = payload.role
        member.is_active = True
    _add_change_activity(db, row, current_user, "engagement.member_added", {"user_id": user.id, "role": payload.role})
    db.commit()
    db.refresh(member)
    return member


@router.get("/engagements/{engagement_id}/planning/members", response_model=list[MemberResponse])
def list_members(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalars(select(EngagementMember).where(EngagementMember.engagement_id == row.id).order_by(EngagementMember.id)).all()


@router.post("/engagements/{engagement_id}/planning/checklist", response_model=ChecklistResponse, status_code=status.HTTP_201_CREATED)
def save_checklist(
    engagement_id: int,
    payload: ChecklistInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    key = payload.item_key or payload.key
    if not key:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="item_key is required")
    item = db.scalar(select(PlanningChecklist).where(PlanningChecklist.engagement_id == row.id, PlanningChecklist.item_key == key))
    if item is None:
        item = PlanningChecklist(engagement_id=row.id, item_key=key, title=payload.title)
        db.add(item)
    item.title = payload.title
    item.is_complete = payload.is_complete
    item.notes = payload.notes
    item.completed_by_user_id = current_user.id if payload.is_complete else None
    item.completed_at = utcnow() if payload.is_complete else None
    db.flush()
    _add_change_activity(db, row, current_user, "planning.checklist_updated", {"item_key": key, "is_complete": item.is_complete})
    db.commit()
    db.refresh(item)
    return item


@router.get("/engagements/{engagement_id}/planning/checklist", response_model=list[ChecklistResponse])
def list_checklist(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalars(select(PlanningChecklist).where(PlanningChecklist.engagement_id == row.id).order_by(PlanningChecklist.id)).all()


@router.post("/engagements/{engagement_id}/planning/risks", response_model=RiskResponse, status_code=status.HTTP_201_CREATED)
def add_risk(
    engagement_id: int,
    payload: RiskInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    risk = RiskAssessment(
        engagement_id=row.id,
        risk_area=payload.risk_area,
        description=payload.description,
        inherent_risk=payload.inherent_risk,
        control_risk=payload.control_risk,
        residual_risk=payload.residual_risk,
        risk_rating=payload.risk_rating,
        response=payload.response,
        rationale=payload.rationale,
        inputs_json=payload.inputs,
        calculation_result={"risk_rating": payload.risk_rating},
        assessed_by_user_id=current_user.id,
    )
    db.add(risk)
    db.flush()
    _add_change_activity(db, row, current_user, "planning.risk_added", {"risk_id": risk.id, "risk_area": risk.risk_area})
    db.commit()
    db.refresh(risk)
    return risk


@router.get("/engagements/{engagement_id}/planning/risks", response_model=list[RiskResponse])
def list_risks(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalars(select(RiskAssessment).where(RiskAssessment.engagement_id == row.id).order_by(RiskAssessment.id)).all()


@router.post("/engagements/{engagement_id}/planning/materiality", response_model=MaterialityResponse, status_code=status.HTTP_201_CREATED)
def save_materiality(
    engagement_id: int,
    payload: MaterialityInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    values = payload.model_dump(exclude_none=True)
    if payload.benchmark_amount is not None and payload.benchmark_value is None:
        values["benchmark_value"] = payload.benchmark_amount
    if payload.benchmark_percentage is not None and payload.percentage is None:
        values["percentage"] = payload.benchmark_percentage
    result = calculate_materiality(values)
    materiality = MaterialityAssessment(
        engagement_id=row.id,
        benchmark=payload.benchmark,
        benchmark_value=Decimal(result["benchmark_value"]) if result["benchmark_value"] is not None else None,
        percentage=Decimal(result["percentage"]),
        performance_percentage=Decimal(result["performance_percentage"]),
        trivial_error_percentage=Decimal(result["trivial_error_percentage"]),
        overall_materiality=Decimal(result["overall_materiality"]) if result["overall_materiality"] is not None else None,
        performance_materiality=Decimal(result["performance_materiality"]) if result["performance_materiality"] is not None else None,
        trivial_error=Decimal(result["trivial_error"]) if result["trivial_error"] is not None else None,
        inputs_json=_json_safe(values),
        calculation_result=result,
        prepared_by_user_id=current_user.id,
    )
    db.add(materiality)
    db.flush()
    _add_change_activity(db, row, current_user, "planning.materiality_saved", {"materiality_id": materiality.id, "calculation_version": "1"})
    db.commit()
    db.refresh(materiality)
    return materiality


@router.get("/engagements/{engagement_id}/planning/materiality", response_model=MaterialityResponse | None)
def get_materiality(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalar(select(MaterialityAssessment).where(MaterialityAssessment.engagement_id == row.id).order_by(MaterialityAssessment.id.desc()))


@router.post("/engagements/{engagement_id}/planning/sampling", response_model=SamplingResponse, status_code=status.HTTP_201_CREATED)
def save_sampling(
    engagement_id: int,
    payload: SamplingInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    values = payload.model_dump(exclude_none=True)
    result = calculate_sample_size(values)
    sampling = SamplingPlan(
        engagement_id=row.id,
        population_name=payload.population_name,
        population_size=result["population_size"],
        method=payload.method,
        sampling_method=payload.sampling_method,
        confidence_level=payload.confidence_level,
        tolerable_error=payload.tolerable_error,
        expected_error=payload.expected_error,
        sample_size=result["sample_size"],
        random_seed=payload.random_seed,
        inputs_json=_json_safe(values),
        calculation_result=result,
        prepared_by_user_id=current_user.id,
    )
    db.add(sampling)
    db.flush()
    _add_change_activity(db, row, current_user, "planning.sampling_saved", {"sampling_id": sampling.id, "calculation_version": "1"})
    db.commit()
    db.refresh(sampling)
    return sampling


@router.get("/engagements/{engagement_id}/planning/sampling", response_model=SamplingResponse | None)
def get_sampling(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalar(select(SamplingPlan).where(SamplingPlan.engagement_id == row.id).order_by(SamplingPlan.id.desc()))


@router.post("/engagements/{engagement_id}/planning/tasks", response_model=TaskResponse, status_code=status.HTTP_201_CREATED)
def add_task(
    engagement_id: int,
    payload: TaskInput,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    for user_id in (payload.assigned_to_user_id, payload.reviewer_user_id):
        if user_id is not None:
            _actor_in_org(db, user_id, current_user)
    task = AuditTask(engagement_id=row.id, **payload.model_dump())
    if task.status in {"done", "completed"}:
        task.completed_at = utcnow()
    db.add(task)
    db.flush()
    _add_change_activity(db, row, current_user, "planning.task_created", {"task_id": task.id})
    db.commit()
    db.refresh(task)
    return task


@router.get("/engagements/{engagement_id}/planning/tasks", response_model=list[TaskResponse])
def list_tasks(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    row = _engagement(db, engagement_id, current_user)
    return db.scalars(select(AuditTask).where(AuditTask.engagement_id == row.id).order_by(AuditTask.id)).all()


@router.patch("/engagements/{engagement_id}/planning/tasks/{task_id}", response_model=TaskResponse)
def update_task(
    engagement_id: int,
    task_id: int,
    payload: TaskUpdate,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    row = _engagement(db, engagement_id, current_user)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    _mutable(row)
    task = db.scalar(select(AuditTask).where(AuditTask.id == task_id, AuditTask.engagement_id == row.id))
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Task not found")
    changes = payload.model_dump(exclude_unset=True)
    for user_id in (changes.get("assigned_to_user_id"), changes.get("reviewer_user_id")):
        if user_id is not None:
            _actor_in_org(db, user_id, current_user)
    for key, value in changes.items():
        setattr(task, key, value)
    if task.status in {"done", "completed"}:
        task.completed_at = task.completed_at or utcnow()
    else:
        task.completed_at = None
    _add_change_activity(db, row, current_user, "planning.task_updated", {"task_id": task.id, "fields": sorted(changes)})
    db.commit()
    db.refresh(task)
    return task


# Keep the action route after child-resource routes so `/planning/checklist`,
# `/planning/tasks`, and similar paths are not captured as actions.
router.add_api_route(
    "/engagements/{engagement_id}/planning/{action}",
    planning_action,
    methods=["POST"],
    response_model=EngagementResponse,
)
