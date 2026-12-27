"""Upload routes: Tally export, source adapters (SAP, Zoho), GL workbook confirm, the opening-balance baseline, and a trial balance."""

import json
import logging
from typing import Literal, Optional
from datetime import date
from fastapi import APIRouter, Depends, UploadFile, File, HTTPException, Query, Form, status
from sqlalchemy.orm import Session
from pydantic import ValidationError
from sqlalchemy import select

from app.db.session import get_db
from app.audit.activity import require_auditor
from app.db.models import Entity, ImportBatch, User
from app.ingestion.batches import (
    BatchConflictError,
    BatchLifecycleError,
    activate_import_batch,
    create_import_batch,
    fail_import_batch,
    is_duplicate_import_batch,
    retry_failed_import_batch,
)
from app.ingestion.baseline import _retain_pdf_evidence, normalize_balance_checkpoint_xlsx
from app.ingestion.limits import (
    MAX_SIGNED_PDF_BYTES,
    MAX_UPLOAD_BYTES,
    UploadTooLargeError,
    read_upload_limited,
)
from app.ingestion.schema import GL_REQUIRED_HEADERS, BatchKind, SourceFamily
from app.ingestion.pipeline import (
    IngestionResponse,
    _BatchIngestionError,
    _active_source_overlap,
    _ensure_entity_mutable,
    _existing_import_batch,
    _failure_error,
    _ingest_tally_batch,
    _ingestion_failure_detail,
    _ingestion_response,
    _retain_tally_parse_failure,
    _safe_source_adapter_error,
    _safe_tally_error,
)
from app.ingestion.sap import parse_sap
from app.ingestion.zoho import AdapterValidationError, parse_zoho, persist_journal_result
from app.ingestion.tally_parser import TallyConnectorError, parse_tally_xml
from app.ingestion.trial_balance import (
    TrialBalanceFormatError,
    TrialBalanceMapping,
    active_sheet_name,
    detect_trial_balance_mapping,
    normalize_trial_balance,
    preview_trial_balance,
)
from app.ingestion.xlsx_normalizer import (
    materialize_trial_balance_snapshots,
    normalize_xlsx_confirm,
    safe_xlsx_error,
    validate_gl_xlsx_replay,
)
from app import jobs
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.errors import public_detail
from app.observability import error_origin

logger = logging.getLogger(__name__)
router = APIRouter(tags=["uploads"])

@router.post("/entities/{entity_id}/upload", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
def upload_tally_export(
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
    if target_period_start is not None or target_period_end is not None:  # else the file's period is checked after parsing
        _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except UploadTooLargeError as e:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(e)) from None

    if jobs.async_enabled():
        return jobs.enqueue_job(db, kind="tally_upload", user=current_user, entity=entity, payload=contents, params={
            "filename": file.filename,
            "clear_only_period": clear_only_period,
            "target_period_start": target_period_start.isoformat() if target_period_start else None,
            "target_period_end": target_period_end.isoformat() if target_period_end else None,
        })
    return ingest_tally_upload(
        db, entity, current_user, contents,
        filename=file.filename,
        clear_only_period=clear_only_period,
        target_period_start=target_period_start,
        target_period_end=target_period_end,
    )


def ingest_tally_upload(
    db: Session,
    entity: Entity,
    current_user: User,
    contents: bytes,
    *,
    filename: str,
    clear_only_period: bool,
    target_period_start: date | None,
    target_period_end: date | None,
) -> IngestionResponse:
    """Parse and ingest an accepted Tally upload; run by the inline route and by the background worker."""
    if target_period_start is not None and target_period_end is not None:
        # Before parsing: a parse failure retains a FAILED batch, which must not land in a locked period.
        _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)
    period_start = target_period_start
    period_end = target_period_end
    try:
        parsed_data = parse_tally_xml(contents)
    except Exception as e:
        logger.warning("Tally XML upload rejected: %s", error_origin(e))
        failed_batch = None
        if (
            target_period_start is not None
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
                original_filename=filename,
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
            original_filename=filename,
            source_metadata={"parser": "tally_xml"},
        )
        return _ingestion_response(db, entity, batch, message="Ingestion successful")
    except HTTPException:  # locked engagement over the file's period; refused before any write
        raise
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
        logger.exception("Ingestion failed with an unexpected error")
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
def upload_source_adapter(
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
    adapter_key = str(adapter).strip().lower()
    parser_by_adapter = {"zoho": parse_zoho, "sap": parse_sap}
    source_family_by_adapter = {"zoho": SourceFamily.ZOHO.value, "sap": SourceFamily.SAP.value}
    if adapter_key not in parser_by_adapter:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only validated Zoho and SAP CSV/XLSX exports are supported; live provider APIs are unavailable.",
        )
    filename = file.filename or f"{adapter_key}.csv"
    if not filename.lower().endswith((".csv", ".xlsx")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Only CSV and XLSX exports are supported.")
    if target_period_start > target_period_end:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Target period start must be on or before end.")
    entity = db.scalar(select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id))
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)

    batch: ImportBatch | None = None
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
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
                original_filename=filename,
                uploaded_by_user_id=current_user.id,
                source_metadata={"parser": f"{adapter_key}_export", "source_adapter": adapter_key},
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
            logger.warning("Import failed and was recorded on its batch: %s", error_origin(error))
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
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error)) from None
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
        logger.exception("Ingestion failed with an unexpected error")
        db.rollback()
        raise HTTPException(status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail="Source adapter ingestion failed.") from None


