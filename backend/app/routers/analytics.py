from __future__ import annotations

from datetime import date
from collections.abc import Callable, Iterable
from decimal import Decimal
import functools
import hashlib
import json
import secrets
import threading
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Request, UploadFile, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, cast, delete, func, or_, select
from sqlalchemy.orm import Session

from app import build_process
from app.audit.activity import append_activity, require_role, get_engagement
from app.audit.immutability import require_mutable_engagement
from app.audit.analytics import build_schedule_iii
from app.audit.findings import worked_on_finding
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.models import (
    AccountMapping,
    AuditException,
    BalanceCheckpoint,
    Entity,
    FinancialPeriod,
    ImportBatch,
    JournalEntry,
    JournalLine,
    LedgerAccount,
    TrialBalanceSnapshot,
    User,
)
from app.db.session import get_db
from app.errors import public_detail
from app.financials import formatpack
from app.ingestion.datasets import dataset_summary
from app.ingestion.limits import MAX_UPLOAD_BYTES, UploadTooLargeError, read_upload_limited
from app.ingestion.source_common import AdapterValidationError, _date as _source_date, _header_key
from app.rendered_json import cached_json, cached_value, encode, prepare
from app.ingestion.trial_balance import TrialBalanceFormatError, compare_to_books, read_trial_balance_xlsx


router = APIRouter(tags=["analytics"])


class AccountMappingInput(BaseModel):
    ledger_account_id: int
    statement_section: Literal["balance_sheet", "profit_loss"] | None = None
    schedule: str = "Schedule III"
    line_item: str | None = None
    review_state: str = "PENDING"
    mapping_source: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    reviewer_notes: str | None = None
    source_reference: dict[str, Any] = Field(default_factory=dict)


class AccountMappingPatch(BaseModel):
    statement_section: Literal["balance_sheet", "profit_loss"] | None = None
    schedule: str | None = None
    line_item: str | None = None
    review_state: str | None = None
    mapping_source: str | None = None
    confidence: float | None = Field(default=None, ge=0, le=1)
    reviewer_notes: str | None = None
    source_reference: dict[str, Any] | None = None


class AccountMappingResponse(BaseModel):
    id: int
    entity_id: int
    ledger_account_id: int
    engagement_id: int | None
    financial_year: int | None
    statement_section: str | None
    schedule: str
    line_item: str | None
    line_code: str | None = None
    review_state: str
    mapping_source: str | None
    confidence: float | None
    reviewer_notes: str | None
    reviewed_by_user_id: int | None
    source_reference: dict[str, Any]

    model_config = ConfigDict(from_attributes=True)


