import json
import hashlib
import re
from typing import Any, List, Literal, Optional
from decimal import Decimal
from datetime import datetime, date, timezone
from urllib.parse import urlsplit
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Query, Form, status
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import func, inspect, or_, select, delete
from pydantic import BaseModel, ConfigDict

from app.db.session import get_db
from app.audit.planning import Engagement
from app.audit.activity import append_activity, require_auditor, require_role
from app.audit.immutability import require_mutable_engagement
from app.db.models import AuditException, Entity, FinancialPeriod, ImportBatch, JournalEntry, JournalLine, LedgerAccount, ReviewAction, ScrutinyRun, TrialBalanceSnapshot, User
from app.ingestion.batches import (
    activate_import_batch,
    create_import_batch,
    fail_import_batch,
    is_duplicate_import_batch,
    retry_failed_import_batch,
)
from app.ingestion.baseline import _retain_pdf_evidence, normalize_balance_checkpoint_xlsx
from app.ingestion.datasets import resolve_active_dataset
from app.ingestion.limits import (
    MAX_SIGNED_PDF_BYTES,
    MAX_UPLOAD_BYTES,
    UploadTooLargeError,
    read_upload_limited,
)
from app.ingestion.schema import GL_REQUIRED_HEADERS, SourceFamily
from app.ingestion.sap import parse_sap
from app.ingestion.zoho import AdapterValidationError, parse_zoho, persist_journal_result
from app.ingestion.tally_parser import parse_tally_xml
from app.ingestion.tally_http import TallyConnectorError, fetch_trial_balance
from app.ingestion.tally_normalizer import normalize_tally_data
from app.ingestion.xlsx_normalizer import (
    materialize_trial_balance_snapshots,
    normalize_xlsx_confirm,
    safe_xlsx_error,
    validate_gl_xlsx_replay,
)
from app.rules.engine import rule_set_version, run_scrutiny
from app.audit.findings import finding_fingerprint
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user

# Router without prefix to match the exact URL layout
router = APIRouter(
    tags=["scrutiny"]
)


def _ensure_entity_mutable(db: Session, entity_id: int, period_start: date | None = None, period_end: date | None = None) -> None:
    query = select(Engagement).where(Engagement.entity_id == entity_id, Engagement.status == "locked")
    if period_start is not None:
        query = query.where(Engagement.period_start == period_start)
    if period_end is not None:
        query = query.where(Engagement.period_end == period_end)
    locked = db.scalar(query.limit(1))
    if locked is not None:
        require_mutable_engagement(locked)


# Pydantic schemas
Constitution = Literal["company", "partnership", "proprietorship", "llp", "trust", "aop"]


class EntityCreate(BaseModel):
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[Constitution] = None


class EntityUpdate(BaseModel):
    constitution: Constitution


class EntityResponse(BaseModel):
    id: int
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[str] = None
    tally_company_guid: Optional[str] = None
    tally_company_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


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


class PeriodResponse(BaseModel):
    period_start: date
    period_end: date
    source: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class IngestionResponse(BaseModel):
    message: str
    entity_id: int
    entity_name: str
    import_batch_id: Optional[int] = None
    status: Optional[str] = None
    validation_report: Optional[dict] = None
    dataset_fingerprint: Optional[str] = None
    readiness: Optional[str] = None
    source_family: Optional[str] = None
    active_batch_ids: List[int] = []
    source_batch_ids: List[int] = []
    source_lineage: Optional[dict] = None
    baseline_coverage: Optional[dict] = None
    gaps: List[dict] = []
    warnings: List[Any] = []
    errors: List[Any] = []


class TallyConnectorImportRequest(BaseModel):
    endpoint: str = "http://localhost:9000"
    company_name: str
    period_start: date
    period_end: date


class ScrutinyRunSummary(BaseModel):
    status: str
    exceptions_count: int
    scrutiny_run_id: Optional[int] = None


def _json_safe(value: Any) -> Any:
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    return value


def _safe_tally_endpoint_metadata(endpoint: str) -> dict[str, Any]:
    try:
        parsed = urlsplit(str(endpoint).strip())
        metadata: dict[str, Any] = {
            "scheme": parsed.scheme.lower(),
            "host": parsed.hostname,
        }
        if parsed.port is not None:
            metadata["port"] = parsed.port
        return metadata
    except (TypeError, ValueError):
        return {"configured": True}


def _safe_tally_error(error: Exception) -> str:
    """Keep connector and source failures free of URLs, credentials, and payloads."""
    if isinstance(error, TallyConnectorError):
        redacted = re.sub(r"\b[a-zA-Z][a-zA-Z0-9+.-]*://\S+", "[redacted endpoint]", str(error))
        return f"Tally import failed validation: {redacted}"
    return "Tally import failed validation: An unexpected system error occurred during processing."


class _BatchIngestionError(ValueError):
    """Safe route-facing error that retains the failed batch for response metadata."""

    def __init__(self, batch: ImportBatch, message: str, *, conflict_reason: str | None = None) -> None:
        super().__init__(message)
        self.batch = batch
        self.safe_message = message
        self.batch_id = batch.id
        self.batch_status = batch.status
        self.batch_report = dict(batch.validation_report or {})
        self.conflict_reason = conflict_reason


def _existing_import_batch(db: Session, entity_id: int, contents: bytes) -> ImportBatch | None:
    content_sha256 = hashlib.sha256(contents).hexdigest()
    return db.execute(
        select(ImportBatch).where(
            ImportBatch.entity_id == entity_id,
            ImportBatch.content_sha256 == content_sha256,
        ).order_by(ImportBatch.id.desc())
    ).scalars().first()


def _active_source_overlap(db: Session, entity_id: int, period_start: date, period_end: date) -> ImportBatch | None:
    for active in db.execute(
        select(ImportBatch).where(
            ImportBatch.entity_id == entity_id,
            ImportBatch.status == "ACTIVE",
            ImportBatch.kind == "journal",
        ).order_by(ImportBatch.id.desc())
    ).scalars():
        start = active.coverage_start or active.financial_period.period_start
        end = active.coverage_end or active.financial_period.period_end
        if start <= period_end and period_start <= end:
            return active
    return None


