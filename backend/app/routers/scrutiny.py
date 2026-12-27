"""Dataset readiness, the scrutiny run itself, and the exceptions it raises."""

import logging
from functools import partial
from typing import Any, List, Optional
from decimal import Decimal
from datetime import datetime, date
from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, select
from pydantic import BaseModel, ConfigDict

from app.db.session import get_db
from app import jobs
from app.audit.planning import Engagement, MaterialityAssessment
from app.audit.activity import append_activity, require_auditor
from app.audit.immutability import require_mutable_engagement
from app.audit.checklist import build_checklist, checklist_items
from app.audit.next_steps import request_documents
from app.db.models import AuditException, Entity, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, ReviewAction, ScrutinyRun, TrialBalanceSnapshot, User
from app.ingestion.datasets import dataset_summary, resolve_active_dataset
from app.ingestion.pipeline import _json_safe
from app.ingestion.schema import SourceFamily
from app.rules.engine import rule_set_version, run_scrutiny, uploaded_trial_balance_balances
from app.rules.rulepack import RulePack, get_pack
from app.audit.findings import finding_fingerprint, reviewable_finding
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.pagination import Page, page_params, paginate
from app.clock import utcnow

logger = logging.getLogger(__name__)
router = APIRouter(tags=["scrutiny"])


class ExceptionResponse(BaseModel):
    id: int
    rule_name: str
    severity: str
    message: str
    ledger_account_name: Optional[str] = None
    status: str
    auditor_notes: Optional[str] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ExceptionUpdate(BaseModel):
    status: str
    auditor_notes: Optional[str] = None


class ScrutinyRunSummary(BaseModel):
    status: str
    exceptions_count: int
    scrutiny_run_id: Optional[int] = None


def _canonical_period_snapshots(
    db: Session,
    entity: Entity,
    dataset: dict[str, Any],
    accounts: list[LedgerAccount],
    period_start: date,
    period_end: date,
) -> list[TrialBalanceSnapshot]:
    """Adapt resolver-selected canonical rows to the legacy rule-engine input."""
    source_ids = dataset["source_batch_ids"]
    historical_ids = db.scalars(
        select(ImportBatch.id).where(
            ImportBatch.entity_id == entity.id,
            ImportBatch.status == "ACTIVE",
            ImportBatch.source_family == dataset["source_family"],
            ImportBatch.coverage_end < period_start,
        )
    ).all() if dataset["source_family"] else []
    snapshot_ids = sorted(set(source_ids) | set(historical_ids))
    snapshots: list[TrialBalanceSnapshot] = []
    if snapshot_ids:
        snapshots.extend(db.execute(
            select(TrialBalanceSnapshot).where(
                TrialBalanceSnapshot.entity_id == entity.id,
                TrialBalanceSnapshot.import_batch_id.in_(snapshot_ids),
                TrialBalanceSnapshot.period_end < period_start,
            ).order_by(TrialBalanceSnapshot.period_end, TrialBalanceSnapshot.id)
        ).scalars().all())
        current_snapshots = db.execute(
            select(TrialBalanceSnapshot).where(
                TrialBalanceSnapshot.entity_id == entity.id,
                TrialBalanceSnapshot.import_batch_id.in_(source_ids),
                TrialBalanceSnapshot.period_start == period_start,
                TrialBalanceSnapshot.period_end == period_end,
            ).order_by(TrialBalanceSnapshot.id)
        ).scalars().all()
        if current_snapshots:
            snapshots.extend(current_snapshots)
            return snapshots

    account_by_key = {
        str(account.external_code or account.name): account
        for account in accounts
    }
    account_keys = {account.id: key for key, account in account_by_key.items()}
    opening = {str(key): Decimal(str(value)) for key, value in dataset["opening_balances"].items()}
    before: dict[str, Decimal] = {}
    current: dict[str, Decimal] = {}
    if source_ids:
        entries = db.execute(
            select(JournalEntry).where(
                JournalEntry.entity_id == entity.id,
                JournalEntry.import_batch_id.in_(source_ids),
            ).order_by(JournalEntry.posting_date, JournalEntry.id)
        ).scalars().all()
        entry_by_id = {entry.id: entry for entry in entries}
        lines = db.execute(
            select(JournalLine).join(JournalEntry).where(
                JournalEntry.entity_id == entity.id,
                JournalEntry.import_batch_id.in_(source_ids),
            )
        ).scalars().all()
        for line in lines:
            entry = entry_by_id.get(line.journal_entry_id)
            if entry is None or entry.posting_date is None:
                continue
            key = account_keys.get(line.ledger_account_id)
            if key is None:
                continue
            amount = abs(Decimal(str(line.amount)))
            signed = -amount if line.side == "credit" else amount
            posting_date = entry.posting_date
            if posting_date < period_start:
                before[key] = before.get(key, Decimal("0")) + signed
            elif posting_date <= period_end:
                current[key] = current.get(key, Decimal("0")) + signed

    legacy_batch_id = dataset["active_batch_ids"][0] if dataset["active_batch_ids"] else None
    for key, account in account_by_key.items():
        if key not in opening:
            continue
        opening_balance = opening[key] + before.get(key, Decimal("0"))
        movement = current.get(key, Decimal("0"))
        snapshots.append(TrialBalanceSnapshot(
            import_batch_id=legacy_batch_id,
            entity_id=entity.id,
            ledger_account_id=account.id,
            ledger_account=account,
            period_start=period_start,
            period_end=period_end,
            opening_balance=opening_balance,
            total_debits=max(movement, Decimal("0")),
            total_credits=max(-movement, Decimal("0")),
            closing_balance=opening_balance + movement,
        ))
    return snapshots


