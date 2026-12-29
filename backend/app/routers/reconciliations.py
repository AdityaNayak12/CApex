from __future__ import annotations

import hashlib
import json
from datetime import datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role, get_engagement
from app.audit.immutability import require_mutable_engagement
from app.audit.lineage import journal_line_scoped
from app.audit.planning import Engagement
from app.audit import tally_books
from app.audit.reconciliations import to_xlsx as reconciliation_xlsx
from app.audit.reconciliations import (
    DISCARDABLE_STATES,
    bank_summary,
    Reconciliation,
    ReconciliationException,
    ReconciliationMatch,
    ReconciliationSource,
    _canonical_row,
    mark_amended_invoices,
    normalize_kind,
    parse_reconciliation_file,
    result_for_kind,
)
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.base import lock_row
from app.db.models import Entity, JournalEntry, JournalLine, LedgerAccount, TrialBalanceSnapshot, User
from app.db.session import get_db
from app.ingestion import sap_gst
from app.ingestion.bank_statement import parse_bank_statement
from app.ingestion.challan import parse_challan
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.errors import public_detail
from app.ingestion.datasets import dataset_summary
from app.routers.analytics import _financial_year
from app.rules.account_groups import account_in_group
from app.clock import utcnow


router = APIRouter(tags=["reconciliations"])
WRITE_ROLES = ("admin", "partner", "manager", "preparer")


class ReconciliationInput(BaseModel):
    kind: str
    source_rows: list[dict[str, Any]] = Field(default_factory=list)
    book_rows: list[dict[str, Any]] = Field(default_factory=list)
    amount_tolerance: Decimal = Field(default=Decimal("0.01"), ge=0)
    idempotency_key: str | None = Field(default=None, max_length=255)
    evidence_reference: dict[str, Any] = Field(default_factory=dict)

    @field_validator("kind")
    @classmethod
    def validate_kind(cls, value: str) -> str:
        return normalize_kind(value)


class ReconciliationStatusInput(BaseModel):
    status: Literal["not_started", "imported", "matched", "exceptions", "reviewed", "approved"]
    note: str | None = None


class DiscardInput(BaseModel):
    reason: str = Field(min_length=3, max_length=2000)

    @field_validator("reason")
    @classmethod
    def strip_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("Give a reason for discarding this reconciliation")
        return value


class ExceptionUpdate(BaseModel):
    status: Literal["open", "reviewed", "resolved", "accepted"] | None = None
    resolution: str | None = None
    explanation: str | None = None


class SourceResponse(BaseModel):
    id: int
    reconciliation_id: int
    source_role: str
    original_filename: str
    media_type: str
    content_sha256: str
    validation_status: str
    row_count: int
    rows: list[dict[str, Any]]
    evidence_reference: dict[str, Any]
    imported_by_user_id: int | None
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class MatchResponse(BaseModel):
    id: int
    reconciliation_id: int
    source_row_ids: list[str]
    book_row_ids: list[str]
    journal_line_id: int | None
    source_amount: Decimal
    book_amount: Decimal
    amount_difference: Decimal
    comparison: dict[str, Any]
    model_config = ConfigDict(from_attributes=True)


class ExceptionResponse(BaseModel):
    id: int
    reconciliation_id: int
    code: str
    severity: str
    source_row_ids: list[str]
    book_row_ids: list[str]
    journal_line_id: int | None
    evidence_reference: dict[str, Any]
    source_amount: Decimal
    rule_explanation: str
    explanation: str | None
    resolution: str | None
    reviewer_user_id: int | None
    reviewed_at: datetime | None
    status: str
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)


class ReconciliationResponse(BaseModel):
    id: int
    organization_id: int
    engagement_id: int
    entity_id: int
    kind: str
    status: str
    amount_basis: str
    source_total: Decimal
    matched_total: Decimal
    exception_total: Decimal
    conservation_ok: bool
    tolerance_config: dict[str, Any]
    input_fingerprint: str | None
    idempotency_key: str | None
    reviewed_by_user_id: int | None
    reviewed_at: datetime | None
    approved_by_user_id: int | None
    approved_at: datetime | None
    discarded_by_user_id: int | None = None
    discarded_at: datetime | None = None
    discard_reason: str | None = None
    created_by_user_id: int | None
    created_at: datetime
    updated_at: datetime
    sources: list[SourceResponse] = []
    matches: list[MatchResponse] = []
    exceptions: list[ExceptionResponse] = []
    bank_summary: dict[str, Any] | None = None

    model_config = ConfigDict(from_attributes=True)

    @classmethod
    def from_row(cls, row: Reconciliation) -> "ReconciliationResponse":
        payload = cls.model_validate(row)
        payload.conservation_ok = row.source_total == row.matched_total + row.exception_total
        payload.bank_summary = bank_summary(row) if row.kind == "bank" else None
        return payload


def _engagement(db: Session, engagement_id: int, user: User) -> Engagement:
    """Shared lookup plus a check that its client entity is in the same firm (TDS and financials use this too)."""
    row = get_engagement(db, engagement_id, user)
    entity = db.scalar(select(Entity).where(Entity.id == row.entity_id, Entity.organization_id == user.organization_id))
    if entity is None:
        raise HTTPException(status_code=404, detail="Entity not found")
    return row


def _row_payload(rows: list[dict[str, Any]], role: str) -> list[dict[str, Any]]:
    return [_canonical_row(row, index, role) for index, row in enumerate(rows)]