def _failure_error(error: BaseException, source_family: str) -> str:
    if source_family == SourceFamily.GL_UPLOAD.value:
        return safe_xlsx_error(error)
    if source_family in {SourceFamily.ZOHO.value, SourceFamily.SAP.value, SourceFamily.BANK_STATEMENT.value, SourceFamily.CHALLAN.value}:
        return _safe_source_adapter_error(error)
    return _safe_tally_error(error if isinstance(error, Exception) else Exception())


def _safe_source_adapter_error(error: BaseException) -> str:
    """Keep source-row failures useful without returning source values."""
    detail = str(error)
    row_match = re.fullmatch(r"(Row \d+): (.+)", detail)
    if row_match:
        row_label, row_detail = row_match.groups()
        if "outside declared coverage" in row_detail:
            return f"{row_label}: posting date is outside declared coverage."
        if "too many columns" in row_detail:
            return f"{row_label}: too many columns."
        if "amount" in row_detail or "debit" in row_detail or "credit" in row_detail:
            return f"{row_label}: amount is invalid."
        if "account" in row_detail:
            return f"{row_label}: account is required."
        if "identifier" in row_detail:
            return f"{row_label}: source identifier is required."
        if "date" in row_detail:
            return f"{row_label}: date is invalid."
        return f"{row_label}: invalid source row data."
    if "does not balance" in detail:
        return "Source adapter import failed validation: document is unbalanced."
    if "inconsistent dates" in detail:
        return "Source adapter import failed validation: document has inconsistent dates."
    if detail.startswith("XLSX") or detail.startswith("CSV"):
        return detail
    return "Source adapter import failed validation. Verify the documented export headers, dates, amounts, and balanced documents."


def _ingestion_failure_detail(
    db: Session,
    entity: Entity,
    *,
    source_family: str,
    message: str,
    period_start: date | None = None,
    batch: ImportBatch | None = None,
    failed_batch_id: int | None = None,
    failed_batch_status: str | None = None,
    failed_batch_report: dict[str, Any] | None = None,
    errors: list[str] | tuple[str, ...] = (),
) -> dict[str, Any]:
    entity_state = inspect(entity)
    resolved_entity_id = entity_state.identity[0] if entity_state.identity else entity.id
    try:
        resolved_entity_name = entity.name
    except Exception:
        resolved_entity_name = ""
    financial_year = None
    if period_start is not None:
        financial_year = period_start.year if period_start.month >= 4 else period_start.year - 1
    dataset = resolve_active_dataset(db, resolved_entity_id, financial_year=financial_year)
    safe_errors = [
        _failure_error(Exception(str(error)), source_family)
        for error in errors
        if error
    ]
    report = (
        dict(failed_batch_report or {})
        if failed_batch_report is not None
        else dict(batch.validation_report or {}) if batch is not None else {}
    )
    report_errors = [
        _failure_error(error, source_family)
        for error in report.get("errors", ())
        if error
    ]
    active_conflict = (failed_batch_status or (batch.status if batch is not None else None)) == "ACTIVE"
    if not active_conflict or safe_errors:
        report["errors"] = list(dict.fromkeys(report_errors + safe_errors))
    if not active_conflict:
        report["readiness"] = "INVALID"
    active_batch_ids = list(dataset["active_batch_ids"])
    source_batch_ids = list(dataset["source_batch_ids"])
    resolved_source_family = dataset["source_family"] or (
        batch.source_family if batch is not None else source_family
    )
    response_readiness = (
        report.get("readiness")
        if (failed_batch_status or (batch.status if batch is not None else None)) == "ACTIVE" and report.get("readiness")
        else dataset["readiness"] if active_batch_ids else "INVALID"
    )
    return _json_safe({
        "message": message,
        "entity_id": resolved_entity_id,
        "entity_name": resolved_entity_name,
        "failed_batch_id": failed_batch_id if failed_batch_id is not None else batch.id if batch is not None else None,
        "failed_batch_status": failed_batch_status if failed_batch_status is not None else batch.status if batch is not None else None,
        "status": failed_batch_status if failed_batch_status is not None else batch.status if batch is not None else "FAILED",
        "validation_report": report,
        "readiness": response_readiness,
        "source_family": resolved_source_family,
        "active_batch_ids": active_batch_ids,
        "source_batch_ids": source_batch_ids,
        "source_lineage": {
            "source_family": resolved_source_family,
            "active_batch_ids": active_batch_ids,
            "baseline_batch_ids": dataset["baseline_batch_ids"],
            "selected_batch_ids": dataset["selected_batch_ids"],
            "coverage": dataset["coverage"],
            "replaced_batch_ids": dataset["replaced_batch_ids"],
            "excluded_batch_ids": dataset["excluded_batch_ids"],
        },
        "baseline_coverage": dataset["baseline_coverage"],
        "gaps": dataset["gaps"],
        "warnings": dataset["warnings"],
        "errors": list(dict.fromkeys(dataset["errors"] + safe_errors)),
        "dataset_fingerprint": dataset["dataset_fingerprint"],
    })


