from __future__ import annotations

from datetime import date, datetime
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from pydantic import BaseModel
from sqlalchemy import and_, case, false, func, or_, select
from sqlalchemy.orm import Session, defer, joinedload

from app.audit.activity import get_engagement, require_auditor
from app.audit.correction_request import correction_item, to_xlsx
from app.audit.evidence import EvidenceRequest
from app.audit.findings import FINDING_STATES, LEGACY_FINDING_STATES, engagement_finding_scope, finding_payload, linked_evidence, update_finding
from app.audit.next_steps import OPEN_STATES
from app.audit.planning import Engagement
from app.auth.security import get_current_user
from app.db.models import AuditException, Entity, FinancialPeriod, LedgerAccount, ScrutinyRun, User
from app.db.session import get_db
from app.pagination import Page, page_params, paginate
from app.routers.analytics import unmapped_ledger_count


router = APIRouter(tags=["findings"])

ANALYTICS_FINDING_IDS = ("ANALYTICS-MAPPING", "ANALYTICS-VARIANCE", "ANALYTICS-TB-AGREEMENT")


def _finding_scope(latest_run_id: int | None):
    """Keep latest-run findings plus only source-lineaged analytics, TDS and AIS rows."""
    analytics = AuditException.scrutiny_run_id.is_(None) & (
        ((AuditException.rule_version == "analytics-v1") & AuditException.rule_id.in_(ANALYTICS_FINDING_IDS))
        | AuditException.rule_version.in_(("tds-v1", "ais-v1", "ais-v2"))
    )
    if latest_run_id is None:
        return analytics
    return (AuditException.scrutiny_run_id == latest_run_id) | analytics


class FindingUpdate(BaseModel):
    status: str
    auditor_notes: str | None = None
    assignee_id: int | None = None
    resolution_metadata: dict[str, Any] | None = None


class FindingListItem(BaseModel):
    """What the queue table needs; the prose and JSON blobs come from GET /findings/{id}."""
    id: int
    rule_name: str
    rule_id: str
    severity: str
    message: str
    entity_id: int
    ledger_account_id: int | None
    ledger_account_name: str | None = None
    journal_entry_id: int | None
    journal_refs: list[Any]
    journal_ref_count: int
    evidence_refs: list[dict[str, Any]]
    fingerprint: str | None
    status: str
    assignee_id: int | None
    auditor_notes: str | None
    apply_materiality: bool
    period_start: date
    period_end: date
    created_at: datetime


class FindingResponse(FindingListItem):
    explanation: str
    suggested_action: str | None
    documents_requested: list[str] = []
    # The evidence request raised for this finding, if its rule asks the client for documents.
    evidence_request: dict[str, Any] | None = None
    professional_reference: str | None
    account_refs: list[Any]
    source_reference: dict[str, Any]
    evidence_reference: dict[str, Any]
    materiality_behavior: dict[str, Any]
    resolution_metadata: dict[str, Any]


class FindingSummary(BaseModel):
    total: int
    by_status: dict[str, int]
    by_severity: dict[str, int]
    unassigned: int  # still open with nobody on it; status alone cannot say, as an open finding can have an assignee
    unmapped_ledgers: int = 0  # the engagement's own books; a branch's gaps show on the branch's engagement


def _scope_clause(db: Session, engagement: Any):
    """Every finding row in this engagement's scope: its period and the latest completed run (plus lineaged analytics / TDS rows)."""
    terms = [AuditException.entity_id == engagement.entity_id, engagement_finding_scope(db, engagement)]
    if engagement.period_start is not None:
        terms.append(AuditException.period_start == engagement.period_start)
    if engagement.period_end is not None:
        terms.append(AuditException.period_end == engagement.period_end)
    # Analytics findings are source-backed shared-workflow rows and do not
    # belong to a ScrutinyRun. Keep only their stable rule IDs and
    # analytics rule version; stale/manual null-run rows stay hidden.
    terms.append(_finding_scope(_latest_run_id(db, engagement)))
    return and_(*terms)


def _scoped_query(db: Session, engagement: Any):
    return select(AuditException).where(_scope_clause(db, engagement))


def branch_engagements(db: Session, engagement: Any) -> list[Engagement]:
    """Engagements of a group's branches for the same period; empty unless the engagement is on a group entity."""
    if engagement.period_start is None or engagement.period_end is None:
        return []
    return list(db.scalars(
        select(Engagement)
        .join(Entity, Entity.id == Engagement.entity_id)
        .where(
            Entity.parent_entity_id == engagement.entity_id,
            Engagement.organization_id == engagement.organization_id,
            Engagement.period_start == engagement.period_start,
            Engagement.period_end == engagement.period_end,
        )
        .order_by(Engagement.id)
    ))


