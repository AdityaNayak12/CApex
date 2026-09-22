"""Shared engagement lock and bulk-DML protections.

The API performs friendly 409 checks, while this session hook protects direct
ORM writes and relationship children.  Workpaper successor creation marks the
few inserts that are intentionally allowed after a lock.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import event, select
from sqlalchemy.orm import Session


LOCKED_ENGAGEMENT_MESSAGE = "locked engagement cannot be modified"


def require_mutable_engagement(engagement: Any) -> None:
    if getattr(engagement, "status", None) == "locked":
        from fastapi import HTTPException, status

        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=LOCKED_ENGAGEMENT_MESSAGE)


def _engagement_id(target: Any, connection: Any) -> int | None:
    """Resolve direct and relation-child engagement IDs without model cycles."""
    table = getattr(target.__class__, "__tablename__", "")
    if table == "engagements":
        return getattr(target, "id", None)
    direct = getattr(target, "engagement_id", None)
    if direct is not None:
        return direct
    if getattr(target, "workpaper_id", None) is not None:
        from app.audit.workpapers import Workpaper

        return connection.execute(select(Workpaper.engagement_id).where(Workpaper.id == target.workpaper_id)).scalar_one_or_none()
    if getattr(target, "reconciliation_id", None) is not None:
        from app.audit.reconciliations import Reconciliation

        return connection.execute(select(Reconciliation.engagement_id).where(Reconciliation.id == target.reconciliation_id)).scalar_one_or_none()
    if getattr(target, "exception_id", None) is not None:
        from app.db.models import AuditException

        return connection.execute(select(AuditException.engagement_id).where(AuditException.id == target.exception_id)).scalar_one_or_none()
    if getattr(target, "evidence_file_id", None) is not None:
        from app.audit.evidence import EvidenceFile

        return connection.execute(select(EvidenceFile.engagement_id).where(EvidenceFile.id == target.evidence_file_id)).scalar_one_or_none()
    if getattr(target, "evidence_request_id", None) is not None:
        from app.audit.evidence import EvidenceRequest

        return connection.execute(select(EvidenceRequest.engagement_id).where(EvidenceRequest.id == target.evidence_request_id)).scalar_one_or_none()
    return None


def _engagement_status(connection: Any, engagement_id: int | None) -> str | None:
    if engagement_id is None:
        return None
    from app.audit.planning import Engagement

    return connection.execute(select(Engagement.status).where(Engagement.id == engagement_id)).scalar_one_or_none()


def _is_sanctioned(target: Any) -> bool:
    return bool(
        getattr(target, "_allow_successor_creation", False)
        or getattr(target, "_allow_locked_successor_mutation", False)
        or getattr(target, "_allow_lock_transition", False)
    )


@event.listens_for(Session, "before_flush")
def _guard_locked_engagement_children(session: Session, flush_context: Any, instances: Any) -> None:
    # AuditActivity is the append-only record of the lock itself and remains
    # appendable after locking; its own mapper events guard update/delete.
    from app.db.models import AuditActivity

    for target in (*session.new, *session.dirty, *session.deleted):
        if isinstance(target, AuditActivity) or _is_sanctioned(target):
            continue
        engagement_id = _engagement_id(target, session.connection())
        if engagement_id is None:
            continue
        from app.audit.planning import Engagement
        scope = session.connection().execute(select(Engagement.organization_id, Engagement.entity_id).where(Engagement.id == engagement_id)).one_or_none()
        if scope is not None:
            target_org = getattr(target, "organization_id", None)
            if target_org is not None and target_org != scope[0]:
                raise ValueError("record is outside the engagement organization")
            target_entity = getattr(target, "entity_id", None)
            if target_entity is not None and target_entity != scope[1]:
                raise ValueError("record is outside the engagement entity")
        if _engagement_status(session.connection(), engagement_id) == "locked":
            raise ValueError(LOCKED_ENGAGEMENT_MESSAGE)


@event.listens_for(Session, "do_orm_execute")
def _guard_protected_bulk_dml(orm_execute_state: Any) -> None:
    if not (orm_execute_state.is_update or orm_execute_state.is_delete):
        return
    statement = orm_execute_state.statement
    if orm_execute_state.execution_options.get("allow_reconciliation_rebuild"):
        return
    tables: list[Any] = []
    table = getattr(statement, "table", None)
    if table is not None:
        tables.append(table)
    get_final_froms = getattr(statement, "get_final_froms", None)
    if get_final_froms is not None:
        tables.extend(get_final_froms())
    protected = {
        "audit_activities",
        "workpapers",
        "workpaper_versions",
        "workpaper_evidence_links",
        "workpaper_finding_links",
        "workpaper_review_notes",
        "control_questionnaires",
        "controls",
        "control_tests",
        "control_deficiencies",
        "review_points",
        "evidence_versions",
    }
    if any(getattr(item, "name", None) in protected for item in tables):
        raise ValueError("bulk DML is forbidden for protected audit records; use the sanctioned service")


def install_bulk_mapping_guards() -> None:
    if getattr(Session, "_audit_bulk_mapping_guards_installed", False):
        return
    original_update = Session.bulk_update_mappings
    original_insert = Session.bulk_insert_mappings
    protected = {"AuditActivity", "Workpaper", "WorkpaperVersion", "Control", "ControlTest", "ControlDeficiency", "ReviewPoint", "EvidenceVersion"}

    def guarded_update(self: Session, mapper: Any, mappings: list[dict[str, Any]], *args: Any, **kwargs: Any):
        name = getattr(getattr(mapper, "class_", mapper), "__name__", "")
        if name in protected:
            raise ValueError("bulk DML is forbidden for protected audit records; use the sanctioned service")
        return original_update(self, mapper, mappings, *args, **kwargs)

    def guarded_insert(self: Session, mapper: Any, mappings: list[dict[str, Any]], *args: Any, **kwargs: Any):
        name = getattr(getattr(mapper, "class_", mapper), "__name__", "")
        if name in protected:
            raise ValueError("bulk DML is forbidden for protected audit records; use the sanctioned service")
        return original_insert(self, mapper, mappings, *args, **kwargs)

    Session.bulk_update_mappings = guarded_update  # type: ignore[method-assign]
    Session.bulk_insert_mappings = guarded_insert  # type: ignore[method-assign]
    Session._audit_bulk_mapping_guards_installed = True


install_bulk_mapping_guards()


__all__ = ["LOCKED_ENGAGEMENT_MESSAGE", "require_mutable_engagement"]