def _ingestion_response(
    db: Session,
    entity: Entity,
    batch: ImportBatch,
    *,
    message: str,
) -> IngestionResponse:
    report = dict(batch.validation_report or {})
    dataset = resolve_active_dataset(db, entity.id, batch.coverage_start or batch.financial_period.period_start)
    if batch.status != "FAILED":
        report.update({
            "readiness": dataset["readiness"],
            "baseline_coverage": dataset["baseline_coverage"],
            "active_batch_ids": dataset["active_batch_ids"],
            "source_batch_ids": dataset["source_batch_ids"],
            "gaps": dataset["gaps"],
            "warnings": dataset["warnings"],
            "errors": dataset["errors"],
            "dataset_fingerprint": dataset["dataset_fingerprint"],
        })
        batch.validation_report = report
        db.commit()
    readiness = "INVALID" if batch.status == "FAILED" else dataset["readiness"]
    active_batch_ids = dataset["active_batch_ids"]
    source_batch_ids = dataset["source_batch_ids"]
    return IngestionResponse(
        message=message,
        entity_id=entity.id,
        entity_name=entity.name,
        import_batch_id=batch.id,
        status=batch.status,
        validation_report=_json_safe(report),
        dataset_fingerprint=dataset["dataset_fingerprint"],
        readiness=readiness,
        source_family=dataset["source_family"] or batch.source_family,
        active_batch_ids=active_batch_ids,
        source_batch_ids=source_batch_ids,
        source_lineage=_json_safe({
            "source_family": dataset["source_family"] or batch.source_family,
            "active_batch_ids": active_batch_ids,
            "baseline_batch_ids": dataset["baseline_batch_ids"],
            "selected_batch_ids": dataset["selected_batch_ids"],
            "coverage": dataset["coverage"],
            "replaced_batch_ids": dataset["replaced_batch_ids"],
            "excluded_batch_ids": dataset["excluded_batch_ids"],
        }),
        baseline_coverage=_json_safe(dataset["baseline_coverage"]),
        gaps=_json_safe(dataset["gaps"]),
        warnings=_json_safe(dataset["warnings"]),
        errors=_json_safe(dataset["errors"]),
    )


def _retain_tally_parse_failure(
    db: Session,
    *,
    entity: Entity,
    current_user: User,
    contents: bytes,
    period_start: date,
    period_end: date,
    original_filename: str,
    error: Exception,
) -> ImportBatch:
    """Retain a safe raw Tally parse failure without changing active data."""
    existing = _existing_import_batch(db, entity.id, contents)
    if existing is not None:
        return existing
    safe_error = _safe_tally_error(error)
    report = {
        "parser": "tally_xml",
        "source_family": SourceFamily.TALLY.value,
        "parse_failure": True,
        "errors": [safe_error],
        "readiness": "INVALID",
    }
    batch = create_import_batch(
        db,
        entity_id=entity.id,
        period_start=period_start,
        period_end=period_end,
        source="tally_xml",
        source_family=SourceFamily.TALLY.value,
        coverage_start=period_start,
        coverage_end=period_end,
        original_filename=original_filename,
        contents=contents,
        uploaded_by_user_id=current_user.id,
        source_metadata={"parser": "tally_xml", "parse_failure": True},
        validation_report=report,
        activate=False,
    )
    if not is_duplicate_import_batch(batch):
        fail_import_batch(db, batch, errors=[safe_error], validation_report=report)
        db.commit()
    return batch


def _ingest_tally_batch(
    db: Session,
    *,
    entity: Entity,
    current_user: User,
    parsed_data: dict,
    contents: bytes,
    period_start: date,
    period_end: date,
    source: str,
    original_filename: str,
    source_metadata: dict[str, Any] | None = None,
) -> ImportBatch:
    existing = _existing_import_batch(db, entity.id, contents)
    if existing is not None and existing.status != "ACTIVE":
        raise _BatchIngestionError(
            existing,
            f"Exact duplicate batch {existing.id} is {existing.status}; no active import exists.",
        )
    batch = create_import_batch(
        db,
        entity_id=entity.id,
        period_start=period_start,
        period_end=period_end,
        source=source,
        source_family=SourceFamily.TALLY.value,
        coverage_start=period_start,
        coverage_end=period_end,
        original_filename=original_filename,
        contents=contents,
        uploaded_by_user_id=current_user.id,
        source_metadata=source_metadata,
        validation_report={
            "parser": "tally_xml",
            "source_family": SourceFamily.TALLY.value,
            "ledger_count": len(parsed_data.get("ledgers", ())),
            "voucher_count": len(parsed_data.get("vouchers", ())),
        },
        activate=False,
    )
    duplicate = is_duplicate_import_batch(batch)
    savepoint = db.begin_nested()
    try:
        normalize_tally_data(
            parsed_data,
            db,
            entity_id=entity.id,
            organization_id=current_user.organization_id,
            materiality_threshold=entity.materiality_threshold,
            clear_only_period=True,
            target_period_start=period_start,
            target_period_end=period_end,
            import_batch_id=batch.id,
        )
        if not duplicate:
            batch = activate_import_batch(db, batch, replace=True)
    except ValueError as error:
        failure_report = dict(batch.validation_report or {})
        safe_error = _safe_tally_error(error)
        savepoint.rollback()
        if not duplicate:
            fail_import_batch(
                db,
                batch,
                errors=[safe_error],
                validation_report=failure_report,
            )
            db.commit()
        raise _BatchIngestionError(batch, safe_error) from error
    except Exception as error:
        failure_report = dict(batch.validation_report or {})
        savepoint.rollback()
        safe_error = _safe_tally_error(error)
        if not duplicate:
            fail_import_batch(
                db,
                batch,
                errors=[safe_error],
                validation_report=failure_report,
            )
            db.commit()
        raise _BatchIngestionError(batch, safe_error) from error
    else:
        savepoint.commit()
    db.commit()
    return batch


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



# --- Entity management endpoints ---