def _fingerprint(kind: str, source_rows: list[dict[str, Any]], book_rows: list[dict[str, Any]], *, amount_tolerance: Decimal = Decimal("0.01"), evidence_reference: dict[str, Any] | None = None, source_file: tuple[str, str, dict[str, Any], bytes | None] | None = None, book_file: tuple[str, str, dict[str, Any], bytes | None] | None = None) -> str:
    def file_identity(value: tuple[str, str, dict[str, Any], bytes | None] | None) -> dict[str, Any] | None:
        if value is None:
            return None
        filename, media_type, metadata, content = value
        return {"filename": filename, "media_type": media_type, "metadata": metadata, "sha256": hashlib.sha256(content).hexdigest() if content is not None else None}
    body = {"kind": kind, "source": source_rows, "book": book_rows, "tolerances": {"amount": format(amount_tolerance, "f")}, "evidence_reference": evidence_reference or {}, "source_file": [file_identity(item) for item in source_file] if isinstance(source_file, list) else file_identity(source_file), "book_file": [file_identity(item) for item in book_file] if isinstance(book_file, list) else file_identity(book_file)}
    body = json.dumps(body, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()


def _source_hash(rows: list[dict[str, Any]], content: bytes | None = None) -> str:
    if content is not None:
        return hashlib.sha256(content).hexdigest()
    return hashlib.sha256(json.dumps(rows, sort_keys=True, default=str, separators=(",", ":")).encode()).hexdigest()


def _journal_line(db: Session, reconciliation: Reconciliation, row: dict[str, Any]) -> int | None:
    try:
        value = int(row.get("journal_line_id"))
    except (TypeError, ValueError):
        return None
    line = db.scalar(
        select(JournalLine)
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
        .join(Entity, Entity.id == JournalEntry.entity_id)
        .where(
            JournalLine.id == value,
            JournalEntry.entity_id == reconciliation.entity_id,
            Entity.organization_id == reconciliation.organization_id,
        )
    )
    return line.id if line is not None and journal_line_scoped(db, line.id, db.get(Engagement, reconciliation.engagement_id)) else None


def _persist_result(db: Session, reconciliation: Reconciliation, result, source_ids: list[int], book_rows: list[dict[str, Any]]) -> None:
    book_row_by_id = {
        str(row.get("row_id")): row
        for source in reconciliation.sources
        if source.source_role == "book"
        for row in source.rows
    }
    source_row_by_id = {
        str(row.get("row_id")): row
        for source in reconciliation.sources
        if source.source_role == "statutory"
        for row in source.rows
    }
    for item in result.matches:
        lineage_row = book_row_by_id.get(item.book_row_ids[0]) or source_row_by_id.get(item.source_row_ids[0], {})
        journal_line_id = _journal_line(db, reconciliation, lineage_row)
        if journal_line_id is None and item.journal_line_id is not None:
            journal_line_id = _journal_line(db, reconciliation, {"journal_line_id": item.journal_line_id})
        db.add(ReconciliationMatch(
            reconciliation_id=reconciliation.id,
            source_row_ids=list(item.source_row_ids),
            book_row_ids=list(item.book_row_ids),
            journal_line_id=journal_line_id,
            source_amount=item.source_amount,
            book_amount=item.book_amount,
            amount_difference=item.amount_difference,
            comparison=item.comparison,
        ))
    for item in result.exceptions:
        lineage_row = book_row_by_id.get(item.book_row_ids[0]) if item.book_row_ids else None
        lineage_row = lineage_row or source_row_by_id.get(item.source_row_ids[0], {}) if item.source_row_ids else lineage_row or {}
        journal_line_id = _journal_line(db, reconciliation, lineage_row)
        if journal_line_id is None and item.journal_line_id is not None:
            journal_line_id = _journal_line(db, reconciliation, {"journal_line_id": item.journal_line_id})
        evidence = dict(item.evidence_reference)
        evidence.setdefault("reconciliation_source_ids", source_ids)
        db.add(ReconciliationException(
            reconciliation_id=reconciliation.id,
            code=item.code,
            severity=item.severity,
            source_row_ids=list(item.source_row_ids),
            book_row_ids=list(item.book_row_ids),
            journal_line_id=journal_line_id,
            evidence_reference=evidence,
            source_amount=item.source_amount,
            rule_explanation=item.rule_explanation,
            explanation=item.rule_explanation,
        ))
    reconciliation.source_total = result.source_total
    reconciliation.matched_total = result.matched_total
    reconciliation.exception_total = result.exception_total
    reconciliation.status = result.status


def _response(row: Reconciliation) -> ReconciliationResponse:
    # Pydantic does not expose computed properties from SQLAlchemy models.
    return ReconciliationResponse(
        id=row.id,
        organization_id=row.organization_id,
        engagement_id=row.engagement_id,
        entity_id=row.entity_id,
        kind=row.kind,
        status=row.status,
        amount_basis=row.amount_basis,
        source_total=row.source_total,
        matched_total=row.matched_total,
        exception_total=row.exception_total,
        conservation_ok=row.source_total == row.matched_total + row.exception_total,
        tolerance_config=row.tolerance_config or {},
        input_fingerprint=row.input_fingerprint,
        idempotency_key=row.idempotency_key,
        reviewed_by_user_id=row.reviewed_by_user_id,
        reviewed_at=row.reviewed_at,
        approved_by_user_id=row.approved_by_user_id,
        approved_at=row.approved_at,
        discarded_by_user_id=row.discarded_by_user_id,
        discarded_at=row.discarded_at,
        discard_reason=row.discard_reason,
        created_by_user_id=row.created_by_user_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
        sources=list(row.sources),
        matches=list(row.matches),
        exceptions=list(row.exceptions),
        bank_summary=bank_summary(row) if row.kind == "bank" else None,
    )


BANK_GROUPS = ("Bank Accounts", "Bank OD A/c")


def _ledger_books(db: Session, engagement: Engagement, ledger_id: int) -> tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]:
    """A bank ledger's journal lines in the engagement period, from the active imports, as books rows."""
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.id == ledger_id, LedgerAccount.entity_id == engagement.entity_id))
    if account is None:
        raise HTTPException(status_code=422, detail="That ledger does not belong to this engagement's client.")
    resolution = dataset_summary(db, engagement.entity_id, _financial_year(engagement))
    active = set(resolution.get("active_batch_ids", ()))
    query = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
        .where(JournalLine.ledger_account_id == account.id, JournalEntry.import_batch_id.in_(active or {-1}))
        .order_by(JournalEntry.posting_date, JournalLine.id)
    )
    if engagement.period_start is not None:
        query = query.where(JournalEntry.posting_date >= engagement.period_start)
    if engagement.period_end is not None:
        query = query.where(JournalEntry.posting_date <= engagement.period_end)
    rows = []
    for line, entry in db.execute(query).all():
        amount = format(abs(line.amount), "f")
        debit = str(line.side).lower().endswith("debit")
        rows.append({"row_id": f"ledger:{line.id}", "journal_line_id": line.id, "date": entry.posting_date.isoformat(), "voucher": entry.source_document_id, "narration": entry.narration, "debit": amount if debit else "", "credit": "" if debit else amount})
    closing = db.scalar(
        select(TrialBalanceSnapshot.closing_balance).where(
            TrialBalanceSnapshot.ledger_account_id == account.id,
            TrialBalanceSnapshot.import_batch_id.in_((active | set(resolution.get("baseline_batch_ids", ()))) or {-1}),
            TrialBalanceSnapshot.period_start == engagement.period_start,
            TrialBalanceSnapshot.period_end == engagement.period_end,
        ).order_by(TrialBalanceSnapshot.id.desc()).limit(1)
    )
    metadata = {
        "validation_status": "validated",
        "row_count": len(rows),
        "ledger_account_id": account.id,
        "ledger_name": account.name,
        "book_closing_balance": format(closing, "f") if closing is not None else None,
    }
    return rows, (f"{account.name} (books).json", "application/json", metadata, None)