def _entity(db: Session, engagement: Engagement, user: User) -> Entity:
    row = db.scalar(
        select(Entity).where(Entity.id == engagement.entity_id, Entity.organization_id == user.organization_id)
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Entity not found")
    return row


def _financial_year(engagement: Engagement) -> int | None:
    if engagement.period_start is not None:
        return engagement.period_start.year if engagement.period_start.month >= 4 else engagement.period_start.year - 1
    return None


def _period_bounds(engagement: Engagement, dataset: dict[str, Any]) -> tuple[date, date]:
    if engagement.period_start is not None and engagement.period_end is not None:
        return engagement.period_start, engagement.period_end
    for snapshot in dataset.get("snapshots", ()):
        start = snapshot.get("period_start")
        end = snapshot.get("period_end")
        if isinstance(start, date) and isinstance(end, date):
            return start, end
    year = int(dataset.get("financial_year") or date.today().year)
    return date(year, 4, 1), date(year + 1, 3, 31)


def _snapshot_payload(snapshot: TrialBalanceSnapshot) -> dict[str, Any]:
    return {
        "id": snapshot.id,
        "import_batch_id": snapshot.import_batch_id,
        "ledger_account_id": snapshot.ledger_account_id,
        "period_start": snapshot.period_start,
        "period_end": snapshot.period_end,
        "opening_balance": snapshot.opening_balance,
        "total_debits": snapshot.total_debits,
        "total_credits": snapshot.total_credits,
        "closing_balance": snapshot.closing_balance,
    }


_DUE_DATE_HEADERS = {"duedate", "netduedate", "dueon", "invoiceduedate", "paymentduedate"}


def _line_due_date(db: Session, batch_ids: Iterable[Any]) -> Any:
    """The line's first due date, from its dimensions then its source metadata, read in SQL.

    Decoding every line's JSON in Python took seconds on a full year, and the due date is all analytics reads from it.
    A GL dump keeps each row under the file's own headers ("Net due date"), the same on every row, so one line per
    batch tells which spellings to read.
    """
    keys = ("due_date", "invoice_due_date", "payment_due_date")
    paths = [column[key] for column in (JournalLine.dimensions, JournalLine.source_metadata) for key in keys]
    headers: dict[str, None] = {}
    for batch_id in batch_ids:
        row = db.scalar(select(JournalLine.source_metadata).join(JournalEntry, JournalLine.journal_entry_id == JournalEntry.id).where(JournalEntry.import_batch_id == batch_id).limit(1))
        headers.update(dict.fromkeys(key for key in row or () if key not in keys and _header_key(key) in _DUE_DATE_HEADERS))
    paths += [JournalLine.source_metadata[header] for header in headers]
    return func.coalesce(*(func.nullif(path.as_string(), "") for path in paths))


def _due_date(value: str | None) -> date | None:
    """A due date as the file wrote it. One that cannot be read is no due date: the voucher date is used, and the report says so."""
    if not value:
        return None
    try:
        return date.fromisoformat(value[:10])
    except ValueError:
        try:
            return _source_date(value, row_number=0, label="due date", required=False)
        except AdapterValidationError:
            return None


# One full-year build at a time per process: each needs ~450 MB, and two at once (the
# Analytics page asks for analytics and statements together) ran the 1 GB container out of memory.
# Reports and exports run in the build process (app/build_process.py), so at most two run at once in all.
_HEAVY_BUILD = threading.RLock()


def one_heavy_build_at_a_time(fn):
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        with _HEAVY_BUILD:
            return fn(*args, **kwargs)
    return wrapper


def _active_snapshots(db: Session, engagement: Engagement) -> tuple[dict[str, Any], set[int], list[TrialBalanceSnapshot]]:
    resolution = dataset_summary(db, engagement.entity_id, _financial_year(engagement))
    query = select(TrialBalanceSnapshot).where(TrialBalanceSnapshot.entity_id == engagement.entity_id)
    if engagement.period_start is not None:
        query = query.where(TrialBalanceSnapshot.period_start == engagement.period_start)
    if engagement.period_end is not None:
        query = query.where(TrialBalanceSnapshot.period_end == engagement.period_end)
    snapshots = db.scalars(query.order_by(TrialBalanceSnapshot.id)).all()
    active_ids = set(resolution.get("active_batch_ids", ())) | set(resolution.get("baseline_batch_ids", ()))
    # Analytics must never resurrect superseded/stale snapshots.  Legacy rows
    # without an import batch are intentionally excluded from API reports.
    snapshots = [row for row in snapshots if row.import_batch_id in active_ids]
    return resolution, active_ids, snapshots


def unmapped_ledger_count(db: Session, engagement: Engagement) -> int:
    """Ledgers in the engagement's active books with no reviewed Schedule III mapping for its year."""
    resolution = dataset_summary(db, engagement.entity_id, _financial_year(engagement))
    active_ids = set(resolution.get("active_batch_ids", ())) | set(resolution.get("baseline_batch_ids", ()))
    query = select(TrialBalanceSnapshot.ledger_account_id).where(
        TrialBalanceSnapshot.entity_id == engagement.entity_id, TrialBalanceSnapshot.import_batch_id.in_(active_ids),
    )
    if engagement.period_start is not None:
        query = query.where(TrialBalanceSnapshot.period_start == engagement.period_start)
    if engagement.period_end is not None:
        query = query.where(TrialBalanceSnapshot.period_end == engagement.period_end)
    rows = db.execute(
        select(AccountMapping.ledger_account_id, AccountMapping.line_item, AccountMapping.review_state).where(
            AccountMapping.entity_id == engagement.entity_id,
            AccountMapping.financial_year == (resolution.get("financial_year") or _financial_year(engagement)),
            or_(AccountMapping.engagement_id == engagement.id, AccountMapping.engagement_id.is_(None)),
        ).order_by(AccountMapping.engagement_id.is_(None).desc(), AccountMapping.id)  # the engagement's own mapping wins
    )
    mapped = {ledger_id: bool(line_item) and str(state).strip().upper() in {"APPROVED", "REVIEWED"} for ledger_id, line_item, state in rows}
    return sum(not mapped.get(ledger_id, False) for ledger_id in set(db.scalars(query)))


def _dataset_for_engagement(db: Session, engagement: Engagement, *, with_lines: bool = True) -> dict[str, Any]:
    """The engagement's books and its ledger mappings. Callers must not change what they are given.

    with_lines=False leaves journal_entries empty, for callers that only need the trial balance.
    """
    books = _kept_books(db, engagement) if with_lines and build_process.in_child else _load_books(db, engagement, with_lines)
    mappings = db.scalars(
        select(AccountMapping).where(
            AccountMapping.entity_id == engagement.entity_id,
            or_(AccountMapping.engagement_id == engagement.id, AccountMapping.engagement_id.is_(None)),
            or_(AccountMapping.financial_year == books["financial_year"], AccountMapping.financial_year.is_(None)),
        ).order_by(AccountMapping.id)
    ).all()
    return {**books, "mappings": mappings}


# The last books the build process loaded, with their stamp: about 190 MB for 134,000 lines, so only one and only there.
# Statements after analytics, or either after a mapping change, then skip reading every voucher line again.
_BOOKS: tuple[str, dict[str, Any]] | None = None


def _kept_books(db: Session, engagement: Engagement) -> dict[str, Any]:
    global _BOOKS

    def read_stamp() -> str:
        parts = [_books_parts(db, engagement), dataset_summary(db, engagement.entity_id, _financial_year(engagement), store=True)]
        return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()

    stamp = read_stamp()
    if _BOOKS is not None and _BOOKS[0] == stamp:
        return _BOOKS[1]
    _BOOKS = None  # free the old books before loading the next
    books = _load_books(db, engagement, with_lines=True)
    if read_stamp() == stamp:  # not if an import landed while they loaded
        _BOOKS = (stamp, books)
    return books


def _load_books(db: Session, engagement: Engagement, with_lines: bool) -> dict[str, Any]:
    requested_year = _financial_year(engagement)
    resolution, active_ids, snapshots = _active_snapshots(db, engagement)
    year = resolution.get("financial_year") or requested_year

    accounts = db.execute(
        select(LedgerAccount.id, LedgerAccount.external_code, LedgerAccount.name, LedgerAccount.group_name, LedgerAccount.normal_balance)
        .where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.id)
    ).all()
    account_payload = [
        {
            "id": account.id,
            "external_code": account.external_code,
            "name": account.name,
            "group_name": account.group_name,
            "normal_balance": account.normal_balance,
        }
        for account in accounts
    ]

    # Column query, not ORM entities: analytics only reads these fields, and one join beats loading every line object.
    line_query = (
        select(
            JournalEntry.id, JournalEntry.source_document_id, JournalEntry.posting_date, JournalEntry.document_date,
            JournalLine.id, JournalLine.ledger_account_id, JournalLine.amount, JournalLine.side,
            JournalLine.customer, JournalLine.supplier, _line_due_date(db, active_ids if with_lines else ()),
        )
        .outerjoin(JournalLine, JournalLine.journal_entry_id == JournalEntry.id)
        .where(JournalEntry.entity_id == engagement.entity_id, JournalEntry.import_batch_id.in_(active_ids))
        .order_by(JournalEntry.posting_date, JournalEntry.id, JournalLine.id)
    )
    if engagement.period_start is not None:
        line_query = line_query.where(JournalEntry.posting_date >= engagement.period_start)
    if engagement.period_end is not None:
        line_query = line_query.where(JournalEntry.posting_date <= engagement.period_end)
    account_by_id = {account.id: account for account in accounts}
    entries_by_id: dict[int, dict[str, Any]] = {}
    # Stream the rows: a full year's lines fetched at once ran the server out of memory.
    rows = db.execute(line_query, execution_options={"yield_per": 2000}) if active_ids and with_lines else ()
    for entry_id, document_id, posting_date, document_date, line_id, account_id, amount, side, customer, supplier, due_date in rows:
        entry = entries_by_id.get(entry_id)
        if entry is None:
            entry = entries_by_id[entry_id] = {"id": entry_id, "source_document_id": document_id, "posting_date": posting_date, "document_date": document_date, "lines": []}
        if line_id is None:  # an entry without lines stays in the payload, as before
            continue
        account = account_by_id.get(account_id)
        entry["lines"].append({
            "id": line_id,
            "ledger_account_id": account_id,
            "amount": amount,
            "side": side,
            "customer": customer,
            "supplier": supplier,
            "due_date": _due_date(due_date),
            "account_name": getattr(account, "name", None),
            "account_group": getattr(account, "group_name", None),
            "source_ref": {"journal_entry_id": entry_id, "journal_line_id": line_id, "source_document_id": document_id},
        })
    journal_payload = list(entries_by_id.values())

    start, end = _period_bounds(engagement, {"financial_year": year, "snapshots": [_snapshot_payload(row) for row in snapshots]})
    prior_start = start.replace(year=start.year - 1)
    prior_end = end.replace(year=end.year - 1)
    prior = db.scalars(
        select(TrialBalanceSnapshot).where(
            TrialBalanceSnapshot.entity_id == engagement.entity_id,
            TrialBalanceSnapshot.period_start == prior_start,
            TrialBalanceSnapshot.period_end == prior_end,
        ).order_by(TrialBalanceSnapshot.id)
    ).all()
    prior_ids = set(db.scalars(select(ImportBatch.id).join(FinancialPeriod, FinancialPeriod.id == ImportBatch.financial_period_id).where(ImportBatch.entity_id == engagement.entity_id, ImportBatch.status == "ACTIVE", FinancialPeriod.period_start == prior_start, FinancialPeriod.period_end == prior_end)).all())
    prior = [row for row in prior if row.import_batch_id in prior_ids]
    return {
        "entity_id": engagement.entity_id,
        "engagement_id": engagement.id,
        "financial_year": year,
        "dataset_fingerprint": resolution.get("dataset_fingerprint"),
        "source_batch_ids": resolution.get("source_batch_ids", []),
        "readiness": resolution.get("readiness"),
        "active_batch_ids": sorted(active_ids, key=str),
        "accounts": account_payload,
        "snapshots": [_snapshot_payload(row) for row in snapshots],
        "prior_snapshots": [_snapshot_payload(row) for row in prior] or None,
        "journal_entries": journal_payload,
        "period_start": start,
        "period_end": end,
    }


