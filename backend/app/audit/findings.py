"""Finding identity and state transitions shared by the findings API and scrutiny."""

from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import and_, exists, func, or_, select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.lineage import scoped_to_engagement, unambiguous_legacy_engagement
from app.audit.next_steps import next_steps
from app.audit.evidence import EvidenceFile, EvidenceLink
from app.audit.planning import Engagement
from app.audit.workpapers import WorkpaperFindingLink
from app.db.models import AuditException, ReviewAction, User
from app.clock import utcnow
from app.financials.models import Adjustment


FINDING_STATES = ("open", "assigned", "investigating", "client_query", "resolved", "accepted_risk", "false_positive")
LEGACY_FINDING_STATES = {"PENDING": "open", "REVIEWED": "investigating", "CLEARED": "resolved"}


def finding_fingerprint(exception: AuditException) -> str:
    """Stable identity for rerun carry-forward; amounts in prose do not affect it."""
    canonical_message = re.sub(r"[-+]?\d[\d,]*(?:\.\d+)?", "#", (exception.message or "").lower())
    if (exception.rule_id or exception.rule_name).startswith("FOR-") and exception.journal_refs:
        refs = json.dumps(sorted((str(ref) for ref in exception.journal_refs)), separators=(",", ":"))
        source_id = (exception.source_reference or {}).get("source_document_id")
        material = f"{exception.rule_id or exception.rule_name}|{exception.entity_id}|{exception.ledger_account_id or 'entity'}|{refs}|{source_id or ''}"
    else:
        material = f"{exception.rule_name}|{exception.ledger_account_id or 'entity'}|{canonical_message}"
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


FINDING_TRANSITIONS = {
    "open": {"open", "assigned", "investigating", "client_query", "false_positive"},
    "assigned": {"assigned", "open", "investigating", "client_query"},
    "investigating": {"investigating", "open", "client_query", "resolved", "accepted_risk", "false_positive"},
    "client_query": {"client_query", "open", "investigating", "resolved", "false_positive"},
    "resolved": {"resolved", "open", "investigating"},
    "accepted_risk": {"accepted_risk", "open", "investigating"},
    "false_positive": {"false_positive", "open", "investigating"},
}


def worked_on_finding():
    """Someone changed the finding's state or tied evidence, a workpaper or an adjustment to it."""
    return or_(
        AuditException.status.not_in(("open", "PENDING")),
        AuditException.review_actions.any(),
        exists().where(EvidenceLink.target_type == "exception", EvidenceLink.target_id == AuditException.id),
        exists().where(WorkpaperFindingLink.exception_id == AuditException.id),
        exists().where(Adjustment.finding_id == AuditException.id),
    )


def reviewable_finding():
    """Drop the old one-per-ledger "not mapped" rows, which nothing closed once the ledger was mapped.

    A mapping gap is now a count on the queue (see unmapped_ledger_count). Rows someone worked on stay visible.
    """
    return or_(func.coalesce(AuditException.rule_id, "") != "ANALYTICS-MAPPING", worked_on_finding())


def engagement_finding_scope(db: Session, engagement: Engagement):
    """Return the engagement's reviewable findings, with safe legacy backfill support."""
    explicit = and_(AuditException.engagement_id == engagement.id, reviewable_finding())
    if engagement.period_start is None or engagement.period_end is None:
        return explicit
    period_start = Engagement.period_start.is_(None) if engagement.period_start is None else Engagement.period_start == engagement.period_start
    period_end = Engagement.period_end.is_(None) if engagement.period_end is None else Engagement.period_end == engagement.period_end
    same_period = and_(period_start, period_end)
    count = db.scalar(select(func.count(Engagement.id)).where(Engagement.entity_id == engagement.entity_id, or_(same_period, Engagement.period_start.is_(None), Engagement.period_end.is_(None)))) or 0
    # A NULL engagement_id is only safe to derive while this entity/period has
    # one engagement. Once it is ambiguous, legacy rows stay out of every pack.
    return explicit if count != 1 else or_(explicit, and_(AuditException.engagement_id.is_(None), reviewable_finding()))