@router.post("/entities/{entity_id}/upload-xlsx/confirm", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
def upload_xlsx_confirm(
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
    _gl_confirm_mapping(db, entity, column_mapping, sign_convention, target_period_start, target_period_end)
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except UploadTooLargeError as error:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error)) from None

    if jobs.async_enabled():
        return jobs.enqueue_job(db, kind="gl_xlsx_confirm", user=current_user, entity=entity, payload=contents, params={
            "filename": file.filename,
            "column_mapping": column_mapping,
            "sign_convention": sign_convention,
            "target_period_start": target_period_start.isoformat(),
            "target_period_end": target_period_end.isoformat(),
            "clear_only_period": clear_only_period,
        })
    return ingest_gl_xlsx_confirm(
        db, entity, current_user, contents,
        filename=file.filename,
        column_mapping=column_mapping,
        sign_convention=sign_convention,
        target_period_start=target_period_start,
        target_period_end=target_period_end,
        clear_only_period=clear_only_period,
    )


def _gl_confirm_mapping(
    db: Session,
    entity: Entity,
    column_mapping: str,
    sign_convention: str,
    target_period_start: date,
    target_period_end: date,
) -> dict:
    """The confirm route's request checks (engagement lock, mapping, sign convention); the worker repeats them."""
    _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)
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

    return mapping_dict