TB_AGREEMENT = "ANALYTICS-TB-AGREEMENT"


def _finding_fingerprint(finding: dict[str, Any]) -> str:
    if finding.get("rule_id") == TB_AGREEMENT:  # the same difference in a revised file is the same finding
        finding = {key: value for key, value in finding.items() if key != "source_reference"}
    payload = json.dumps(finding, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(f"analytics-v1:{payload}".encode()).hexdigest()


def _persist_findings(db: Session, engagement: Engagement, report: dict[str, Any]) -> None:
    start = engagement.period_start or date(int(report.get("financial_year") or date.today().year), 4, 1)
    end = engagement.period_end or date(start.year + 1, 3, 31)
    findings = [*report.get("variance_findings", ()), *report.get("tb_agreement_findings", ())]
    fingerprints = [_finding_fingerprint(finding) for finding in findings]
    # One lookup for every fingerprint instead of one SELECT per finding.
    seen = set(db.scalars(select(AuditException.fingerprint).where(AuditException.engagement_id == engagement.id, AuditException.fingerprint.in_(fingerprints))).all()) if fingerprints else set()
    for finding, fingerprint in zip(findings, fingerprints):
        if fingerprint in seen:
            continue
        seen.add(fingerprint)
        db.add(AuditException(
            fingerprint=fingerprint,
            rule_version="analytics-v1",
            engagement_id=engagement.id,
            entity_id=engagement.entity_id,
            period_start=start,
            period_end=end,
            rule_name=finding["rule_name"],
            rule_id=finding.get("rule_id"),
            ledger_account_id=finding.get("ledger_account_id"),
            severity=finding.get("severity", "warning"),
            message=finding["message"],
            status="open",
            explanation=finding.get("explanation"),
            suggested_action=finding.get("suggested_action"),
            account_refs=finding.get("account_refs", []),
            source_reference=finding.get("source_reference", {}),
        ))


# New per process: a deploy may change how reports are built, so an ETag from the last one must not match.
_PROCESS_TOKEN = secrets.token_hex(8)


def _inputs_stamp(db: Session, engagement: Engagement) -> str:
    """Identity of every row the report reads: the books and the ledger mappings, which reviewers edit."""
    mappings = db.execute(
        select(AccountMapping.id, AccountMapping.updated_at, AccountMapping.line_code, AccountMapping.review_state, AccountMapping.reviewer_notes)
        .where(AccountMapping.entity_id == engagement.entity_id).order_by(AccountMapping.id)
    ).all()
    parts = [_PROCESS_TOKEN, *_books_parts(db, engagement), [list(row) for row in mappings]]
    return hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()


def _books_parts(db: Session, engagement: Engagement) -> list[Any]:
    """Identity of the imported books, from a few small queries instead of the full-year load.

    Imported rows are only ever added or deleted, never edited, so a table's count and highest id stand for
    its rows; ledger accounts, which a re-sync can rename, go in whole.
    shortcut: count and highest id assume ids are never reused, as Postgres sequences guarantee; SQLite can reuse
    the top id after a delete, so a same-size re-import there may serve the old report until the next restart.
    """
    entity_id = engagement.entity_id

    def rows(query: Any) -> list[list[Any]]:
        return [list(row) for row in db.execute(query).all()]

    def size(model: Any) -> list[Any]:
        return list(db.execute(select(func.count(model.id), func.max(model.id)).where(model.entity_id == entity_id)).one())

    return [
        engagement.id,
        rows(select(Engagement.period_start, Engagement.period_end).where(Engagement.id == engagement.id)),  # not the loaded object, which may be older than the build
        rows(
            select(
                ImportBatch.id, ImportBatch.status, ImportBatch.kind, ImportBatch.source_family, ImportBatch.content_sha256,
                ImportBatch.coverage_start, ImportBatch.coverage_end, FinancialPeriod.period_start, FinancialPeriod.period_end,
            )
            .join(FinancialPeriod, FinancialPeriod.id == ImportBatch.financial_period_id)
            .where(ImportBatch.entity_id == entity_id).order_by(ImportBatch.id)
        ),
        size(JournalEntry), size(TrialBalanceSnapshot), size(BalanceCheckpoint),
        rows(
            select(LedgerAccount.id, LedgerAccount.external_code, LedgerAccount.name, LedgerAccount.group_name, LedgerAccount.normal_balance, cast(LedgerAccount.group_path, String))
            .where(LedgerAccount.entity_id == entity_id).order_by(LedgerAccount.id)
        ),
    ]


def _report(db: Session, engagement: Engagement) -> dict[str, Any]:
    """The report as /analytics sends it, for the routes that answer with one part of it."""
    return _open_report(db, engagement, cached_value)


# By engagement: the stamp and findings of a report built before anyone asked for it. Building ahead must not fill the
# findings queue: a half-finished import or unmapped ledgers would leave findings that nobody would have seen.
_UNSAVED_FINDINGS: dict[int, tuple[str, dict[str, Any]]] = {}


def _open_report(db: Session, engagement: Engagement, serve: Callable[[Callable[[], str], Callable[[], bytes]], Any]) -> Any:
    """serve(read_stamp, build) the report, then save the findings if it was built ahead."""
    stamps: list[str] = []

    def read_stamp() -> str:
        stamps.append(_inputs_stamp(db, engagement))
        return stamps[-1]

    served = serve(read_stamp, lambda: build_process.run(db, analytics_body, engagement.id))
    stamp, findings = _UNSAVED_FINDINGS.get(engagement.id, (None, None))
    if findings is not None and stamp == stamps[0]:
        _persist_findings(db, engagement, findings)
        if db.new:
            db.commit()
        _UNSAVED_FINDINGS.pop(engagement.id, None)
    return served


def prepare_analytics(db: Session, engagement: Engagement) -> None:
    stamps: list[str] = []

    def read_stamp() -> str:
        stamps.append(_inputs_stamp(db, engagement))
        return stamps[-1]

    def build() -> bytes:
        body, findings = build_process.run(db, analytics_ahead, engagement.id)
        _UNSAVED_FINDINGS[engagement.id] = (stamps[0], findings)
        return body

    prepare(read_stamp, build)


@one_heavy_build_at_a_time
def analytics_ahead(db: Session, engagement_id: int) -> tuple[bytes, dict[str, Any]]:
    """The encoded report, and its findings for whoever opens it to save. Runs in the build process."""
    engagement = db.get(Engagement, engagement_id)
    report = build_schedule_iii(_dataset_for_engagement(db, engagement), entity_id=engagement.entity_id)
    return encode(jsonable_encoder(report)), {key: report.get(key) for key in ("financial_year", "variance_findings", "tb_agreement_findings") if report.get(key)}


@one_heavy_build_at_a_time
def analytics_body(db: Session, engagement_id: int) -> bytes:
    """Build and encode the report, and save its findings. Runs in the build process."""
    engagement = db.get(Engagement, engagement_id)
    report = build_schedule_iii(_dataset_for_engagement(db, engagement), entity_id=engagement.entity_id)
    _persist_findings(db, engagement, report)
    if db.new:  # a repeat visit finds nothing new, so skip the write
        db.commit()
    return encode(jsonable_encoder(report))


@router.get("/engagements/{engagement_id}/analytics")
def get_analytics(
    engagement_id: int,
    request: Request,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user)
    _entity(db, engagement, current_user)
    return _open_report(db, engagement, functools.partial(cached_json, request))


_TB_FINDING = {
    "differs": ("error", "{name}: the client's trial balance shows {client_closing}, the books show {books_closing} (difference {difference})."),
    "missing_in_client_tb": ("warning", "{name}: the books show a closing balance of {books_closing} but the client's trial balance does not list the ledger."),
    "missing_in_books": ("warning", "{name}: the client's trial balance shows {client_closing} but the books have no closing balance for the ledger."),
}


def _tb_findings(report: dict[str, Any], filename: str, sha: str) -> list[dict[str, Any]]:
    findings = []
    for line in report["lines"]:
        if line["status"] not in _TB_FINDING:
            continue
        severity, template = _TB_FINDING[line["status"]]
        findings.append({
            "rule_name": "client_tb_agreement",
            "rule_id": TB_AGREEMENT,
            "severity": severity,
            "ledger_account_id": line["ledger_account_id"],
            "message": template.format(**{k: f"{v:,.2f}" if isinstance(v, Decimal) else v for k, v in line.items()}),
            "explanation": "The client's closing trial balance should agree, ledger by ledger, with the balances built from the books imported here.",
            "suggested_action": "Trace the difference to unposted or later vouchers, a renamed or merged ledger, or an export taken on a different date.",
            "source_reference": {"kind": "client_trial_balance", "filename": filename, "sha256": sha, "row_number": line["row_number"]},
        })
    return findings


@router.post("/engagements/{engagement_id}/analytics/client-trial-balance", dependencies=[Depends(limit_heavy)])
def compare_client_trial_balance(
    engagement_id: int,
    file: UploadFile = File(...),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Agree the client's closing trial balance (Excel) to the books, ledger by ledger; each difference is a finding."""
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    if not (file.filename or "").lower().endswith(".xlsx"):
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Upload the trial balance as an .xlsx file.")
    try:
        contents = read_upload_limited(file, MAX_UPLOAD_BYTES)
        rows, layout = read_trial_balance_xlsx(contents)
    except UploadTooLargeError as error:
        raise HTTPException(status_code=status.HTTP_413_CONTENT_TOO_LARGE, detail=public_detail(error)) from error
    except TrialBalanceFormatError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    if not layout["has_closing"]:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="The trial balance has no closing balance column.")
    _resolution, _active_ids, snapshots = _active_snapshots(db, engagement)
    if not snapshots:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Import the books for this period first: there are no closing balances to compare against.")
    accounts = db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id)).all()
    try:
        report = compare_to_books(rows, accounts, {s.ledger_account_id: s.closing_balance for s in snapshots})
    except TrialBalanceFormatError as error:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)) from error
    sha = hashlib.sha256(contents).hexdigest()
    findings = _tb_findings(report, file.filename or "trial-balance.xlsx", sha)
    # This comparison replaces the last one: differences no longer there go, unless someone worked on them.
    db.execute(
        delete(AuditException).where(
            AuditException.engagement_id == engagement.id,
            AuditException.rule_id == TB_AGREEMENT,
            AuditException.fingerprint.not_in([_finding_fingerprint(finding) for finding in findings]),
            ~worked_on_finding(),
        ).execution_options(synchronize_session=False)
    )
    _persist_findings(db, engagement, {"tb_agreement_findings": findings})
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="analytics.client_tb_compared", object_type="engagement", object_id=engagement.id, metadata={"filename": file.filename, "sha256": sha, "counts": report["counts"]})
    db.commit()
    return {**report, "filename": file.filename, "layout": layout, "finding_count": len(findings)}