def linked_evidence(db: Session, engagement_id: int, exception_ids: list[int]) -> dict[int, list[dict[str, Any]]]:
    if not exception_ids:
        return {}
    rows = db.scalars(
        select(EvidenceLink)
        .join(EvidenceFile, EvidenceFile.id == EvidenceLink.evidence_file_id)
        .where(
            EvidenceLink.engagement_id == engagement_id,
            EvidenceFile.engagement_id == engagement_id,
            EvidenceLink.organization_id == EvidenceFile.organization_id,
            EvidenceLink.target_type == "exception",
            EvidenceLink.target_id.in_(exception_ids),
        )
    ).all()
    result: dict[int, list[dict[str, Any]]] = {}
    engagement = db.get(Engagement, engagement_id)
    if engagement is None or not rows:
        return result
    # One query for every target, not one per link.
    targets = {t.id: t for t in db.scalars(select(AuditException).where(AuditException.id.in_({row.target_id for row in rows})))}
    legacy_owner: dict[tuple, int | None] = {}  # one lookup per period for rows with no engagement_id

    def in_scope(target: AuditException) -> bool:
        if target.engagement_id is not None or target.entity_id != engagement.entity_id:
            return scoped_to_engagement(db, target, engagement)
        key = (target.period_start, target.period_end)
        if key not in legacy_owner:
            legacy_owner[key] = unambiguous_legacy_engagement(db, entity_id=engagement.entity_id, period_start=key[0], period_end=key[1])
        return legacy_owner[key] == engagement.id

    for row in rows:
        target = targets.get(row.target_id)
        if target is None or not in_scope(target):
            continue
        result.setdefault(row.target_id, []).append({"id": row.id, "evidence_file_id": row.evidence_file_id, "target_type": row.target_type, "target_id": row.target_id})
    return result


LIST_JOURNAL_REFS = 5  # the list shows a short voucher label; the full refs come from GET /findings/{id}


def finding_payload(exception: AuditException, evidence_refs: list[dict[str, Any]] | None = None, *, slim: bool = False) -> dict[str, Any]:
    """Full finding row, or with slim=True only what the queue table needs (no prose, JSON blobs or capped journal refs)."""
    journal_refs = exception.journal_refs or []
    payload = {
        "id": exception.id,
        "rule_name": exception.rule_id or exception.rule_name,
        "rule_id": exception.rule_id or exception.rule_name,
        "severity": exception.severity,
        "message": exception.message,
        "entity_id": exception.entity_id,
        "ledger_account_id": exception.ledger_account_id,
        "ledger_account_name": exception.ledger_account.name if exception.ledger_account else None,
        "journal_entry_id": exception.journal_entry_id,
        "journal_refs": journal_refs[:LIST_JOURNAL_REFS] if slim else journal_refs,
        "journal_ref_count": len(journal_refs),
        "evidence_refs": evidence_refs or [],
        "fingerprint": exception.fingerprint,
        "status": LEGACY_FINDING_STATES.get(exception.status, exception.status),
        "assignee_id": exception.assignee_id,
        "auditor_notes": exception.auditor_notes,
        "apply_materiality": exception.apply_materiality,
        "period_start": exception.period_start,
        "period_end": exception.period_end,
        "created_at": exception.created_at,
    }
    if slim:
        return payload
    action, documents = next_steps(exception)
    return {
        **payload,
        "explanation": exception.explanation or exception.message,
        "suggested_action": action,
        "documents_requested": documents,
        "professional_reference": exception.professional_reference,
        "account_refs": exception.account_refs or [],
        "source_reference": exception.source_reference or {},
        "evidence_reference": exception.evidence_reference or {},
        "materiality_behavior": exception.materiality_behavior or {},
        "resolution_metadata": exception.resolution_metadata or {},
    }


def update_finding(
    db: Session,
    engagement: Engagement,
    exception: AuditException,
    actor: User,
    *,
    state: str,
    auditor_notes: str | None = None,
    assignee_id: int | None = None,
    resolution_metadata: dict[str, Any] | None = None,
) -> AuditException:
    require_role(actor, "admin", "partner", "manager", "preparer")
    require_mutable_engagement(engagement)
    if state not in FINDING_STATES:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Unknown finding state: {state}")
    if not scoped_to_engagement(db, exception, engagement):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Finding not found")
    current_state = LEGACY_FINDING_STATES.get(exception.status, exception.status)
    if state not in FINDING_TRANSITIONS.get(current_state, set()):
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Cannot transition finding from {current_state} to {state}")
    if assignee_id is not None:
        assignee = db.scalar(select(User).where(User.id == assignee_id, User.organization_id == actor.organization_id))
        if assignee is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Assignee not found")
    exception.status = state
    exception.assignee_id = assignee_id
    exception.auditor_notes = auditor_notes
    metadata = dict(exception.resolution_metadata or {})
    metadata.update(resolution_metadata or {})
    if state in {"resolved", "accepted_risk", "false_positive"}:
        metadata.update({"resolved_by_user_id": actor.id, "resolved_at": utcnow().isoformat()})
    exception.resolution_metadata = metadata
    db.add(ReviewAction(exception_id=exception.id, user_id=actor.id, status=state, auditor_notes=auditor_notes))
    append_activity(db, actor_id=actor.id, organization_id=actor.organization_id, entity_id=engagement.entity_id,
                    engagement_id=engagement.id, action="finding.updated", object_type="exception", object_id=exception.id,
                    metadata={"status": state, "assignee_id": assignee_id})
    db.commit()
    db.refresh(exception)
    return exception


__all__ = ["FINDING_STATES", "FINDING_TRANSITIONS", "engagement_finding_scope", "finding_fingerprint", "finding_payload", "linked_evidence", "reviewable_finding", "update_finding", "worked_on_finding"]