def _tally_entries(db: Session, engagement: Engagement, ledger_ids: set[int]) -> list[dict[str, Any]]:
    """Active-import vouchers in the engagement period that touch any of ledger_ids, with all their lines."""
    active = set(dataset_summary(db, engagement.entity_id, _financial_year(engagement)).get("active_batch_ids", ()))
    scope = [JournalEntry.import_batch_id.in_(active or {-1})]
    if engagement.period_start is not None:
        scope.append(JournalEntry.posting_date >= engagement.period_start)
    if engagement.period_end is not None:
        scope.append(JournalEntry.posting_date <= engagement.period_end)
    touching = select(JournalLine.journal_entry_id).join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id).where(JournalLine.ledger_account_id.in_(ledger_ids or {-1}), *scope)
    query = (
        select(JournalLine, JournalEntry)
        .join(JournalEntry, JournalEntry.id == JournalLine.journal_entry_id)
        .where(JournalLine.journal_entry_id.in_(touching))
        .order_by(JournalEntry.posting_date, JournalEntry.id, JournalLine.source_row_number)
    )
    entries: dict[int, dict[str, Any]] = {}
    for line, entry in db.execute(query).all():
        row = entries.setdefault(entry.id, {"id": entry.id, "posting_date": entry.posting_date, "document_date": entry.document_date, "source_document_id": entry.source_document_id, "document_type": entry.document_type, "lines": []})
        row["lines"].append({"id": line.id, "ledger_account_id": line.ledger_account_id, "amount": line.amount, "meta": line.source_metadata or {}})
    return list(entries.values())


def _tally_books(db: Session, engagement: Engagement, kind: str, *, summary: bool) -> tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]:
    """Books side built from the imported Tally vouchers; summary: table totals for a PDF return."""
    ledgers = tally_books.classify(db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id)))
    entries = _tally_entries(db, engagement, ledgers.trigger_ids(kind))
    rows, metadata, name = tally_books.build(kind, entries, ledgers, summary=summary)
    return rows, (name, "application/json", metadata, None)