@router.get("/entities", response_model=List[EntityResponse])
def list_entities(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all business entities belonging to the user's organization."""
    require_auditor(current_user)
    return db.execute(
        select(Entity).where(Entity.organization_id == current_user.organization_id)
    ).scalars().all()


@router.post("/entities", response_model=EntityResponse, status_code=status.HTTP_201_CREATED)
def create_entity(
    entity_in: EntityCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new business entity associated with the user's organization."""
    require_auditor(current_user)
    if entity_in.rule_pack not in (None, "compliance_v1", "manufacturing_v1", "forensic_v1"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported scrutiny rule pack.")
    if entity_in.rule_pack == "manufacturing_v1" and entity_in.sector != "manufacturing":
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Manufacturing v1 requires the manufacturing sector.")
    entity = Entity(
        organization_id=current_user.organization_id,
        name=entity_in.name,
        materiality_threshold=entity_in.materiality_threshold,
        gstin=entity_in.gstin.strip().upper() if entity_in.gstin else None,
        sector=entity_in.sector,
        rule_pack=entity_in.rule_pack,
        constitution=entity_in.constitution,
    )
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


@router.patch("/entities/{entity_id}", response_model=EntityResponse)
def update_entity(
    entity_id: int,
    entity_in: EntityUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Set the entity's constitution, which picks its financial statement format."""
    require_auditor(current_user)
    entity = db.execute(
        select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id)
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    before = entity.constitution
    entity.constitution = entity_in.constitution
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=entity.id, engagement_id=None, action="entity.constitution.updated", object_type="entity", object_id=entity.id, metadata={"before": before, "after": entity.constitution})
    db.commit()
    db.refresh(entity)
    return entity


@router.delete("/entities/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entity(
    entity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a business entity and all its associated data (cascade)."""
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
    db.delete(entity)
    db.commit()
    return None


@router.get("/entities/{entity_id}/periods", response_model=List[PeriodResponse])
def list_periods(
    entity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all financial periods with data for this entity."""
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

    periods = db.execute(
        select(FinancialPeriod)
        .join(ImportBatch, ImportBatch.financial_period_id == FinancialPeriod.id)
        .where(
            FinancialPeriod.entity_id == entity_id,
            ImportBatch.status == "ACTIVE",
        )
        .distinct()
    ).scalars().all()
    
    # If a period is missing from FinancialPeriod (legacy), fallback to distinct TrialBalanceSnapshots
    legacy_results = db.execute(
        select(TrialBalanceSnapshot.period_start, TrialBalanceSnapshot.period_end)
        .where(TrialBalanceSnapshot.entity_id == entity_id)
        .distinct()
    ).all()
    
    period_dict = {}
    for r in legacy_results:
        period_dict[(r.period_start, r.period_end)] = None
        
    for p in periods:
        period_dict[(p.period_start, p.period_end)] = p.source

    sorted_results = sorted(period_dict.items(), key=lambda x: x[0][0], reverse=True)
    return [
        PeriodResponse(period_start=k[0], period_end=k[1], source=v)
        for k, v in sorted_results
    ]


# --- Scrutiny and Ingestion endpoints ---

@router.post("/entities/{entity_id}/import-from-tally", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
def import_from_tally_connector(
    entity_id: int,
    request: TallyConnectorImportRequest,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Read a complete TallyPrime journal export through the canonical pipeline."""
    require_auditor(current_user)
    entity = db.execute(select(Entity).where(
        Entity.id == entity_id,
        Entity.organization_id == current_user.organization_id,
    )).scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")

    try:
        parsed_data, response_xml = fetch_trial_balance(
            endpoint=request.endpoint,
            company_name=request.company_name,
            period_start=request.period_start,
            period_end=request.period_end,
        )
        batch = _ingest_tally_batch(
            db,
            entity=entity,
            current_user=current_user,
            parsed_data=parsed_data,
            contents=response_xml,
            period_start=request.period_start,
            period_end=request.period_end,
            source="tally_http",
            original_filename=f"tally-http-{request.period_end.isoformat()}.xml",
            source_metadata={
                "connector": "tally_http",
                "endpoint": _safe_tally_endpoint_metadata(request.endpoint),
            },
        )
        return _ingestion_response(db, entity, batch, message="TallyPrime import successful")
    except _BatchIngestionError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=exc.safe_message,
                period_start=request.period_start,
                failed_batch_id=exc.batch_id,
                failed_batch_status=exc.batch_status,
                failed_batch_report=exc.batch_report,
                errors=[exc.safe_message],
            ),
        )
    except TallyConnectorError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=_safe_tally_error(exc),
                period_start=request.period_start,
                errors=[_safe_tally_error(exc)],
            ),
        )
    except ValueError as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=_safe_tally_error(exc),
                period_start=request.period_start,
                errors=[_safe_tally_error(exc)],
            ),
        )
    except Exception as exc:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message="Failed to import from TallyPrime.",
                period_start=request.period_start,
                errors=[_safe_tally_error(exc)],
            ),
        )

@router.post("/entities/{entity_id}/upload", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
async def upload_tally_export(
    entity_id: int,
    clear_only_period: bool = Query(False),
    target_period_start: Optional[date] = Query(None),
    target_period_end: Optional[date] = Query(None),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """
    Upload a Tally XML export for a specific entity, parsing and normalizing it.
    """
    require_auditor(current_user)
    _ensure_entity_mutable(db, entity_id, target_period_start, target_period_end)
    if not file.filename.endswith(".xml"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only XML files are supported."
        )

    # Verify entity exists in the user's organization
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

    period_start = target_period_start
    period_end = target_period_end
    contents: bytes | None = None
    try:
        contents = await read_upload_limited(file, MAX_UPLOAD_BYTES)
        parsed_data = parse_tally_xml(contents)
    except UploadTooLargeError as e:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(e)) from None
    except Exception as e:
        failed_batch = None
        if (
            contents is not None
            and target_period_start is not None
            and target_period_end is not None
            and target_period_start <= target_period_end
        ):
            failed_batch = _retain_tally_parse_failure(
                db,
                entity=entity,
                current_user=current_user,
                contents=contents,
                period_start=target_period_start,
                period_end=target_period_end,
                original_filename=file.filename,
                error=e,
            )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=_safe_tally_error(e),
                period_start=target_period_start,
                batch=failed_batch,
                errors=[_safe_tally_error(e)],
            ),
        )

    try:
        period_start = target_period_start if clear_only_period and target_period_start else parsed_data["entity"]["financial_year_start"]
        period_end = target_period_end if clear_only_period and target_period_end else parsed_data["entity"]["financial_year_end"]
        batch = _ingest_tally_batch(
            db,
            entity=entity,
            current_user=current_user,
            parsed_data=parsed_data,
            contents=contents,
            period_start=period_start,
            period_end=period_end,
            source="tally_xml",
            original_filename=file.filename,
            source_metadata={"parser": "tally_xml"},
        )
        return _ingestion_response(db, entity, batch, message="Ingestion successful")
    except _BatchIngestionError as e:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=e.safe_message,
                period_start=period_start,
                failed_batch_id=e.batch_id,
                failed_batch_status=e.batch_status,
                failed_batch_report=e.batch_report,
                errors=[e.safe_message],
            ),
        )
    except TallyConnectorError as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=_safe_tally_error(e),
                period_start=period_start,
                errors=[_safe_tally_error(e)],
            ),
        )
    except ValueError as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message=_safe_tally_error(e),
                period_start=period_start,
                errors=[_safe_tally_error(e)],
            ),
        )
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.TALLY.value,
                message="Failed to normalize and save ledger data.",
                period_start=period_start,
                errors=[_safe_tally_error(e)],
            ),
        )


@router.post("/entities/{entity_id}/upload-source", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
async def upload_source_adapter(
    entity_id: int,
    adapter: str = Form(..., description="zoho or sap file export; live provider APIs are unsupported"),
    target_period_start: date = Form(...),
    target_period_end: date = Form(...),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Ingest a validated Zoho/SAP export through the canonical journal path.

    Bank statements and challans are reconciliation sources, not ledger
    imports; they are parsed by their typed adapters in the reconciliation
    workflow.  This route intentionally does not pretend to support provider
    APIs or promote those source rows into journal data.
    """
    require_auditor(current_user)
    _ensure_entity_mutable(db, entity_id, target_period_start, target_period_end)
    adapter_key = str(adapter).strip().lower()
    parser_by_adapter = {"zoho": parse_zoho, "sap": parse_sap}
    source_family_by_adapter = {"zoho": SourceFamily.ZOHO.value, "sap": SourceFamily.SAP.value}
    if adapter_key not in parser_by_adapter:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only validated Zoho and SAP CSV/XLSX exports are supported; live provider APIs are unavailable.",
        )
    filename = file.filename or f"{adapter_key}.csv"
    if not filename.lower().endswith((".csv", ".xlsx")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only CSV and XLSX exports are supported.")
    if target_period_start > target_period_end:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Target period start must be on or before end.")
    entity = db.scalar(select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id))
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")

    batch: ImportBatch | None = None
    try:
        contents = await read_upload_limited(file, MAX_UPLOAD_BYTES)
        existing = _existing_import_batch(db, entity.id, contents)
        if existing is not None and existing.status == "FAILED":
            if (existing.source_family != source_family_by_adapter[adapter_key] or existing.financial_period.period_start != target_period_start or existing.financial_period.period_end != target_period_end):
                raise _BatchIngestionError(existing, "The exact source bytes already have a failed import with a different source scope.")
            batch = retry_failed_import_batch(
                db,
                existing,
                period_start=target_period_start,
                period_end=target_period_end,
                source=f"{adapter_key}_export",
                coverage_start=target_period_start,
                coverage_end=target_period_end,
                validation_report={"parser": f"{adapter_key}_export", "source_family": source_family_by_adapter[adapter_key]},
            )
        elif existing is not None and existing.status != "ACTIVE":
            raise _BatchIngestionError(existing, f"Exact duplicate batch {existing.id} is {existing.status}; no active import exists.")
        elif existing is not None and existing.status == "ACTIVE":
            # Hash-identical, scope-identical active uploads are idempotent.
            # The parser/persistence replay below still rejects changed scope metadata.
            batch = existing
        else:
            conflict = _active_source_overlap(db, entity.id, target_period_start, target_period_end)
            if conflict is not None:
                raise _BatchIngestionError(
                    conflict,
                    f"Active journal coverage overlaps batch {conflict.id}; replacement is not permitted.",
                    conflict_reason="active_dataset_overlap",
                )
            batch = create_import_batch(
                db,
                entity_id=entity.id,
                period_start=target_period_start,
                period_end=target_period_end,
                source=f"{adapter_key}_export",
                source_family=source_family_by_adapter[adapter_key],
                coverage_start=target_period_start,
                coverage_end=target_period_end,
                original_filename=filename,
                contents=contents,
                uploaded_by_user_id=current_user.id,
                source_metadata={"parser": f"{adapter_key}_export", "source_adapter": adapter_key},
                validation_report={"parser": f"{adapter_key}_export", "source_family": source_family_by_adapter[adapter_key]},
                activate=False,
            )

        duplicate = is_duplicate_import_batch(batch) or (existing is not None and existing.status == "ACTIVE")
        savepoint = db.begin_nested()
        try:
            parsed = parser_by_adapter[adapter_key](
                contents,
                target_period_start,
                target_period_end,
                filename=filename,
            )
            persist_journal_result(
                contents,
                parsed,
                entity.id,
                db,
                import_batch_id=batch.id,
                parser_name=f"{adapter_key}_export",
            )
            if not duplicate:
                batch = activate_import_batch(db, batch, replace=False)
        except AdapterValidationError as error:
            savepoint.rollback()
            safe_error = _safe_source_adapter_error(error)
            if duplicate:
                replay_scope = "active_replay_scope_mismatch" if batch.status == "ACTIVE" and "outside declared coverage" in str(error) else None
                raise _BatchIngestionError(batch, safe_error, conflict_reason=replay_scope) from error
            failure_report = dict(batch.validation_report or {})
            failure_report.update({
                "input_rows": error.input_rows,
                "accepted_rows": 0,
                "rejected_rows": max(0, error.input_rows - error.skipped_rows),
                "skipped_rows": error.skipped_rows,
                "errors": [safe_error],
                "readiness": "INVALID",
            })
            fail_import_batch(db, batch, errors=[safe_error], validation_report=failure_report)
            ingestion_error = _BatchIngestionError(batch, safe_error)
            db.commit()
            raise ingestion_error from error
        except ValueError as error:
            savepoint.rollback()
            safe_error = _safe_source_adapter_error(error)
            if duplicate:
                replay_scope = "active_replay_scope_mismatch" if batch.status == "ACTIVE" and ("requested period" in str(error) or "replay coverage" in str(error)) else None
                raise _BatchIngestionError(batch, safe_error, conflict_reason=replay_scope) from error
            failure_report = dict(batch.validation_report or {})
            failure_report.update({"errors": [safe_error], "readiness": "INVALID"})
            fail_import_batch(db, batch, errors=[safe_error], validation_report=failure_report)
            ingestion_error = _BatchIngestionError(batch, safe_error)
            db.commit()
            raise ingestion_error from error
        except Exception as error:
            savepoint.rollback()
            if duplicate:
                raise _BatchIngestionError(batch, "Exact duplicate source import could not be replayed safely.") from error
            safe_error = "Source adapter import failed before canonical activation."
            fail_import_batch(db, batch, errors=[safe_error], validation_report={"errors": [safe_error], "readiness": "INVALID"})
            ingestion_error = _BatchIngestionError(batch, safe_error)
            db.commit()
            raise ingestion_error from error
        else:
            savepoint.commit()
        db.commit()
        return _ingestion_response(db, entity, batch, message=f"{adapter_key.title()} export ingestion successful")
    except UploadTooLargeError as error:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=str(error)) from None
    except _BatchIngestionError as error:
        db.rollback()
        detail = _ingestion_failure_detail(
            db,
            entity,
            source_family=source_family_by_adapter[adapter_key],
            message=error.safe_message,
            period_start=target_period_start,
            failed_batch_id=error.batch_id,
            failed_batch_status=error.batch_status,
            failed_batch_report=error.batch_report,
            errors=[] if error.conflict_reason else [error.safe_message],
        )
        if error.conflict_reason:
            detail["conflict_reason"] = error.conflict_reason
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT if error.batch_status == "ACTIVE" else status.HTTP_400_BAD_REQUEST,
            detail=detail,
        ) from error
    except AdapterValidationError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=source_family_by_adapter[adapter_key],
                message=_safe_source_adapter_error(error),
                period_start=target_period_start,
                batch=batch,
                errors=[_safe_source_adapter_error(error)],
            ),
        ) from error
    except ValueError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=source_family_by_adapter[adapter_key],
                message=_safe_source_adapter_error(error),
                period_start=target_period_start,
                batch=batch,
                errors=[_safe_source_adapter_error(error)],
            ),
        ) from error
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Source adapter ingestion failed.") from None


