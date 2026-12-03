"""Shared steps of every upload route: duplicate detection, failure reporting, response shape, Tally batch ingestion."""

import logging
import hashlib
import re
from typing import Any, List, Optional
from decimal import Decimal
from datetime import datetime, date
from sqlalchemy.orm import Session
from sqlalchemy import inspect, or_, select
from pydantic import BaseModel

from app.audit.immutability import require_mutable_engagement
from app.db.models import Entity, ImportBatch, User
from app.ingestion.batches import (
    activate_import_batch,
    create_import_batch,
    fail_import_batch,
    is_duplicate_import_batch,
    retry_failed_import_batch,
)
from app.ingestion.datasets import resolve_active_dataset
from app.ingestion.schema import SourceFamily
from app.ingestion.tally_parser import TallyConnectorError
from app.ingestion.tally_normalizer import normalize_tally_data
from app.ingestion.xlsx_normalizer import (
    safe_xlsx_error,
)
from app.observability import error_origin

logger = logging.getLogger(__name__)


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


def _ensure_entity_mutable(db: Session, entity_id: int, period_start: date | None = None, period_end: date | None = None) -> None:
    """409 if a locked engagement of the entity overlaps the period; a missing bound on either side is open-ended."""
    from app.audit.planning import Engagement  # planning sits above ingestion

    query = select(Engagement).where(Engagement.entity_id == entity_id)
    if period_end is not None:
        query = query.where(or_(Engagement.period_start.is_(None), Engagement.period_start <= period_end))
    if period_start is not None:
        query = query.where(or_(Engagement.period_end.is_(None), Engagement.period_end >= period_start))
    # FOR SHARE on every overlapping engagement (any status): a lock transition (FOR UPDATE) waits for this import,
    # while child-row inserts (FOR KEY SHARE) and concurrent imports do not.
    for engagement in db.scalars(query.order_by(Engagement.id).with_for_update(read=True).execution_options(populate_existing=True)).all():
        require_mutable_engagement(engagement)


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
    _ensure_entity_mutable(db, entity.id, period_start, period_end)
    existing = _existing_import_batch(db, entity.id, contents)
    validation_report = {
        "parser": "tally_xml",
        "source_family": SourceFamily.TALLY.value,
        "ledger_count": len(parsed_data.get("ledgers", ())),
        "voucher_count": len(parsed_data.get("vouchers", ())),
    }
    if parsed_data.get("vouchers_outside_period"):
        validation_report["vouchers_outside_period"] = parsed_data["vouchers_outside_period"]
    # A superseded batch was a complete, validated import: re-activating it supersedes the current active batch.
    reactivate = existing is not None and existing.status == "SUPERSEDED"
    if reactivate:
        if (existing.coverage_start, existing.coverage_end) != (period_start, period_end):
            raise _BatchIngestionError(existing, f"Exact duplicate batch {existing.id} does not match the requested period.")
        batch = existing
    elif existing is not None and existing.status == "FAILED":
        # A failed batch never became an import; the content-hash unique constraint makes us reuse its row.
        batch = retry_failed_import_batch(
            db,
            existing,
            period_start=period_start,
            period_end=period_end,
            source=source,
            original_filename=original_filename,
            uploaded_by_user_id=current_user.id,
            source_metadata=source_metadata,
            validation_report=validation_report,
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
            validation_report=validation_report,
            activate=False,
        )
    duplicate = is_duplicate_import_batch(batch)
    savepoint = db.begin_nested()
    try:
        if reactivate:
            batch.status = "STAGED"  # inside the savepoint, so a failed activation leaves it SUPERSEDED
        else:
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
        if not duplicate and not reactivate:
            fail_import_batch(
                db,
                batch,
                errors=[safe_error],
                validation_report=failure_report,
            )
            db.commit()
        raise _BatchIngestionError(batch, safe_error) from error
    except Exception as error:
        logger.warning("Import failed and was recorded on its batch: %s", error_origin(error))
        failure_report = dict(batch.validation_report or {})
        savepoint.rollback()
        safe_error = _safe_tally_error(error)
        if not duplicate and not reactivate:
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