def _create(db: Session, engagement: Engagement, user: User, payload: ReconciliationInput, *, source_rows: list[dict[str, Any]] | None = None, book_rows: list[dict[str, Any]] | None = None, source_file: tuple[str, str, dict[str, Any], bytes | None] | None = None, book_file: tuple[str, str, dict[str, Any], bytes | None] | None = None, source_parts: list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]] | None = None, book_parts: list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]] | None = None, response: Response | None = None) -> Reconciliation:
    """source_parts / book_parts: several statutory or books files (e.g. one GSTR-2B per month, a purchase register per quarter), each stored as its own source and matched together."""
    require_role(user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    if source_parts is not None:
        parts = [(_row_payload(rows, "source"), file_data) for rows, file_data in source_parts]
        source_rows = [row for rows, _ in parts for row in rows]
    else:
        source_rows = _row_payload(source_rows if source_rows is not None else payload.source_rows, "source")
        parts = [(source_rows, source_file)]
    if book_parts is not None:
        books = [(_row_payload(rows, "book"), file_data) for rows, file_data in book_parts]
        book_rows = [row for rows, _ in books for row in rows]
    else:
        book_rows = _row_payload(book_rows if book_rows is not None else payload.book_rows, "book")
        books = [(book_rows, book_file)]
    fingerprint = _fingerprint(payload.kind, source_rows, book_rows, amount_tolerance=payload.amount_tolerance, evidence_reference=payload.evidence_reference, source_file=[file_data for _, file_data in parts] if source_parts is not None else source_file, book_file=[file_data for _, file_data in books] if book_parts is not None else book_file)
    if payload.idempotency_key:
        existing = db.scalar(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.kind == payload.kind, Reconciliation.idempotency_key == payload.idempotency_key))
        if existing is not None:
            if existing.input_fingerprint != fingerprint:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key is already used for a different reconciliation request")
            if response is not None:
                response.status_code = status.HTTP_200_OK
            return existing
    reconciliation = Reconciliation(
        organization_id=user.organization_id,
        engagement_id=engagement.id,
        entity_id=engagement.entity_id,
        kind=payload.kind,
        status="not_started",
        tolerance_config={"amount_tolerance": format(payload.amount_tolerance, "f")},
        input_fingerprint=fingerprint,
        idempotency_key=payload.idempotency_key,
        created_by_user_id=user.id,
    )
    db.add(reconciliation)
    db.flush()
    source_ids: list[int] = []
    for role, rows, file_data in [*(("statutory", rows, file_data) for rows, file_data in parts), *(("book", rows, file_data) for rows, file_data in books)]:
        if not rows and file_data is None:
            continue
        filename, media_type, metadata, raw_evidence = file_data or (
            f"{payload.kind}-{role}.json",
            "application/json",
            {"row_count": len(rows)},
            None,
        )
        source = ReconciliationSource(
            reconciliation_id=reconciliation.id,
            source_role=role,
            original_filename=filename,
            media_type=media_type,
            content_sha256=_source_hash(rows, raw_evidence),
            validation_status=str(metadata.get("validation_status", "validated")),
            row_count=len(rows),
            rows=rows,
            evidence_reference=metadata,
            raw_evidence=raw_evidence,
            imported_by_user_id=user.id,
        )
        db.add(source)
        db.flush()
        source_ids.append(source.id)
    if any(file_data is not None and str(file_data[2].get("validation_status", "validated")) == "evidence_only" for file_data in (*(file_data for _, file_data in parts), *(file_data for _, file_data in books))):
        reconciliation.status = "imported"
        reconciliation.source_total = Decimal("0")
        reconciliation.matched_total = Decimal("0")
        reconciliation.exception_total = Decimal("0")
    else:
        options = {
            "amount_tolerance": payload.amount_tolerance,
            "evidence_reference": {**payload.evidence_reference, "reconciliation_source_ids": source_ids},
        }
        try:
            result = result_for_kind(payload.kind, source_rows, book_rows, **options)
        except ValueError as exc:
            db.rollback()
            raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
        _persist_result(db, reconciliation, result, source_ids, book_rows)
        if not source_rows and not book_rows:
            reconciliation.status = "not_started"
    append_activity(db, actor_id=user.id, organization_id=user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="reconciliation.imported", object_type="reconciliation", object_id=reconciliation.id, metadata={"kind": reconciliation.kind, "status": reconciliation.status})
    try:
        db.commit()
    except IntegrityError:
        # A concurrent request may win the unique idempotency key race.  Roll
        # back and return the canonical winner only if its full fingerprint is
        # identical; changed reuse remains a conflict.
        db.rollback()
        if payload.idempotency_key:
            winner = db.scalar(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.kind == payload.kind, Reconciliation.idempotency_key == payload.idempotency_key))
            if winner is not None and winner.input_fingerprint == fingerprint:
                if response is not None:
                    response.status_code = status.HTTP_200_OK
                return winner
            if winner is not None:
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Idempotency key is already used for a different reconciliation request")
        raise
    db.refresh(reconciliation)
    return reconciliation


@router.get("/engagements/{engagement_id}/reconciliations", response_model=list[ReconciliationResponse])
def list_reconciliations(engagement_id: int, include_discarded: bool = Query(False), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    query = select(Reconciliation).where(Reconciliation.engagement_id == engagement.id)
    if not include_discarded:
        query = query.where(Reconciliation.status != "discarded")
    rows = db.scalars(query.order_by(Reconciliation.id.desc())).all()
    return [_response(row) for row in rows]


@router.post("/engagements/{engagement_id}/reconciliations", response_model=ReconciliationResponse, status_code=status.HTTP_201_CREATED)
def create_reconciliation(engagement_id: int, payload: ReconciliationInput, response: Response, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _response(_create(db, _engagement(db, engagement_id, current_user), current_user, payload, response=response))


# extraction (PDF) or source_family (workbook) of a file that can only be a return; "failed" is a GST return whose layout has changed
RETURN_FORMS = {"gstr1": "GSTR-1", "gstr3b": "GSTR-3B", "gstr2b_portal": "GSTR-2B", "failed": "GST return"}


def _read_book_files(uploads: list[UploadFile]) -> list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]]:
    """Several books files (e.g. a purchase register per quarter) make one books side: rows only, no file twice, row ids made unique per file."""
    if len(uploads) > MAX_SOURCE_FILES:
        raise HTTPException(status_code=413, detail=f"Upload at most {MAX_SOURCE_FILES} books files at a time.")
    parts: list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]] = []
    seen: set[str] = set()
    total = 0
    for upload in uploads:
        name = upload.filename or "book"

        def named(message: str) -> str:
            return f"{name}: {message}" if len(uploads) > 1 else message

        try:
            content = read_upload_limited(upload, MAX_UPLOAD_BYTES - total)
        except ValueError as exc:
            raise HTTPException(status_code=413, detail=named(public_detail(exc))) from exc
        total += len(content)
        digest = hashlib.sha256(content).hexdigest()
        if digest in seen:
            continue  # the same file picked twice
        seen.add(digest)
        try:
            rows, media, validation_status, metadata, evidence = parse_reconciliation_file(name, content)
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=named(public_detail(exc))) from exc
        form = RETURN_FORMS.get(metadata.get("extraction") or metadata.get("source_family"))
        if form:
            raise HTTPException(status_code=422, detail=f"{name} is a {form}, not books. Upload it as the return.")
        if validation_status == "evidence_only" and len(uploads) > 1:
            raise HTTPException(status_code=422, detail=named("Books files must be CSV or XLSX with rows; a PDF cannot be matched."))
        parts.append((rows, (name, media, {**metadata, "validation_status": validation_status}, evidence)))
    if len(parts) > 1:
        for index, (rows, _) in enumerate(parts, 1):
            for row in rows:  # CSV ids fall back to row order or the invoice number: both can repeat across files
                row["row_id"] = f"B{index}:{row['row_id']}"
    return parts