def _scrutiny_readiness(db: Session, entity_id: int, period_start: date, resolve=resolve_active_dataset) -> tuple[dict, str | None, dict]:
    """Single source of truth for the scrutiny-run gate and the dataset-readiness GET.

    The run needs the per-ledger balances, so it resolves in full; the GET passes the stored summary.
    """
    financial_year = period_start.year if period_start.month >= 4 else period_start.year - 1
    dataset = resolve(db, entity_id, financial_year=financial_year)
    active_ids = set(dataset["active_batch_ids"])
    canonical_ids = set(db.scalars(
        select(ImportBatch.id).where(ImportBatch.id.in_(active_ids or {-1}), ImportBatch.journal_entries.any())
    ).all())
    legacy_snapshot_ids = set(db.scalars(
        select(ImportBatch.id).where(
            ImportBatch.id.in_(active_ids or {-1}),
            ImportBatch.source == "xlsx_trial_balance",
        )
    ).all())
    if dataset["source_family"] == SourceFamily.TRIAL_BALANCE.value:
        # An uploaded trial balance has balances but no vouchers: the balance rules run, journal checks cannot.
        dataset["warnings"].append(
            "Scrutiny on a trial balance checks balances only; journal checks such as round amounts and weekend postings need vouchers and are skipped."
        )
        if dataset["readiness"] == "PARTIAL":
            # A trial balance to 30 Sep is complete as at that date: an interim review, not a gap in the books.
            covered = dataset["coverage"][0]
            dataset["warnings"].append(
                f"The trial balance covers {covered['start']} to {covered['end']}, not the whole financial year; findings are as at {covered['end']}."
            )
        if dataset["readiness"] in {"READY", "PARTIAL"}:
            dataset["readiness"] = "READY_WITH_WARNINGS"
    elif (active_ids - canonical_ids) or legacy_snapshot_ids:
        dataset["readiness"] = "INVALID"
        dataset["errors"].append(
            "Active scrutiny datasets require canonical journal entries; legacy trial-balance snapshots are not supported."
        )
    message: str | None = None
    baseline = dataset["baseline_coverage"]
    if dataset["readiness"] not in {"READY", "READY_WITH_WARNINGS"}:
        if not baseline.get("complete"):
            message = "Dataset is not ready for scrutiny: a complete account-level opening baseline is required."
        elif dataset["gaps"]:
            message = "Dataset is not ready for scrutiny: complete financial-year period coverage is required."
        else:
            message = "Dataset is not ready for scrutiny: resolve the reported ingestion validation issues first."
    detail = _json_safe({
        "message": message,
        "readiness": dataset["readiness"],
        "baseline_requirement": {
            "required": True,
            "present": baseline.get("present", False),
            "complete": baseline.get("complete", False),
            "reason": "Provide a signed, account-level prior-year closing trial balance.",
        },
        "baseline_coverage": baseline,
        "gaps": dataset["gaps"],
        "errors": dataset["errors"],
        "warnings": dataset["warnings"],
        "active_batch_ids": dataset["active_batch_ids"],
        "source_batch_ids": dataset["source_batch_ids"],
        "source_lineage": {
            "source_family": dataset["source_family"],
            "active_batch_ids": dataset["active_batch_ids"],
            "baseline_batch_ids": dataset["baseline_batch_ids"],
            "selected_batch_ids": dataset["selected_batch_ids"],
            "coverage": dataset["coverage"],
            "replaced_batch_ids": dataset["replaced_batch_ids"],
            "excluded_batch_ids": dataset["excluded_batch_ids"],
        },
        "dataset_fingerprint": dataset["dataset_fingerprint"],
    })
    return dataset, message, detail