@router.post("/entities/{entity_id}/upload-xlsx/confirm", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
async def upload_xlsx_confirm(
    entity_id: int,
    column_mapping: str = Form(..., description="JSON string mapping field names to exact spreadsheet column headers"),
    sign_convention: str = Form("negative_is_credit", description="Fixed canonical GL sign convention: positive amounts are debits and negative amounts are credits"),
    target_period_start: date = Form(...),
    target_period_end: date = Form(...),
    clear_only_period: bool = Form(True),
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Confirm a fixed canonical GL workbook and stage its source-preserving journal."""
    require_auditor(current_user)
    _ensure_entity_mutable(db, entity_id, target_period_start, target_period_end)
    fn_lower = file.filename.lower()
    if not fn_lower.endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only XLSX files are supported."
        )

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

    try:
        mapping_dict = json.loads(column_mapping)
    except Exception:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message="Invalid JSON string provided for column_mapping.",
                period_start=target_period_start,
                errors=["Invalid JSON string provided for column_mapping."],
            ),
        )
    if not isinstance(mapping_dict, dict):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message="column_mapping must be a JSON object.",
                period_start=target_period_start,
                errors=["column_mapping must be a JSON object."],
            ),
        )
    mapped_headers = {str(value).strip() for value in mapping_dict.values()}
    if mapping_dict and not set(GL_REQUIRED_HEADERS).issubset(mapped_headers):
        message = "Only the fixed canonical GL profile is supported for XLSX ingestion."
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=message,
                period_start=target_period_start,
                errors=[f"{message} Use exact headers: {', '.join(GL_REQUIRED_HEADERS)}."],
            ),
        )
    if sign_convention != "negative_is_credit":
        message = "Fixed canonical GL imports require signed amounts: positive values are debits and negative values are credits."
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=message,
                period_start=target_period_start,
                errors=[message],
            ),
        )

    batch: ImportBatch | None = None
    try:
        contents = await read_upload_limited(file, MAX_UPLOAD_BYTES)
        existing = _existing_import_batch(db, entity.id, contents)
        if existing is not None and existing.status == "FAILED":
            batch = retry_failed_import_batch(
                db,
                existing,
                period_start=target_period_start,
                period_end=target_period_end,
                source="xlsx_gl",
                coverage_start=target_period_start,
                coverage_end=target_period_end,
                validation_report={"parser": "xlsx_gl", "sign_convention": sign_convention},
            )
        elif existing is not None and existing.status != "ACTIVE":
            raise _BatchIngestionError(
                existing,
                f"Exact duplicate batch {existing.id} is {existing.status}; no active import exists.",
            )
        else:
            batch = create_import_batch(
                db,
                entity_id=entity.id,
                period_start=target_period_start,
                period_end=target_period_end,
                source="xlsx_gl",
                source_family=SourceFamily.GL_UPLOAD.value,
                coverage_start=target_period_start,
                coverage_end=target_period_end,
                original_filename=file.filename,
                contents=contents,
                uploaded_by_user_id=current_user.id,
                validation_report={"parser": "xlsx_gl", "sign_convention": sign_convention},
                activate=False,
            )
        if is_duplicate_import_batch(batch):
            try:
                validate_gl_xlsx_replay(
                    contents,
                    target_period_start,
                    target_period_end,
                    entity.id,
                    db,
                    import_batch_id=batch.id,
                )
            except ValueError as error:
                safe_error = safe_xlsx_error(error)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=_ingestion_failure_detail(
                        db,
                        entity,
                        source_family=SourceFamily.GL_UPLOAD.value,
                        message=safe_error,
                        period_start=target_period_start,
                        batch=batch,
                        errors=[safe_error],
                    ),
                ) from error
        else:
            savepoint = db.begin_nested()
            try:
                normalize_xlsx_confirm(
                    file_bytes=contents,
                    column_mapping=mapping_dict,
                    sign_convention=sign_convention,
                    target_period_start=str(target_period_start),
                    target_period_end=str(target_period_end),
                    entity_id=entity.id,
                    session=db,
                    clear_only_period=clear_only_period,
                    import_batch_id=batch.id,
                )
                batch = activate_import_batch(db, batch, replace=True)
            except ValueError as val_err:
                failure_report = dict(batch.validation_report or {})
                safe_error = safe_xlsx_error(val_err)
                savepoint.rollback()
                fail_import_batch(
                    db,
                    batch,
                    errors=[safe_error],
                    validation_report=failure_report,
                )
                ingestion_error = _BatchIngestionError(batch, safe_error)
                db.commit()
                raise ingestion_error from val_err
            except Exception as error:
                failure_report = dict(batch.validation_report or {})
                savepoint.rollback()
                safe_error = safe_xlsx_error(error)
                fail_import_batch(
                    db,
                    batch,
                    errors=[safe_error],
                    validation_report=failure_report,
                )
                ingestion_error = _BatchIngestionError(batch, safe_error)
                db.commit()
                raise ingestion_error from error
            else:
                savepoint.commit()
        materialize_trial_balance_snapshots(
            db,
            entity.id,
            target_period_start.year if target_period_start.month >= 4 else target_period_start.year - 1,
        )
        db.commit()
        return _ingestion_response(db, entity, batch, message="XLSX ingestion successful")
    except UploadTooLargeError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(error),
        ) from None
    except _BatchIngestionError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=error.safe_message,
                period_start=target_period_start,
                failed_batch_id=error.batch_id,
                failed_batch_status=error.batch_status,
                failed_batch_report=error.batch_report,
                errors=[error.safe_message],
            ),
        )
    except HTTPException:
        db.rollback()
        raise
    except ValueError as val_err:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=safe_xlsx_error(val_err),
                period_start=target_period_start,
                batch=batch,
                errors=[safe_xlsx_error(val_err)],
            ),
        )
    except Exception as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message="Failed to ingest XLSX file.",
                period_start=target_period_start,
                batch=batch,
                errors=[safe_xlsx_error(error)],
            ),
        )


@router.post("/entities/{entity_id}/upload-xlsx/baseline", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
async def upload_xlsx_baseline(
    entity_id: int,
    target_period_start: date = Form(...),
    target_period_end: date = Form(...),
    expected_balance_date: Optional[date] = Form(None),
    expected_currency: Optional[str] = Form(None),
    file: UploadFile = File(...),
    signed_pdf: Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload the structured signed opening baseline for the GL workflow."""
    require_auditor(current_user)
    _ensure_entity_mutable(db, entity_id, target_period_start, target_period_end)
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Only XLSX files are supported for an opening baseline.",
        )
    if signed_pdf is not None and not (signed_pdf.filename or "").lower().endswith(".pdf"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Signed baseline evidence must be a PDF file.",
        )

    entity = db.execute(
        select(Entity).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id,
        )
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found.",
        )

    batch: ImportBatch | None = None
    try:
        contents = await read_upload_limited(file, MAX_UPLOAD_BYTES)
        signed_pdf_bytes = (
            await read_upload_limited(signed_pdf, MAX_SIGNED_PDF_BYTES)
            if signed_pdf is not None
            else None
        )
        if signed_pdf_bytes is not None and not signed_pdf_bytes.lstrip().startswith(b"%PDF-"):
            raise HTTPException(status_code=422, detail="Signed baseline evidence has an invalid PDF signature")
        existing = _existing_import_batch(db, entity.id, contents)
        if existing is not None and existing.status != "ACTIVE":
            raise _BatchIngestionError(
                existing,
                f"Exact duplicate batch {existing.id} is {existing.status}; no active import exists.",
            )
        batch = create_import_batch(
            db,
            entity_id=entity.id,
            period_start=target_period_start,
            period_end=target_period_end,
            source="xlsx_baseline",
            source_family=SourceFamily.GL_UPLOAD.value,
            coverage_start=target_period_start,
            coverage_end=target_period_end,
            original_filename=file.filename or "opening-baseline.xlsx",
            contents=contents,
            uploaded_by_user_id=current_user.id,
            kind="balance_checkpoint",
            source_metadata={"parser": "xlsx_baseline"},
            validation_report={
                "parser": "xlsx_baseline",
                "source_family": SourceFamily.GL_UPLOAD.value,
            },
            activate=False,
        )
        if is_duplicate_import_batch(batch):
            try:
                normalize_balance_checkpoint_xlsx(
                    contents,
                    entity.id,
                    db,
                    import_batch_id=batch.id,
                    expected_currency=expected_currency or None,
                    expected_balance_date=expected_balance_date,
                    signed_pdf_bytes=signed_pdf_bytes,
                    signed_pdf_filename=signed_pdf.filename if signed_pdf is not None else None,
                )
            except ValueError as error:
                safe_error = _failure_error(error, SourceFamily.GL_UPLOAD.value)
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail=_ingestion_failure_detail(
                        db,
                        entity,
                        source_family=SourceFamily.GL_UPLOAD.value,
                        message=safe_error,
                        period_start=target_period_start,
                        batch=batch,
                        errors=[safe_error],
                    ),
                ) from error
        else:
            savepoint = db.begin_nested()
            try:
                normalize_balance_checkpoint_xlsx(
                    contents,
                    entity.id,
                    db,
                    import_batch_id=batch.id,
                    expected_currency=expected_currency or None,
                    expected_balance_date=expected_balance_date,
                    signed_pdf_bytes=signed_pdf_bytes,
                    signed_pdf_filename=signed_pdf.filename if signed_pdf is not None else None,
                    activate=True,
                )
            except ValueError as error:
                failure_report = dict(batch.validation_report or {})
                safe_error = _failure_error(error, SourceFamily.GL_UPLOAD.value)
                savepoint.rollback()
                if signed_pdf_bytes is not None:
                    _retain_pdf_evidence(
                        batch,
                        signed_pdf_bytes,
                        signed_pdf.filename if signed_pdf is not None else None,
                    )
                fail_import_batch(db, batch, errors=[safe_error], validation_report=failure_report)
                ingestion_error = _BatchIngestionError(batch, safe_error)
                db.commit()
                raise ingestion_error from error
            except Exception as error:
                failure_report = dict(batch.validation_report or {})
                safe_error = _failure_error(error, SourceFamily.GL_UPLOAD.value)
                savepoint.rollback()
                if signed_pdf_bytes is not None:
                    _retain_pdf_evidence(
                        batch,
                        signed_pdf_bytes,
                        signed_pdf.filename if signed_pdf is not None else None,
                    )
                fail_import_batch(db, batch, errors=[safe_error], validation_report=failure_report)
                ingestion_error = _BatchIngestionError(batch, safe_error)
                db.commit()
                raise ingestion_error from error
            else:
                savepoint.commit()
        materialize_trial_balance_snapshots(
            db,
            entity.id,
            target_period_start.year if target_period_start.month >= 4 else target_period_start.year - 1,
        )
        db.commit()
        return _ingestion_response(db, entity, batch, message="Opening baseline ingestion successful")
    except UploadTooLargeError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(error),
        ) from None
    except _BatchIngestionError as error:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=error.safe_message,
                period_start=target_period_start,
                failed_batch_id=error.batch_id,
                failed_batch_status=error.batch_status,
                failed_batch_report=error.batch_report,
                errors=[error.safe_message],
            ),
        )
    except HTTPException:
        db.rollback()
        raise
    except ValueError as error:
        if batch is not None:
            db.rollback()
        safe_error = _failure_error(error, SourceFamily.GL_UPLOAD.value)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message=safe_error,
                period_start=target_period_start,
                batch=batch,
                errors=[safe_error],
            ),
        )
    except Exception as error:
        db.rollback()
        safe_error = _failure_error(error, SourceFamily.GL_UPLOAD.value)
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=_ingestion_failure_detail(
                db,
                entity,
                source_family=SourceFamily.GL_UPLOAD.value,
                message="Failed to ingest opening baseline.",
                period_start=target_period_start,
                batch=batch,
                errors=[safe_error],
            ),
        )