# source_family -> (register, reconciliation kind it is the books of, return, field with the company's own GSTIN)
SAP_REGISTERS = {
    sap_gst.SOURCE_FAMILY: ("purchase", "gst_2b_purchases", "GSTR-2B", "receiver_gstin"),
    sap_gst.SALES_FAMILY: ("sales", "gstr1_sales", "GSTR-1", "supplier_gstin"),
}


def _own_gstin_books(kind: str, parts: list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]], gstin: str | None) -> list[tuple[list[dict[str, Any]], tuple[str, str, dict[str, Any], bytes | None]]]:
    """A SAP register holds every GSTIN of the company, a return one: the other GSTINs' documents are left out, and counted in the file's notes."""
    kept = []
    for rows, (name, media, metadata, evidence) in parts:
        if metadata.get("source_family") in SAP_REGISTERS:
            register, needs, form, own_field = SAP_REGISTERS[metadata["source_family"]]
            if kind != needs:
                raise HTTPException(status_code=422, detail=f"{name} is a SAP {register} register. Use it as the books of a {form} reconciliation.")
            if gstin:
                own = [row for row in rows if row[own_field] == gstin]
                others = sorted({row[own_field] or "blank" for row in rows} - {gstin})
                if not own:
                    raise HTTPException(status_code=422, detail=f"{name} has no documents for GSTIN {gstin}, the one in the {form}. It has: {', '.join(others) or 'none'}.")
                if others:
                    metadata = {**metadata, "row_count": len(own), "notes": [*metadata["notes"], f"{len(rows) - len(own)} documents booked under other GSTINs were left out, because this {form} is for {gstin}: {', '.join(others)}."]}
                rows = own
        kept.append((rows, (name, media, metadata, evidence)))
    return kept