def _queue_scope(db: Session, engagement: Any, branch_entity_id: int | None):
    """The queue's engagements and their findings query: on a group, the group plus every branch for the period (read-only view)."""
    engagements = [engagement, *branch_engagements(db, engagement)]
    if branch_entity_id is not None:
        engagements = [e for e in engagements if e.entity_id == branch_entity_id]
    clauses = [_scope_clause(db, e) for e in engagements]
    return engagements, select(AuditException).where(or_(*clauses) if clauses else false())


def _rows(db: Session, engagement_id: int, current_user: User, *, finding_id: int):
    engagement = get_engagement(db, engagement_id, current_user)
    query = _scoped_query(db, engagement).options(joinedload(AuditException.ledger_account)).where(AuditException.id == finding_id)
    row = db.scalars(query).first()
    if row is None:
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


# Same buckets as the UI's severityBucket(formatSeverity(...)): error/critical -> Critical, warning -> High, info -> Medium, rest Low.
_severity = func.lower(AuditException.severity)
SEVERITY_RANK = case((_severity.in_(("error", "critical")), 3), (_severity == "warning", 2), (_severity == "info", 1), else_=0)
SEVERITY_BUCKETS = {"Critical": 3, "High": 2, "Medium": 1, "Low": 0}

# Same packs as the UI's packFor(); the rule code is rule_id, falling back to rule_name like the payload does.
_rule_code = func.coalesce(AuditException.rule_id, AuditException.rule_name)
_PACK_FOR = _rule_code.startswith("FOR-", autoescape=True)
_PACK_MANUFACTURING = _rule_code.startswith("manufacturing_", autoescape=True)
_PACK_COMPLIANCE = _rule_code.startswith("SA-", autoescape=True) | (_rule_code == "tds_liability_check")
PACK_FILTERS = {
    "Forensic": _PACK_FOR,
    "Manufacturing": _PACK_MANUFACTURING & ~_PACK_FOR,
    "Compliance": _PACK_COMPLIANCE & ~_PACK_FOR & ~_PACK_MANUFACTURING,
    "Core": ~(_PACK_FOR | _PACK_MANUFACTURING | _PACK_COMPLIANCE),
}


def _search(query, text: str):
    """Match the queue's search box: finding code (F-0012 or 12), message, rule code, or ledger account name."""
    text = text.strip()
    matches = [
        AuditException.message.icontains(text, autoescape=True),
        _rule_code.icontains(text, autoescape=True),
        func.replace(_rule_code, "_", " ").icontains(text, autoescape=True),
        AuditException.ledger_account.has(LedgerAccount.name.icontains(text, autoescape=True)),
    ]
    code = text.upper().removeprefix("F-")
    if code.isdigit():
        matches.append(AuditException.id == int(code))
    return query.where(or_(*matches))


def _filtered(query, finding_status: str | None, severity: str | None, rule_name: str | None, severity_bucket: str | None = None, pack: str | None = None, q: str | None = None):
    if finding_status:
        if finding_status not in FINDING_STATES:
            raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown finding state: {finding_status}")
        legacy = [old for old, new in LEGACY_FINDING_STATES.items() if new == finding_status]
        query = query.where(AuditException.status.in_([finding_status, *legacy]))
    if severity:
        query = query.where(AuditException.severity == severity)
    if rule_name:
        query = query.where(AuditException.rule_name == rule_name)
    if severity_bucket:
        query = query.where(SEVERITY_RANK == SEVERITY_BUCKETS[severity_bucket])
    if pack:
        query = query.where(PACK_FILTERS[pack])
    if q and q.strip():
        query = _search(query, q)
    return query