@router.get("/entities/{entity_id}/dataset-readiness")
def get_dataset_readiness(
    entity_id: int,
    period_start: date = Query(...),
    period_end: date = Query(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Dataset readiness for a period, computed by the same gate scrutiny-run enforces."""
    require_auditor(current_user)
    entity = db.execute(
        select(Entity.id).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )
    dataset, _message, detail = _scrutiny_readiness(db, entity_id, period_start, partial(dataset_summary, store=True))
    return _json_safe({
        **detail,
        "entity_id": entity_id,
        "source_family": dataset["source_family"],
        "validation_report": {"coverage_start": period_start, "coverage_end": period_end},
    })


@router.post("/entities/{entity_id}/scrutiny-run", response_model=ScrutinyRunSummary, dependencies=[Depends(limit_heavy)])
def trigger_scrutiny_run(
    entity_id: int,
    period_start: date = Query(...),
    period_end: date = Query(...),
    engagement_id: int | None = Query(None, description="Explicit engagement scope when the entity has overlapping or periodless engagements."),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Trigger the rules engine scrutiny run for the specified entity and period.
    """
    require_auditor(current_user)
    entity = db.execute(
        select(Entity).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )

    if jobs.async_enabled():
        _scrutiny_target(db, entity, current_user, period_start, period_end, engagement_id)
        return jobs.enqueue_job(db, kind="scrutiny_run", user=current_user, entity=entity, params={
            "period_start": period_start.isoformat(),
            "period_end": period_end.isoformat(),
            "engagement_id": engagement_id,
        })
    return execute_scrutiny_run(db, entity, current_user, period_start=period_start, period_end=period_end, engagement_id=engagement_id)


def _scrutiny_target(
    db: Session,
    entity: Entity,
    current_user: User,
    period_start: date,
    period_end: date,
    engagement_id: int | None,
) -> tuple[int | None, RulePack | None]:
    """Resolve the engagement and rule pack and refuse a locked engagement; checked again by the worker."""
    entity_id = entity.id
    target_engagement_id: int | None = None
    entity_engagements = db.scalars(select(Engagement).where(
        Engagement.organization_id == current_user.organization_id,
        Engagement.entity_id == entity_id,
    ).order_by(Engagement.id)).all()
    if engagement_id is not None:
        selected_engagement = next((item for item in entity_engagements if item.id == engagement_id), None)
        if selected_engagement is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found for this entity.")
        if (
            (selected_engagement.period_start is not None and selected_engagement.period_start != period_start)
            or (selected_engagement.period_end is not None and selected_engagement.period_end != period_end)
        ):
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Scrutiny period does not match the requested engagement.")
        target_engagement_id = selected_engagement.id
    else:
        period_matches = [item for item in entity_engagements if item.period_start == period_start and item.period_end == period_end]
        periodless = [item for item in entity_engagements if item.period_start is None or item.period_end is None]
        if periodless:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "message": "An explicit engagement_id is required because this entity has a periodless engagement.",
                "engagement_ids": [item.id for item in periodless],
            })
        if len(period_matches) > 1:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail={
                "message": "An explicit engagement_id is required because multiple engagements share this entity and period.",
                "engagement_ids": [item.id for item in period_matches],
            })
        if period_matches:
            target_engagement_id = period_matches[0].id
    target_engagement = db.get(Engagement, target_engagement_id) if target_engagement_id is not None else None
    if target_engagement is not None:
        require_mutable_engagement(target_engagement)
    # An engagement runs the pack pinned at its creation; engagements from before pinning use the entity's live pack.
    pinned = target_engagement.rule_pack_snapshot if target_engagement is not None else None
    pack = RulePack.from_snapshot(pinned) if pinned else get_pack(entity.rule_pack)
    return target_engagement_id, pack