@router.post("/engagements/{engagement_id}/reconciliations/import", response_model=ReconciliationResponse, status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def import_reconciliation(
    engagement_id: int,
    response: Response,
    kind: str = Form(...),
    adapter: str = Form("generic"),
    file: UploadFile | None = File(None),
    files: list[UploadFile] | None = File(None),
    source_file: UploadFile | None = File(None),
    statutory_file: UploadFile | None = File(None),
    statutory: UploadFile | None = File(None),
    book_file: list[UploadFile] | None = File(None),
    book: UploadFile | None = File(None),
    books: UploadFile | None = File(None),
    book_ledger_id: int | None = Form(None),
    books_from_tally: bool = Form(False),
    idempotency_key: str | None = Form(None),
    amount_tolerance: Decimal = Form(Decimal("0.01")),
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    single = source_file or statutory_file or statutory or file
    uploads = list(files or ([single] if single is not None else []))
    if not uploads:
        raise HTTPException(status_code=422, detail="A CSV, XLSX, or PDF evidence file is required")
    if len(uploads) > MAX_SOURCE_FILES:
        raise HTTPException(status_code=413, detail=f"Upload at most {MAX_SOURCE_FILES} files at a time.")
    try:
        normalized_kind = normalize_kind(kind)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    adapter_key = adapter.strip().lower()
    if len(uploads) > 1 and adapter_key != "generic":
        raise HTTPException(status_code=422, detail="Upload one file at a time for this reconciliation.")

    def named(name: str, message: str) -> str:
        return f"{name}: {message}" if len(uploads) > 1 else message

    parsed: list[tuple[str, list[dict[str, Any]], str, str, dict[str, Any], bytes | None]] = []
    seen: set[str] = set()
    total = 0
    for upload in uploads:
        name = upload.filename or "source"
        try:
            source_bytes = read_upload_limited(upload, MAX_UPLOAD_BYTES - total)
        except ValueError as exc:
            raise HTTPException(status_code=413, detail=named(name, public_detail(exc))) from exc
        total += len(source_bytes)
        digest = hashlib.sha256(source_bytes).hexdigest()
        if digest in seen:
            continue  # the same file picked twice
        seen.add(digest)
        try:
            if adapter_key == "bank_statement":
                parsed_source = parse_bank_statement(source_bytes, upload.filename)
                parsed.append((name, list(parsed_source.source_rows), parsed_source.media_type, parsed_source.validation_status, {"row_count": parsed_source.row_count, "content_sha256": parsed_source.content_sha256, "source_family": parsed_source.source_family}, source_bytes))
            elif adapter_key == "challan":
                parsed_source = parse_challan(source_bytes, upload.filename)
                parsed.append((name, list(parsed_source.source_rows), parsed_source.media_type, parsed_source.validation_status, {"row_count": parsed_source.row_count, "content_sha256": parsed_source.content_sha256, "source_family": parsed_source.source_family}, source_bytes))
            elif adapter_key == "generic":
                parsed.append((name, *parse_reconciliation_file(name, source_bytes)))
            else:
                raise ValueError("Unsupported reconciliation source adapter")
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=named(name, public_detail(exc))) from exc
    for name, _, _, _, metadata, _ in parsed:
        if metadata.get("source_family") in SAP_REGISTERS:
            register, _, form, _ = SAP_REGISTERS[metadata["source_family"]]
            raise HTTPException(status_code=422, detail=f"{name} is a SAP {register} register, not a return. Upload it as the books of a {form} reconciliation.")
    if len(parsed) > 1:
        _check_portal_files(parsed)
    mark_amended_invoices([(metadata, rows) for _, rows, _, _, metadata, _ in parsed])
    source_rows = [row for _, rows, *_ in parsed for row in rows]
    source_status = "evidence_only" if parsed[0][3] == "evidence_only" else "validated"
    book_data = None
    book_rows: list[dict[str, Any]] = []
    book_parts = None
    selected_books = book_file or [upload for upload in (book, books) if upload is not None][:1]
    selected_book = selected_books[0] if selected_books else None
    engagement = _engagement(db, engagement_id, current_user)
    if len(selected_books) > 1 and normalized_kind == "bank":
        # The bank statement summary reads the books closing balance from its one books source.
        raise HTTPException(status_code=422, detail="Upload one books file for a bank reconciliation.")
    if book_ledger_id is not None:
        if normalized_kind != "bank":
            raise HTTPException(status_code=422, detail="Books from a ledger are only for bank reconciliations.")
        if selected_book is not None:
            raise HTTPException(status_code=422, detail="Send either a books file or a bank ledger, not both.")
        book_rows, book_data = _ledger_books(db, engagement, book_ledger_id)
    elif books_from_tally:
        if normalized_kind not in tally_books.BOOK_NAMES:
            raise HTTPException(status_code=422, detail="Books from Tally are not available for this reconciliation kind.")
        if selected_book is not None:
            raise HTTPException(status_code=422, detail="Send either a books file or books from Tally, not both.")
        pdf_return = source_status == "evidence_only"
        book_rows, book_data = _tally_books(db, engagement, normalized_kind, summary=pdf_return)
        if not book_rows:
            if not pdf_return:  # a PDF return needs no books; rows to match do
                raise HTTPException(status_code=422, detail=f"{tally_books.EMPTY[normalized_kind]} were found in the Tally import for this period. Pull from Tally first, or upload a books file instead.")
            book_data = None
    elif selected_book is None and source_rows and source_status != "evidence_only":
        # Without books every source row would be reported MISSING; a PDF source is evidence only and needs none.
        raise HTTPException(status_code=422, detail="A books file (book_file) is required to reconcile the source rows.")
    if selected_books:
        read = _own_gstin_books(normalized_kind, _read_book_files(selected_books), next((gstin for *_, metadata, _ in parsed if (gstin := _portal_identity(metadata)[0])), None))
        if len(read) == 1:  # one file keeps the single-file fingerprint
            book_rows, book_data = read[0]
        else:
            book_parts = read
    files_data = [(name, media, {**metadata, "validation_status": status_}, evidence) for name, _, media, status_, metadata, evidence in parsed]
    shas = [hashlib.sha256(evidence).hexdigest() if evidence else None for *_, evidence in files_data]
    if len(parsed) == 1:
        payload = ReconciliationInput(kind=normalized_kind, amount_tolerance=amount_tolerance, idempotency_key=idempotency_key, evidence_reference={"source_sha256": shas[0]})
        row = _create(db, engagement, current_user, payload, source_rows=source_rows, book_rows=book_rows, source_file=files_data[0], book_file=book_data, book_parts=book_parts, response=response)
    else:
        payload = ReconciliationInput(kind=normalized_kind, amount_tolerance=amount_tolerance, idempotency_key=idempotency_key, evidence_reference={"source_sha256": shas})
        row = _create(db, engagement, current_user, payload, book_rows=book_rows, source_parts=[(rows, file_data) for (_, rows, *_), file_data in zip(parsed, files_data)], book_file=book_data, book_parts=book_parts, response=response)
    return _response(row)


MAX_SOURCE_FILES = 200


def _portal_identity(metadata: dict[str, Any]) -> tuple[str | None, str | None]:
    """GSTIN and return (form, year, period) of a GST portal file, when its parser read them: 2B workbook or 3B / GSTR-1 PDF."""
    info = metadata.get("return_summary") or metadata
    period = info.get("tax_period") or info.get("period")
    form = info.get("form") or info.get("source_family")
    return info.get("gstin"), (f"{form} {info.get('financial_year') or ''} {period}".strip() if period else None)


def _check_portal_files(parsed: list[tuple[str, list[dict[str, Any]], str, str, dict[str, Any], bytes | None]]) -> None:
    """Several statutory files make one reconciliation: same kind of file, one taxpayer, no period twice; row ids made unique per file."""
    if len({status_ == "evidence_only" for _, _, _, status_, _, _ in parsed}) > 1:
        raise HTTPException(status_code=422, detail="Upload the PDF returns and the CSV/XLSX exports as separate reconciliations: PDFs are kept as evidence, exports are matched.")
    gstin_from: dict[str, str] = {}
    period_from: dict[str, str] = {}
    for index, (name, rows, _, _, metadata, _) in enumerate(parsed, 1):
        gstin, period = _portal_identity(metadata)
        if gstin:
            other = next(iter(gstin_from.items()), None)
            if other and other[0] != gstin:
                raise HTTPException(status_code=422, detail=f"{name}: GSTIN {gstin} differs from {other[0]} in {other[1]}. Upload one taxpayer's files together.")
            gstin_from.setdefault(gstin, name)
        if period:
            if period in period_from:
                raise HTTPException(status_code=422, detail=f"{name}: {period} is already in {period_from[period]}. Upload each return period once.")
            period_from[period] = name
        for row in rows:  # 2B ids are sheet:row, and CSV ids fall back to row order: both repeat across files
            row["row_id"] = f"F{index}:{row['row_id']}"


@router.get("/engagements/{engagement_id}/reconciliations/bank-ledgers")
def list_bank_ledgers(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Ledgers under Bank Accounts or Bank OD A/c, to use as the books side of a bank reconciliation."""
    engagement = _engagement(db, engagement_id, current_user)
    accounts = db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.name)).all()
    return [{"id": account.id, "name": account.name, "group_name": account.group_name} for account in accounts if account_in_group(account, *BANK_GROUPS)]


@router.get("/engagements/{engagement_id}/reconciliations/{reconciliation_id}", response_model=ReconciliationResponse)
def get_reconciliation(engagement_id: int, reconciliation_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    row = db.scalar(select(Reconciliation).where(Reconciliation.id == reconciliation_id, Reconciliation.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    return _response(row)


@router.get("/engagements/{engagement_id}/reconciliations/{reconciliation_id}/export", dependencies=[Depends(limit_heavy)])
def export_reconciliation(engagement_id: int, reconciliation_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    row = db.scalar(select(Reconciliation).where(Reconciliation.id == reconciliation_id, Reconciliation.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    return Response(reconciliation_xlsx(row), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="RC-{row.id:02d}-{row.kind}.xlsx"'})


def _statutory_rows(row: Reconciliation) -> list[dict[str, Any]]:
    return [item for source in row.sources if source.source_role == "statutory" for item in source.rows]


def _rematch(db: Session, row: Reconciliation) -> None:
    """Rebuild matches and exceptions from the stored sources (explanations on the old exceptions are discarded)."""
    statutory = _statutory_rows(row)
    books = [item for source in row.sources if source.source_role == "book" for item in source.rows]
    if any(source.validation_status == "evidence_only" for source in row.sources):
        row.status = "imported"
        return
    db.execute(delete(ReconciliationMatch).where(ReconciliationMatch.reconciliation_id == row.id).execution_options(allow_reconciliation_rebuild=True))
    db.execute(delete(ReconciliationException).where(ReconciliationException.reconciliation_id == row.id).execution_options(allow_reconciliation_rebuild=True))
    db.expire(row, ["matches", "exceptions"])
    row.reviewed_by_user_id = None  # the review covered the exceptions being rebuilt
    row.reviewed_at = None
    result = _match(row, statutory, books, [source.id for source in row.sources])
    _persist_result(db, row, result, [source.id for source in row.sources], books)


def _match(row: Reconciliation, statutory: list[dict[str, Any]], books: list[dict[str, Any]], source_ids: list[int]):
    return result_for_kind(
        row.kind,
        statutory,
        books,
        amount_tolerance=Decimal(str((row.tolerance_config or {}).get("amount_tolerance", "0.01"))),
        evidence_reference={"reconciliation_source_ids": source_ids},
    )


@router.post("/engagements/{engagement_id}/reconciliations/{reconciliation_id}/run", response_model=ReconciliationResponse, dependencies=[Depends(limit_heavy)])
def run_reconciliation(engagement_id: int, reconciliation_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = db.scalar(select(Reconciliation).where(Reconciliation.id == reconciliation_id, Reconciliation.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    if row.status == "approved":
        raise HTTPException(status_code=409, detail="Approved reconciliation cannot be rerun")
    _reject_discarded(row)
    _rematch(db, row)
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=row.entity_id, engagement_id=row.engagement_id, action="reconciliation.ran", object_type="reconciliation", object_id=row.id, metadata={"status": row.status})
    db.commit()
    db.refresh(row)
    return _response(row)


@router.post("/engagements/{engagement_id}/reconciliations/{reconciliation_id}/books", response_model=ReconciliationResponse, dependencies=[Depends(limit_heavy)])
def add_reconciliation_books(engagement_id: int, reconciliation_id: int, book_file: list[UploadFile] = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Attach the books file(s) to a reconciliation imported without one, then re-match it."""
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    parts = _read_book_files(book_file)
    if any(metadata.get("validation_status") == "evidence_only" for _, (_, _, metadata, _) in parts):
        raise HTTPException(status_code=422, detail="The books file must be a CSV or XLSX with rows; a PDF cannot be matched.")
    # Lock before the attach-once check so two concurrent uploads cannot both add a books file.
    row = lock_row(db, Reconciliation, reconciliation_id, Reconciliation.engagement_id == engagement.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    if row.status == "approved":
        raise HTTPException(status_code=409, detail="Approved reconciliation cannot be changed")
    _reject_discarded(row)
    if any(source.source_role == "book" for source in row.sources):
        raise HTTPException(status_code=409, detail="This reconciliation already has a books file; import a new reconciliation to use a different one")
    if len(parts) > 1 and row.kind == "bank":
        raise HTTPException(status_code=422, detail="Upload one books file for a bank reconciliation.")
    gstin = next((gstin for source in row.sources if (gstin := _portal_identity(source.evidence_reference or {})[0])), None)
    parts = [(_row_payload(rows, "book"), file_data) for rows, file_data in _own_gstin_books(row.kind, parts, gstin)]
    try:  # validate the books (e.g. numeric fields) before anything is stored
        _match(row, _statutory_rows(row), [item for rows, _ in parts for item in rows], [])
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    added = []
    for rows, (filename, media_type, metadata, evidence) in parts:
        content_sha256 = _source_hash(rows, evidence)
        added.append({"filename": filename, "sha256": content_sha256})
        row.sources.append(ReconciliationSource(
            source_role="book",
            original_filename=filename,
            media_type=media_type,
            content_sha256=content_sha256,
            validation_status=str(metadata.get("validation_status", "validated")),
            row_count=len(rows),
            rows=rows,
            evidence_reference=metadata,
            raw_evidence=evidence,
            imported_by_user_id=current_user.id,
        ))
    db.flush()
    _rematch(db, row)
    # The inputs now include the books, so the fingerprint chains the original one with the books file(s).
    row.input_fingerprint = hashlib.sha256(json.dumps({"previous": row.input_fingerprint, "book_file": added[0] if len(added) == 1 else added}, sort_keys=True).encode()).hexdigest()
    row.updated_at = utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=row.entity_id, engagement_id=row.engagement_id, action="reconciliation.books_added", object_type="reconciliation", object_id=row.id, metadata={"status": row.status, "filename": ", ".join(item["filename"] for item in added)})
    db.commit()
    db.refresh(row)
    return _response(row)


def _reject_discarded(row: Reconciliation) -> None:
    if row.status == "discarded":
        raise HTTPException(status_code=409, detail="Discarded reconciliation cannot be changed")


@router.post("/engagements/{engagement_id}/reconciliations/{reconciliation_id}/discard", response_model=ReconciliationResponse)
def discard_reconciliation(engagement_id: int, reconciliation_id: int, payload: DiscardInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Set a mistaken reconciliation aside. Nothing is deleted: sources, matches and exceptions stay for the audit trail."""
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = lock_row(db, Reconciliation, reconciliation_id, Reconciliation.engagement_id == engagement.id)
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    if row.status not in DISCARDABLE_STATES:
        raise HTTPException(status_code=409, detail=f"A {row.status} reconciliation cannot be discarded")
    previous = {"status": row.status, "idempotency_key": row.idempotency_key}
    row.status = "discarded"
    row.discarded_by_user_id = current_user.id
    row.discarded_at = utcnow()
    row.discard_reason = payload.reason
    row.idempotency_key = None  # frees the key, so a corrected import can reuse it
    row.updated_at = utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=row.entity_id, engagement_id=row.engagement_id, action="reconciliation.discarded", object_type="reconciliation", object_id=row.id, metadata={"previous_status": previous["status"], "idempotency_key": previous["idempotency_key"], "reason": payload.reason})
    db.commit()
    db.refresh(row)
    return _response(row)


@router.patch("/engagements/{engagement_id}/reconciliations/{reconciliation_id}", response_model=ReconciliationResponse)
def transition_reconciliation(engagement_id: int, reconciliation_id: int, payload: ReconciliationStatusInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = db.scalar(select(Reconciliation).where(Reconciliation.id == reconciliation_id, Reconciliation.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Reconciliation not found")
    _reject_discarded(row)
    allowed = {"not_started": {"imported"}, "imported": {"matched", "exceptions"}, "matched": {"reviewed"}, "exceptions": {"reviewed"}, "reviewed": {"approved"}, "approved": set()}
    if payload.status not in allowed.get(row.status, set()) and payload.status != row.status:
        raise HTTPException(status_code=422, detail=f"Invalid reconciliation transition: {row.status} -> {payload.status}")
    if payload.status == "approved":
        require_role(current_user, "admin", "partner")
        if any(item.status == "open" for item in row.exceptions):
            raise HTTPException(status_code=409, detail="All reconciliation exceptions must be reviewed before approval")
        row.approved_by_user_id = current_user.id
        row.approved_at = utcnow()
    if payload.status == "reviewed":
        row.reviewed_by_user_id = current_user.id
        row.reviewed_at = utcnow()
    row.status = payload.status
    row.updated_at = utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=row.entity_id, engagement_id=row.engagement_id, action="reconciliation.status_changed", object_type="reconciliation", object_id=row.id, metadata={"status": row.status, "note": payload.note})
    db.commit()
    db.refresh(row)
    return _response(row)


@router.patch("/engagements/{engagement_id}/reconciliations/{reconciliation_id}/exceptions/{exception_id}", response_model=ExceptionResponse)
def update_reconciliation_exception(engagement_id: int, reconciliation_id: int, exception_id: int, payload: ExceptionUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, *WRITE_ROLES)
    row = db.scalar(select(ReconciliationException).where(ReconciliationException.id == exception_id, ReconciliationException.reconciliation_id == reconciliation_id))
    if row is None or row.reconciliation.engagement_id != engagement.id:
        raise HTTPException(status_code=404, detail="Reconciliation exception not found")
    if row.reconciliation.status == "approved":
        raise HTTPException(status_code=409, detail="Approved reconciliation exceptions are immutable")
    _reject_discarded(row.reconciliation)
    if payload.status is not None:
        row.status = payload.status
    if payload.resolution is not None:
        row.resolution = payload.resolution
    if payload.explanation is not None:
        row.explanation = payload.explanation
    if row.status in {"reviewed", "resolved", "accepted"}:
        row.reviewer_user_id = current_user.id
        row.reviewed_at = utcnow()
    row.reconciliation.updated_at = utcnow()
    open_count = db.scalar(select(ReconciliationException.id).where(ReconciliationException.reconciliation_id == reconciliation_id, ReconciliationException.status == "open").limit(1))
    if not open_count and row.reconciliation.status == "exceptions":
        row.reconciliation.status = "reviewed"
        row.reconciliation.reviewed_by_user_id = current_user.id
        row.reconciliation.reviewed_at = utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="reconciliation.exception_updated", object_type="reconciliation_exception", object_id=row.id, metadata={"status": row.status, "resolution": row.resolution})
    db.commit()
    db.refresh(row)
    return row