def ingest_gl_xlsx_confirm(
    db: Session,
    entity: Entity,
    current_user: User,
    contents: bytes,
    *,
    filename: str,
    column_mapping: str,
    sign_convention: str,
    target_period_start: date,
    target_period_end: date,
    clear_only_period: bool,
) -> IngestionResponse:
    """Stage an accepted GL workbook; run by the inline route and by the background worker."""
    mapping_dict = _gl_confirm_mapping(db, entity, column_mapping, sign_convention, target_period_start, target_period_end)
    batch: ImportBatch | None = None
    try:
        existing = _existing_import_batch(db, entity.id, contents)
        if existing is not None and existing.status == "FAILED":
            batch = retry_failed_import_batch(
                db,
                existing,
                period_start=target_period_start,
                period_end=target_period_end,
                source="xlsx_gl",
                original_filename=filename,
                uploaded_by_user_id=current_user.id,
                source_metadata=None,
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
                original_filename=filename,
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
                logger.warning("Import failed and was recorded on its batch: %s", error_origin(error))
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
        logger.exception("Ingestion failed with an unexpected error")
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
def upload_xlsx_baseline(
    entity_id: int,
    target_period_start: date = Form(...),
    target_period_end: date = Form(...),
    expected_balance_date: Optional[date] = Form(None),
    expected_currency: Optional[str] = Form(None),
    balance_column: Literal["opening", "closing"] = Form("closing"),
    file: UploadFile = File(...),
    signed_pdf: Optional[UploadFile] = File(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Upload the opening baseline for the GL workflow: the 4-column template or a trial balance export.

    For a trial balance, balance_column picks its opening or closing figures (closing for last year's TB).
    """
    require_auditor(current_user)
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
    _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)

    batch: ImportBatch | None = None
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
        signed_pdf_bytes = (
            read_upload_limited(signed_pdf, MAX_SIGNED_PDF_BYTES)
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
                    balance_column=balance_column,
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
                    balance_column=balance_column,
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
                logger.warning("Import failed and was recorded on its batch: %s", error_origin(error))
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
            detail=public_detail(error),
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
        logger.exception("Ingestion failed with an unexpected error")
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


def _trial_balance_filename(file: UploadFile) -> str:
    filename = file.filename or "trial-balance.xlsx"
    if not filename.lower().endswith((".xlsx", ".csv")):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload the trial balance as an .xlsx or .csv file.")
    return filename


def _trial_balance_mapping(mapping: str | None) -> TrialBalanceMapping | None:
    if not mapping:
        return None
    try:
        return TrialBalanceMapping.model_validate_json(mapping)
    except ValidationError as error:
        reason = error.errors()[0]["msg"].removeprefix("Value error, ")
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"Column choices are not valid. {reason}") from None


def _imported_sheet(batch: ImportBatch, contents: bytes, filename: str) -> str | None:
    """The sheet an active trial balance was read from; older imports read the sheet the workbook opens on."""
    return (batch.source_metadata or {}).get("sheet") or active_sheet_name(contents, filename)


def _imported_mapping(batch: ImportBatch, contents: bytes, filename: str, sheet: str | None) -> TrialBalanceMapping | None:
    """The columns an active trial balance was read with; imports without a confirmed choice used the detected ones."""
    saved = (batch.source_metadata or {}).get("mapping")
    if saved:
        return TrialBalanceMapping.model_validate(saved)
    try:
        return detect_trial_balance_mapping(contents, filename, sheet)
    except TrialBalanceFormatError:
        return None


@router.post("/entities/{entity_id}/upload-trial-balance/preview", dependencies=[Depends(limit_heavy)])
def preview_trial_balance_upload(
    entity_id: int,
    file: UploadFile = File(...),
    mapping: Optional[str] = Form(None),
    sheet: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """The first rows of a trial balance, its column mapping (chosen, saved for the client, or detected) and a dry-run check.

    A workbook with several sheets and no sheet named returns only the sheet names to choose from.
    """
    require_auditor(current_user)
    filename = _trial_balance_filename(file)
    columns = _trial_balance_mapping(mapping)
    entity = db.scalar(select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id))
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    try:
        return preview_trial_balance(db, entity.id, read_upload_limited(file, MAX_UPLOAD_BYTES), filename, columns, sheet)
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error)) from None
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=_failure_error(error, SourceFamily.TRIAL_BALANCE.value)) from None


@router.post("/entities/{entity_id}/upload-trial-balance", response_model=IngestionResponse, dependencies=[Depends(limit_heavy)])
def upload_trial_balance(
    entity_id: int,
    target_period_start: date = Form(...),
    target_period_end: date = Form(...),
    file: UploadFile = File(...),
    mapping: Optional[str] = Form(None),
    sheet: Optional[str] = Form(None),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Make a client's trial balance the period's books when there are no vouchers to import.

    Ledgers match the entity's chart by code or name; a ledger the chart lacks is created from the Group column.
    A revised trial balance for the same period supersedes the last one; journal data for the year is a conflict.
    mapping is the JSON column choice confirmed on the preview; without it the headers decide.
    sheet names the worksheet to read, and is needed when the workbook has more than one.
    """
    require_auditor(current_user)
    family = SourceFamily.TRIAL_BALANCE.value
    filename = _trial_balance_filename(file)
    columns = _trial_balance_mapping(mapping)
    if target_period_start > target_period_end:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Target period start must be on or before end.")
    entity = db.scalar(select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id))
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    _ensure_entity_mutable(db, entity.id, target_period_start, target_period_end)
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error)) from None

    scope = {
        "period_start": target_period_start,
        "period_end": target_period_end,
        "source": "trial_balance",
        "original_filename": filename,
        "uploaded_by_user_id": current_user.id,
        "coverage_start": target_period_start,
        "coverage_end": target_period_end,
        "source_metadata": {"parser": "trial_balance"},
    }
    existing = _existing_import_batch(db, entity.id, contents)
    same_scope = existing is not None and (existing.source_family, existing.coverage_start, existing.coverage_end) == (family, target_period_start, target_period_end)
    if existing is not None and existing.status == "ACTIVE" and same_scope:
        imported_sheet = _imported_sheet(existing, contents, filename)
        if (sheet is not None and sheet != imported_sheet) or (columns is not None and columns != _imported_mapping(existing, contents, filename, imported_sheet)):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This exact file is already imported from another sheet or with other columns. Save it again in Excel, then upload the new copy to replace that import.",
            )
        return _ingestion_response(db, entity, existing, message="Trial balance already imported")
    if existing is not None and existing.status == "FAILED" and existing.source_family == family:
        batch = retry_failed_import_batch(db, existing, **scope)
    elif existing is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=f"This file is already import batch {existing.id} ({existing.status}) for another source or period.")
    else:
        batch = create_import_batch(db, entity_id=entity.id, contents=contents, kind=BatchKind.BALANCE_CHECKPOINT.value, source_family=family, activate=False, **scope)
        if is_duplicate_import_batch(batch):  # a concurrent upload of the same bytes won the insert
            return _ingestion_response(db, entity, batch, message="Trial balance already imported")

    savepoint = db.begin_nested()
    try:
        normalize_trial_balance(db, batch, contents, columns, sheet)
    except Exception as error:
        savepoint.rollback()
        known = isinstance(error, (TrialBalanceFormatError, BatchLifecycleError))
        if not known:
            logger.warning("Trial balance import failed and was recorded on its batch: %s", error_origin(error))
        message = str(error) if known else "The trial balance could not be imported."
        fail_import_batch(db, batch, errors=[message])
        db.commit()
        code = status.HTTP_409_CONFLICT if isinstance(error, BatchConflictError) else status.HTTP_422_UNPROCESSABLE_CONTENT if known else status.HTTP_500_INTERNAL_SERVER_ERROR
        raise HTTPException(status_code=code, detail=message) from error
    savepoint.commit()
    db.commit()
    return _ingestion_response(db, entity, batch, message="Trial balance imported")