def _run_materiality(db: Session, entity: Entity, engagement_id: int | None) -> tuple[Decimal, str]:
    """The threshold a run applies: the engagement's planned performance materiality, else its overall, else the entity's."""
    planned = db.scalar(
        select(MaterialityAssessment).where(MaterialityAssessment.engagement_id == engagement_id).order_by(MaterialityAssessment.id.desc())
    ) if engagement_id is not None else None
    if planned is not None and planned.performance_materiality is not None:
        return planned.performance_materiality, "planning_performance"
    if planned is not None and planned.overall_materiality is not None:
        return planned.overall_materiality, "planning_overall"
    return entity.materiality_threshold, "entity"


def execute_scrutiny_run(
    db: Session,
    entity: Entity,
    current_user: User,
    *,
    period_start: date,
    period_end: date,
    engagement_id: int | None,
) -> ScrutinyRunSummary:
    """The scrutiny run itself; run by the inline route and by the background worker."""
    entity_id = entity.id
    target_engagement_id, pack = _scrutiny_target(db, entity, current_user, period_start, period_end, engagement_id)
    dataset, message, detail = _scrutiny_readiness(db, entity_id, period_start)
    if message is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)

    accounts = db.execute(
        select(LedgerAccount).where(LedgerAccount.entity_id == entity_id)
    ).scalars().all()

    financial_period = db.execute(select(FinancialPeriod).where(
        FinancialPeriod.entity_id == entity_id,
        FinancialPeriod.period_start == period_start,
        FinancialPeriod.period_end == period_end,
    ).order_by(FinancialPeriod.id.desc())).scalars().first()
    if not financial_period:
        financial_period = FinancialPeriod(
            entity_id=entity_id,
            period_start=period_start,
            period_end=period_end,
            source=dataset["source_family"] or "canonical",
        )
        db.add(financial_period)
        db.flush()

    active_batch = db.execute(select(ImportBatch).where(
        ImportBatch.financial_period_id == financial_period.id,
        ImportBatch.status == "ACTIVE",
        or_(ImportBatch.kind.is_(None), ImportBatch.kind == "journal"),
    ).order_by(ImportBatch.id.desc())).scalar_one_or_none()
    if not active_batch and not dataset["active_batch_ids"]:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="This period has no active import batch.")

    snapshots = _canonical_period_snapshots(
        db, entity, dataset, accounts, period_start, period_end
    )
    entries = []
    pack_needs_entries = bool(pack and pack.needs_entries)
    if pack_needs_entries:
        entries = db.execute(
            select(JournalEntry)
            .options(joinedload(JournalEntry.lines).joinedload(JournalLine.ledger_account))
            .where(
                JournalEntry.entity_id == entity.id,
                JournalEntry.import_batch_id.in_(dataset["source_batch_ids"] or {-1}),
            )
            .order_by(JournalEntry.posting_date, JournalEntry.id)
        ).scalars().unique().all()

    previous_run = db.execute(select(ScrutinyRun).where(
        ScrutinyRun.financial_period_id == financial_period.id,
        ScrutinyRun.status == "COMPLETED",
    ).order_by(ScrutinyRun.id.desc())).scalars().first()
    existing_exceptions = []
    if previous_run:
        existing_exceptions = db.execute(select(AuditException).where(
            AuditException.scrutiny_run_id == previous_run.id
        )).scalars().all()
    
    preserve_map = {}
    for old_exc in existing_exceptions:
        key = old_exc.fingerprint or finding_fingerprint(old_exc)
        if (
            old_exc.status != "PENDING"
            or old_exc.auditor_notes
            or old_exc.assignee_id is not None
            or old_exc.resolution_metadata
        ):
            preserve_map[key] = {
                "status": old_exc.status,
                "auditor_notes": old_exc.auditor_notes,
                "assignee_id": old_exc.assignee_id,
                "resolution_metadata": dict(old_exc.resolution_metadata or {}),
            }

    scrutiny_run = ScrutinyRun(
        entity_id=entity_id,
        financial_period_id=financial_period.id,
        import_batch_id=(active_batch.id if active_batch else dataset["active_batch_ids"][0]),
        triggered_by_user_id=current_user.id,
        rule_set_version=rule_set_version(pack),
        status="RUNNING",
        dataset_fingerprint=dataset["dataset_fingerprint"],
        source_batch_ids=dataset["source_batch_ids"],
    )
    db.add(scrutiny_run)
    db.flush()
    materiality, materiality_source = _run_materiality(db, entity, target_engagement_id)
    if pack_needs_entries:
        exceptions = run_scrutiny(
            entity, accounts, snapshots, period_start, period_end, pack,
            entries=entries, settings=getattr(entity, "forensic_settings", None), materiality=materiality,
        )
    else:
        exceptions = run_scrutiny(entity, accounts, snapshots, period_start, period_end, pack, materiality=materiality)
    if dataset["source_family"] == SourceFamily.TRIAL_BALANCE.value:
        report = db.get(ImportBatch, dataset["coverage"][0]["batch_id"]).validation_report or {}
        difference = uploaded_trial_balance_balances(entity, snapshots, period_start, period_end, report.get("left_out", ""))
        if difference:  # says more than the general rule's finding, which also drops one under materiality
            exceptions = [exc for exc in exceptions if exc.rule_name != "trial_balance_balances"] + difference

    for exc in exceptions:
        exc.period_start = period_start
        exc.period_end = period_end
        exc.engagement_id = target_engagement_id
        exc.scrutiny_run_id = scrutiny_run.id
        exc.rule_version = scrutiny_run.rule_set_version
        # Forensic rules already derive a source-linked fingerprint; legacy
        # rules retain the historical message-based carry-forward identity.
        exc.fingerprint = exc.fingerprint or finding_fingerprint(exc)
        
        key = exc.fingerprint
        if key in preserve_map:
            preserved = preserve_map[key]
            exc.status = preserved["status"]
            exc.auditor_notes = preserved["auditor_notes"]
            exc.assignee_id = preserved["assignee_id"]
            exc.resolution_metadata = preserved["resolution_metadata"]
        else:
            exc.status = "PENDING"
            exc.auditor_notes = None

        db.add(exc)
    if target_engagement_id is not None:
        target_engagement = db.get(Engagement, target_engagement_id)
        request_documents(db, target_engagement, current_user, exceptions)
        current = [s for s in snapshots if s.period_start == period_start and s.period_end == period_end]
        build_checklist(db, target_engagement, current_user, checklist_items(entity, current, materiality))
    scrutiny_run.status = "COMPLETED"
    scrutiny_run.completed_at = utcnow()
    scrutiny_run.summary = {
        "exceptions_count": len(exceptions),
        "rule_set_version": scrutiny_run.rule_set_version,
        "rule_pack": pack.name if pack else entity.rule_pack,
        "dataset_fingerprint": dataset["dataset_fingerprint"],
        "source_batch_ids": dataset["source_batch_ids"],
        "engagement_id": target_engagement_id,
        "materiality_used": format(materiality, "f"),
        "materiality_source": materiality_source,
    }
    db.commit()

    return ScrutinyRunSummary(
        status="success",
        exceptions_count=len(exceptions),
        scrutiny_run_id=scrutiny_run.id,
    )