@router.get("/engagements/{engagement_id}/analytics/schedule-iii")
def get_schedule_iii(engagement_id: int, request: Request, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return get_analytics(engagement_id, request, current_user, db)


@router.get("/engagements/{engagement_id}/analytics/rollforward")
def get_rollforward(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return {"rows": _report(db, get_engagement(db, engagement_id, current_user))["rollforward"]}


@router.get("/engagements/{engagement_id}/analytics/lead-schedule")
def get_lead_schedule(
    engagement_id: int,
    statement: Literal["balance_sheet", "profit_loss"] = Query("balance_sheet"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = _report(db, get_engagement(db, engagement_id, current_user))
    report_key = "profit_and_loss" if statement == "profit_loss" else "balance_sheet"
    return {"statement": statement, "rows": report[report_key]}


@router.get("/engagements/{engagement_id}/analytics/ageing")
def get_ageing(
    engagement_id: int,
    kind: Literal["receivables", "payables"] = Query("receivables"),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    report = _report(db, get_engagement(db, engagement_id, current_user))
    return report[f"{kind}_ageing"]


@router.get("/engagements/{engagement_id}/analytics/mapping-exceptions")
def get_mapping_exceptions(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    report = _report(db, get_engagement(db, engagement_id, current_user))
    return report["mapping_exceptions"]


@router.get("/engagements/{engagement_id}/analytics/variance-findings")
def get_variance_findings(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    report = _report(db, get_engagement(db, engagement_id, current_user))
    return report["variance_findings"]


def _resolve_line_item(db: Session, engagement: Engagement, line_item: str | None) -> tuple[str | None, str | None]:
    """(line code, statement) for a head, once the entity's constitution has chosen a statement format.

    With a format, a head must be one of its line labels; free text is how mappings
    used to split from the Financial statements screen. Without one there is nothing to match.
    """
    if not line_item or not line_item.strip():
        return None, None
    try:
        pack = formatpack.pack_for(db.scalar(select(Entity.constitution).where(Entity.id == engagement.entity_id)))
    except formatpack.FormatPackError:
        return None, None
    for code, item in pack.line_items.items():
        if item["label"] == line_item.strip():
            return code, item["statement"]
    raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=f"'{line_item.strip()}' is not a line item of {pack.title}. Choose the head on the Financial statements mapping tab.")


@router.get("/engagements/{engagement_id}/analytics/mappings", response_model=list[AccountMappingResponse])
def list_mappings(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = get_engagement(db, engagement_id, current_user)
    year = _financial_year(engagement)
    return db.scalars(
        select(AccountMapping).where(
            AccountMapping.entity_id == engagement.entity_id,
            or_(AccountMapping.engagement_id == engagement.id, AccountMapping.engagement_id.is_(None)),
            or_(AccountMapping.financial_year == year, AccountMapping.financial_year.is_(None)),
        ).order_by(AccountMapping.id)
    ).all()


@router.post("/engagements/{engagement_id}/analytics/mappings", response_model=AccountMappingResponse, status_code=status.HTTP_201_CREATED)
def save_mapping(
    engagement_id: int,
    payload: AccountMappingInput,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.id == payload.ledger_account_id, LedgerAccount.entity_id == engagement.entity_id))
    if account is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Ledger account not found")
    year = _financial_year(engagement)
    line_code, statement = _resolve_line_item(db, engagement, payload.line_item)
    mapping = db.scalar(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.ledger_account_id == account.id,
        AccountMapping.engagement_id == engagement.id,
        AccountMapping.financial_year == year,
    ))
    if mapping is None:
        mapping = AccountMapping(entity_id=engagement.entity_id, ledger_account_id=account.id, engagement_id=engagement.id, financial_year=year)
        db.add(mapping)
    for key, value in payload.model_dump().items():
        setattr(mapping, key, value)
    mapping.line_code = line_code
    if line_code:
        mapping.line_item, mapping.statement_section = payload.line_item.strip(), statement
    mapping.reviewed_by_user_id = current_user.id if payload.review_state.upper() in {"APPROVED", "REJECTED"} else None
    db.flush()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="analytics.mapping_saved", object_type="account_mapping", object_id=mapping.id, metadata={"review_state": mapping.review_state})
    db.commit()
    db.refresh(mapping)
    return mapping


@router.patch("/engagements/{engagement_id}/analytics/mappings/{mapping_id}", response_model=AccountMappingResponse)
def patch_mapping(
    engagement_id: int,
    mapping_id: int,
    payload: AccountMappingPatch,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user)
    require_mutable_engagement(engagement)
    require_role(current_user, "admin", "partner", "manager", "preparer")
    mapping = db.scalar(select(AccountMapping).where(AccountMapping.id == mapping_id, AccountMapping.entity_id == engagement.entity_id, AccountMapping.engagement_id == engagement.id))
    if mapping is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Account mapping not found")
    line_code, statement = _resolve_line_item(db, engagement, payload.line_item) if "line_item" in payload.model_fields_set else (None, None)
    for key, value in payload.model_dump(exclude_unset=True).items():
        setattr(mapping, key, value)
    if "line_item" in payload.model_fields_set:
        mapping.line_code = line_code
        if line_code:
            mapping.line_item, mapping.statement_section = payload.line_item.strip(), statement
    if "review_state" in payload.model_fields_set and payload.review_state and payload.review_state.upper() in {"APPROVED", "REJECTED"}:
        mapping.reviewed_by_user_id = current_user.id
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="analytics.mapping_updated", object_type="account_mapping", object_id=mapping.id, metadata={"fields": sorted(payload.model_fields_set)})
    db.commit()
    db.refresh(mapping)
    return mapping