def _scrutiny_readiness(db: Session, entity_id: int, period_start: date) -> tuple[dict, str | None, dict]:
    """Single source of truth for the scrutiny-run gate and the dataset-readiness GET."""
    financial_year = period_start.year if period_start.month >= 4 else period_start.year - 1
    dataset = resolve_active_dataset(db, entity_id, financial_year=financial_year)
    active_ids = set(dataset["active_batch_ids"])
    canonical_ids = set(db.scalars(
        select(JournalEntry.import_batch_id).where(JournalEntry.import_batch_id.in_(active_ids or {-1}))
    ).all())
    legacy_snapshot_ids = set(db.scalars(
        select(ImportBatch.id).where(
            ImportBatch.id.in_(active_ids or {-1}),
            ImportBatch.source == "xlsx_trial_balance",
        )
    ).all())
    if (active_ids - canonical_ids) or legacy_snapshot_ids:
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
    dataset, _message, detail = _scrutiny_readiness(db, entity_id, period_start)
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
    if target_engagement_id is not None:
        target_engagement = db.get(Engagement, target_engagement_id)
        if target_engagement is not None:
            require_mutable_engagement(target_engagement)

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
    if entity.rule_pack == "forensic_v1":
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
        rule_set_version=rule_set_version(entity.rule_pack),
        status="RUNNING",
        dataset_fingerprint=dataset["dataset_fingerprint"],
        source_batch_ids=dataset["source_batch_ids"],
    )
    db.add(scrutiny_run)
    db.flush()
    if entity.rule_pack == "forensic_v1":
        exceptions = run_scrutiny(
            entity, accounts, snapshots, period_start, period_end, entity.rule_pack,
            entries=entries, settings=getattr(entity, "forensic_settings", None),
        )
    else:
        exceptions = run_scrutiny(entity, accounts, snapshots, period_start, period_end, entity.rule_pack)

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
    scrutiny_run.status = "COMPLETED"
    scrutiny_run.completed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    scrutiny_run.summary = {
        "exceptions_count": len(exceptions),
        "rule_set_version": scrutiny_run.rule_set_version,
        "rule_pack": entity.rule_pack,
        "dataset_fingerprint": dataset["dataset_fingerprint"],
        "source_batch_ids": dataset["source_batch_ids"],
        "engagement_id": target_engagement_id,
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
    period_start: Optional[date] = Query(None),
    period_end: Optional[date] = Query(None),
    severity: Optional[str] = Query(None, description="Filter exceptions by severity"),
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

    query = select(AuditException).options(joinedload(AuditException.ledger_account)).where(AuditException.entity_id == entity_id)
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

    db_exceptions = db.execute(query).scalars().all()

    response = []
    for exc in db_exceptions:
        response.append(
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
    return response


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