@router.get("/entities/{entity_id}/exceptions", response_model=List[ExceptionResponse])
def list_exceptions(
    entity_id: int,
    response: Response,
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    severity: Optional[str] = Query(None, description="Filter exceptions by severity"),
    page: Page = Depends(page_params),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Get the list of scrutiny exceptions persisted for the specified entity and period,
    optionally filtered by severity level.
    """
    require_auditor(current_user)
    entity_exists = db.execute(
        select(Entity.id).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity_exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )

    query = select(AuditException).options(joinedload(AuditException.ledger_account)).where(AuditException.entity_id == entity_id, reviewable_finding())
    if period_start:
        query = query.where(AuditException.period_start == period_start)
    if period_end:
        query = query.where(AuditException.period_end == period_end)
    if period_start and period_end:
        latest_run = db.execute(select(ScrutinyRun).join(FinancialPeriod).where(
            FinancialPeriod.entity_id == entity_id,
            FinancialPeriod.period_start == period_start,
            FinancialPeriod.period_end == period_end,
            ScrutinyRun.status == "COMPLETED",
        ).order_by(ScrutinyRun.id.desc())).scalars().first()
        if latest_run:
            query = query.where(AuditException.scrutiny_run_id == latest_run.id)
    if severity:
        query = query.where(AuditException.severity == severity)

    db_exceptions = paginate(db, query.order_by(AuditException.id), page, response)

    rows = []
    for exc in db_exceptions:
        rows.append(
            ExceptionResponse(
                id=exc.id,
                rule_name=exc.rule_name,
                severity=exc.severity,
                message=exc.message,
                ledger_account_name=exc.ledger_account.name if exc.ledger_account else None,
                status=exc.status,
                auditor_notes=exc.auditor_notes,
                created_at=exc.created_at
            )
        )
    return rows


@router.patch("/entities/{entity_id}/exceptions/{exception_id}", response_model=ExceptionResponse)
def update_exception(
    entity_id: int,
    exception_id: int,
    exception_update: ExceptionUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Update the status and review notes of a specific audit exception.
    """
    require_auditor(current_user)
    entity_exists = db.execute(
        select(Entity.id).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity_exists:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )

    exc = db.execute(
        select(AuditException)
        .options(joinedload(AuditException.ledger_account))
        .where(AuditException.id == exception_id, AuditException.entity_id == entity_id)
    ).scalar_one_or_none()

    if not exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Exception with ID {exception_id} not found for this entity."
        )

    linked_engagement = db.scalar(select(Engagement).where(Engagement.organization_id == current_user.organization_id, Engagement.entity_id == entity_id, Engagement.period_start == exc.period_start, Engagement.period_end == exc.period_end).order_by(Engagement.id))
    if linked_engagement is not None:
        require_mutable_engagement(linked_engagement)

    if exception_update.status not in ["PENDING", "CLEARED", "REVIEWED"]:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid status. Must be one of: PENDING, CLEARED, REVIEWED"
        )

    exc.status = exception_update.status
    exc.auditor_notes = exception_update.auditor_notes
    db.add(ReviewAction(
        exception_id=exc.id,
        user_id=current_user.id,
        status=exception_update.status,
        auditor_notes=exception_update.auditor_notes,
    ))
    db.commit()
    db.refresh(exc)
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=entity_id, engagement_id=linked_engagement.id if linked_engagement else None, action="legacy_exception.updated", object_type="exception", object_id=exc.id, metadata={"status": exc.status})
    db.commit()

    return ExceptionResponse(
        id=exc.id,
        rule_name=exc.rule_name,
        severity=exc.severity,
        message=exc.message,
        ledger_account_name=exc.ledger_account.name if exc.ledger_account else None,
        status=exc.status,
        auditor_notes=exc.auditor_notes,
        created_at=exc.created_at
    )