@router.get("/engagements/{engagement_id}/findings", response_model=list[FindingListItem])
def list_findings(
    engagement_id: int,
    response: Response,
    finding_status: str | None = Query(None, alias="status"),
    severity: str | None = None,
    rule_name: str | None = None,
    severity_bucket: Literal["Critical", "High", "Medium", "Low"] | None = None,
    pack: Literal["Core", "Compliance", "Manufacturing", "Forensic"] | None = None,
    q: str | None = Query(None, max_length=200, description="Search code, message, rule code or account name"),
    sort: Literal["id", "severity"] = Query("id", description="id: newest first; severity: Critical first, newest first within a bucket"),
    branch_entity_id: int | None = Query(None, description="On a group engagement, only this branch's findings"),
    page: Page = Depends(page_params),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user)
    engagements, query = _queue_scope(db, engagement, branch_entity_id)
    query = query.options(
        joinedload(AuditException.ledger_account),
        # Prose and JSON blobs are not in the slim payload, so do not read them.
        defer(AuditException.explanation),
        defer(AuditException.suggested_action),
        defer(AuditException.account_refs),
        defer(AuditException.source_reference),
        defer(AuditException.evidence_reference),
        defer(AuditException.materiality_behavior),
        defer(AuditException.resolution_metadata),
    )
    order = (SEVERITY_RANK.desc(), AuditException.id.desc()) if sort == "severity" else (AuditException.id.desc(),)
    rows = paginate(db, _filtered(query, finding_status, severity, rule_name, severity_bucket, pack, q).order_by(*order), page, response)
    evidence: dict[int, list[dict[str, Any]]] = {}
    for scoped in engagements:  # evidence links belong to the branch's own engagement
        evidence.update(linked_evidence(db, scoped.id, [row.id for row in rows if row.entity_id == scoped.entity_id]))
    return [finding_payload(row, evidence.get(row.id, []), slim=True) for row in rows]


@router.get("/engagements/{engagement_id}/findings/summary", response_model=FindingSummary)
def findings_summary(
    engagement_id: int,
    branch_entity_id: int | None = Query(None, description="On a group engagement, only this branch's findings"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Counts over every finding in scope, so the queue's totals stay right when the list is capped."""
    engagement = get_engagement(db, engagement_id, current_user)
    scoped = _queue_scope(db, engagement, branch_entity_id)[1].order_by(None).subquery()
    by_status: dict[str, int] = {}
    unassigned = 0
    nobody = func.count().filter(scoped.c.assignee_id.is_(None))
    for state, count, without_assignee in db.execute(select(scoped.c.status, func.count(), nobody).group_by(scoped.c.status)):
        normalized = LEGACY_FINDING_STATES.get(state, state)
        by_status[normalized] = by_status.get(normalized, 0) + count
        if state in OPEN_STATES:
            unassigned += without_assignee
    by_severity = {sev: count for sev, count in db.execute(select(scoped.c.severity, func.count()).group_by(scoped.c.severity))}
    return FindingSummary(total=sum(by_status.values()), by_status=by_status, by_severity=by_severity, unassigned=unassigned, unmapped_ledgers=unmapped_ledger_count(db, engagement))


@router.get("/engagements/{engagement_id}/findings/correction-request")
def correction_request(
    engagement_id: int,
    format: Literal["json", "xlsx"] = "xlsx",
    ids: list[int] | None = Query(None, description="Only these findings; default is every unresolved one"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The unresolved findings with what the client must correct, for sending after the audit."""
    require_auditor(current_user)
    engagement = get_engagement(db, engagement_id, current_user)
    query = _scoped_query(db, engagement).options(joinedload(AuditException.ledger_account)).where(AuditException.status.in_(OPEN_STATES))
    if ids:
        query = query.where(AuditException.id.in_(ids))
    rows = db.scalars(query.order_by(SEVERITY_RANK.desc(), AuditException.id)).all()
    items = [correction_item(position, row) for position, row in enumerate(rows, start=1)]
    if format == "json":
        return items
    entity = db.get(Entity, engagement.entity_id)
    period = f"{engagement.period_start:%d %b %Y} to {engagement.period_end:%d %b %Y}" if engagement.period_start and engagement.period_end else "not set"
    content = to_xlsx(items, entity_name=entity.name if entity else "Client", period=period)
    return Response(content=content, media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    headers={"Content-Disposition": f'attachment; filename="corrections-engagement-{engagement.id}.xlsx"'})


@router.get("/engagements/{engagement_id}/findings/{finding_id}", response_model=FindingResponse)
def get_finding(engagement_id: int, finding_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement, row = _rows(db, engagement_id, current_user, finding_id=finding_id)
    request = db.scalar(select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.finding_fingerprint == row.fingerprint)) if row.fingerprint else None
    return {**finding_payload(row, linked_evidence(db, engagement.id, [row.id]).get(row.id, [])),
            "evidence_request": {"id": request.id, "status": request.status, "title": request.title} if request else None}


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
