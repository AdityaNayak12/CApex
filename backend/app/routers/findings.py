from __future__ import annotations

from datetime import date, datetime
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session, joinedload

from app.audit.activity import get_engagement
from app.audit.findings import FINDING_STATES, LEGACY_FINDING_STATES, engagement_finding_scope, finding_payload, linked_evidence, update_finding
from app.auth.security import get_current_user
from app.db.models import AuditException, FinancialPeriod, ScrutinyRun, User
from app.db.session import get_db
from app.pagination import Page, page_params, paginate


router = APIRouter(tags=["findings"])

ANALYTICS_FINDING_IDS = ("ANALYTICS-MAPPING", "ANALYTICS-VARIANCE")


def _finding_scope(latest_run_id: int | None):
    """Keep latest-run findings plus only source-lineaged analytics and TDS rows."""
    analytics = AuditException.scrutiny_run_id.is_(None) & (
        ((AuditException.rule_version == "analytics-v1") & AuditException.rule_id.in_(ANALYTICS_FINDING_IDS))
        | (AuditException.rule_version == "tds-v1")
    )
    if latest_run_id is None:
        return analytics
    return (AuditException.scrutiny_run_id == latest_run_id) | analytics


class FindingUpdate(BaseModel):
    status: str
    auditor_notes: str | None = None
    assignee_id: int | None = None
    resolution_metadata: dict[str, Any] | None = None


class FindingResponse(BaseModel):
    id: int
    rule_name: str
    rule_id: str
    severity: str
    message: str
    explanation: str
    suggested_action: str | None
    professional_reference: str | None
    entity_id: int
    ledger_account_id: int | None
    ledger_account_name: str | None = None
    journal_entry_id: int | None
    account_refs: list[Any]
    journal_refs: list[Any]
    source_reference: dict[str, Any]
    evidence_reference: dict[str, Any]
    evidence_refs: list[dict[str, Any]]
    fingerprint: str | None
    status: str
    assignee_id: int | None
    auditor_notes: str | None
    materiality_behavior: dict[str, Any]
    apply_materiality: bool
    resolution_metadata: dict[str, Any]
    period_start: date
    period_end: date
    created_at: datetime


def _rows(db: Session, engagement_id: int, current_user: User, *, finding_id: int | None = None):
    engagement = get_engagement(db, engagement_id, current_user)
    query = select(AuditException).options(joinedload(AuditException.ledger_account)).where(AuditException.entity_id == engagement.entity_id, engagement_finding_scope(db, engagement))
    if engagement.period_start is not None:
        query = query.where(AuditException.period_start == engagement.period_start)
    if engagement.period_end is not None:
        query = query.where(AuditException.period_end == engagement.period_end)
    latest_run_id = _latest_run_id(db, engagement)
    scope = _finding_scope(latest_run_id)
    if scope is not None:
        # Analytics findings are source-backed shared-workflow rows and do not
        # belong to a ScrutinyRun. Keep only their stable rule IDs and
        # analytics rule version; stale/manual null-run rows stay hidden.
        query = query.where(scope)
    if finding_id is not None:
        query = query.where(AuditException.id == finding_id)
    row = db.scalars(query.order_by(AuditException.id.desc())).first() if finding_id is not None else db.scalars(query.order_by(AuditException.id.desc())).all()
    if finding_id is not None and row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found")
    return engagement, row


def _latest_run_id(db: Session, engagement: Any) -> int | None:
    if engagement.period_start is None or engagement.period_end is None:
        return None
    return db.scalar(
        select(ScrutinyRun.id)
        .join(FinancialPeriod, FinancialPeriod.id == ScrutinyRun.financial_period_id)
        .where(
            FinancialPeriod.entity_id == engagement.entity_id,
            FinancialPeriod.period_start == engagement.period_start,
            FinancialPeriod.period_end == engagement.period_end,
            ScrutinyRun.status == "COMPLETED",
        )
        .order_by(ScrutinyRun.id.desc())
        .limit(1)
    )


@router.get("/engagements/{engagement_id}/findings", response_model=list[FindingResponse])
def list_findings(
    engagement_id: int,
    response: Response,
    finding_status: str | None = Query(None, alias="status"),
    severity: str | None = None,
    rule_name: str | None = None,
    page: Page = Depends(page_params),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user)
    query = select(AuditException).options(joinedload(AuditException.ledger_account)).where(AuditException.entity_id == engagement.entity_id, engagement_finding_scope(db, engagement))
    if engagement.period_start is not None:
        query = query.where(AuditException.period_start == engagement.period_start)
    if engagement.period_end is not None:
        query = query.where(AuditException.period_end == engagement.period_end)
    latest_run_id = _latest_run_id(db, engagement)
    scope = _finding_scope(latest_run_id)
    if scope is not None:
        query = query.where(scope)
    if finding_status:
        if finding_status not in FINDING_STATES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown finding state: {finding_status}")
        legacy = [old for old, new in LEGACY_FINDING_STATES.items() if new == finding_status]
        query = query.where(AuditException.status.in_([finding_status, *legacy]))
    if severity:
        query = query.where(AuditException.severity == severity)
    if rule_name:
        query = query.where(AuditException.rule_name == rule_name)
    rows = paginate(db, query.order_by(AuditException.id.desc()), page, response)
    evidence = linked_evidence(db, engagement_id, [row.id for row in rows])
    return [finding_payload(row, evidence.get(row.id, [])) for row in rows]


@router.get("/engagements/{engagement_id}/findings/{finding_id}", response_model=FindingResponse)
def get_finding(engagement_id: int, finding_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement, row = _rows(db, engagement_id, current_user, finding_id=finding_id)
    return finding_payload(row, linked_evidence(db, engagement.id, [row.id]).get(row.id, []))


@router.patch("/engagements/{engagement_id}/findings/{finding_id}", response_model=FindingResponse)
def patch_finding(engagement_id: int, finding_id: int, payload: FindingUpdate, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement, row = _rows(db, engagement_id, current_user, finding_id=finding_id)
    fields = getattr(payload, "model_fields_set", set())
    update_finding(
        db,
        engagement,
        row,
        current_user,
        state=payload.status,
        auditor_notes=payload.auditor_notes if "auditor_notes" in fields else row.auditor_notes,
        assignee_id=payload.assignee_id if "assignee_id" in fields else row.assignee_id,
        resolution_metadata=payload.resolution_metadata,
    )
    return finding_payload(row, linked_evidence(db, engagement.id, [row.id]).get(row.id, []))
