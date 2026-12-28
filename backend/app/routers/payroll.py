"""Engagement-scoped PF and ESI compliance API: upload the payroll register (shared by both schemes), then each
scheme's returns (ECR or ESIC contribution file) and challans, and run that scheme's engine.

Mirrors app/routers/tds.py: uploads are idempotent on content hash and kept as evidence, runs are idempotent
on an input fingerprint and record the rule pack hash, and every change is in the activity log.
"""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import case, extract, func, select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.next_steps import request_documents
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.clock import utcnow
from app.db.models import AuditException, JournalEntry, JournalLine, LedgerAccount, User
from app.db.session import get_db
from app.errors import public_detail
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.ingestion.source_common import AdapterValidationError
from app.payroll import rulepack, schedule
from app.payroll.engine import OWNERS, compute, compute_esi
from app.payroll.models import PayrollException, PayrollLedgerMapping, PayrollRun, PayrollSource
from app.payroll.ledgers import payroll_role
from app.payroll.parsers import ACCOUNTS, parse_challans, parse_ecr, parse_ecr_pdf, parse_esi_history_pdf, parse_esi_return, parse_month, parse_register
from app.payroll.pdf import is_pdf
from app.routers.analytics import _active_snapshots
from app.routers.reconciliations import WRITE_ROLES, _engagement
from app.routers.tds import MAX_FILES_PER_UPLOAD, _digest, _jsonable

router = APIRouter(tags=["payroll"])
Scheme = Literal["pf", "esi"]
SCHEMES = {
    "pf": {"name": "PF", "return": "ECR", "parse_return": parse_ecr, "parse_return_pdf": parse_ecr_pdf, "compute": compute},
    "esi": {"name": "ESI", "return": "ESI contribution file", "parse_return": parse_esi_return, "parse_return_pdf": parse_esi_history_pdf, "compute": compute_esi},
}
REGISTER = "payroll"  # scheme stored on register sources: one register serves PF and ESI
CHECKS_VERSION = 2  # part of the run fingerprint: raise it when the engine's checks change, so a re-run on the same files applies them
BASE = "/engagements/{engagement_id}/payroll"
PREFIX = BASE + "/{scheme}"
AMOUNTS = {
    "register": ("gross", "basic_da", "employee_pf", "employee_esi"),
    "return": ("gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share", "ncp_days", "refund", "wages", "ip_contribution"),
    "challan": ("total", "employee_share", "penal", *ACCOUNTS),
}


def _pack(engagement: Engagement, scheme: str) -> rulepack.RulePack:
    name = SCHEMES[scheme]["name"]
    if engagement.period_start is None:
        raise HTTPException(status_code=422, detail=f"Engagement needs a period start to choose a {name} rule pack")
    try:
        pack = rulepack.pack_for_date(engagement.period_start, scheme)
    except rulepack.RulePackError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    if engagement.period_end is not None and engagement.period_end > pack.effective_to:
        raise HTTPException(status_code=422, detail=f"Engagement period runs past {pack.effective_to.isoformat()}, the end of {name} rule pack {pack.version}; {name} runs must stay within one financial year")
    return pack


def _sources(db: Session, engagement: Engagement, scheme: str, kind: str | None = None) -> list[PayrollSource]:
    query = select(PayrollSource).where(PayrollSource.engagement_id == engagement.id, PayrollSource.scheme == scheme)
    if kind:
        query = query.where(PayrollSource.kind == kind)
    return db.scalars(query.order_by(PayrollSource.id)).all()


def _source_payload(row: PayrollSource) -> dict[str, Any]:
    return {"id": row.id, "scheme": row.scheme, "kind": row.kind, "original_filename": row.original_filename, "content_sha256": row.content_sha256, "row_count": row.row_count, "rows": row.rows, "meta": row.meta or {}, "created_at": row.created_at}


def _store(db: Session, engagement: Engagement, user: User, response: Response, *, scheme: str, kind: str, files: list[UploadFile], parse, key) -> list[dict[str, Any]]:
    """All files stored or none; idempotent on content hash; rejects rows (by `key`) already loaded from another file. `parse` gives (meta, rows)."""
    require_role(user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(status_code=413, detail=f"Upload at most {MAX_FILES_PER_UPLOAD} files at a time.")
    stored = _sources(db, engagement, scheme, kind)
    loaded = {key(source.meta or {}, row): source.original_filename for source in stored for row in source.rows}
    results, new, seen, total = [], [], set(), 0
    for file in files:
        name = file.filename or kind
        try:
            content = read_upload_limited(file, MAX_UPLOAD_BYTES - total)
        except ValueError as exc:
            raise HTTPException(status_code=413, detail=f"{name}: the files together exceed {MAX_UPLOAD_BYTES // (1024 * 1024)} MiB.") from exc
        total += len(content)
        sha = hashlib.sha256(content).hexdigest()
        if sha in seen:
            continue
        seen.add(sha)
        try:
            meta, rows = parse(content, name)
        except AdapterValidationError as exc:
            raise HTTPException(status_code=422, detail=f"{name}: {public_detail(exc)}") from exc
        # An ECR text file names no month, so the same bytes can be two months' return when salaries did not change.
        existing = next((source for source in stored if source.content_sha256 == sha and (source.meta or {}) == meta), None)
        if existing is not None:
            results.append(existing)
            continue
        rows = _jsonable(rows)
        keys = [key(meta, row) for row in rows]
        clash = next((k for k in keys if k in loaded), None)
        if clash is not None:
            raise HTTPException(status_code=409, detail=f"{name}: {' '.join(clash)} is already loaded from {loaded[clash]}. Delete that file first.")
        loaded.update(dict.fromkeys(keys, name))
        source = PayrollSource(organization_id=user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, scheme=scheme, kind=kind,
                               original_filename=name, wage_month=meta.get("wage_month", ""), content_sha256=sha, row_count=len(rows), rows=rows, meta=meta, raw_evidence=content, uploaded_by_user_id=user.id)
        new.append(source)
        results.append(source)
    db.add_all(new)
    db.flush()
    action = "payroll.register.uploaded" if scheme == REGISTER else f"payroll.{scheme}.{kind}.uploaded"
    for source in new:
        append_activity(db, actor_id=user.id, organization_id=user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=action,
                        object_type="payroll_source", object_id=source.id, metadata={"rows": source.row_count, "sha256": source.content_sha256, **source.meta})
    db.commit()
    if not new:
        response.status_code = status.HTTP_200_OK
    return [_source_payload(source) for source in results]


def _ledgers(db: Session, engagement: Engagement) -> list[dict[str, Any]]:
    """Ledgers that carry the payroll by name (payables, employer expense, salaries), plus any the user mapped, with the effective role."""
    mappings = {row.ledger_account_id: row for row in db.scalars(select(PayrollLedgerMapping).where(PayrollLedgerMapping.entity_id == engagement.entity_id))}
    result = []
    for account in db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.id)):
        mapping = mappings.get(account.id)
        named = payroll_role(account)
        if mapping is None and named is None:
            continue
        result.append({"ledger_account_id": account.id, "name": account.name, "group_name": account.group_name,
                       "role": mapping.role if mapping else named, "mapping_source": "user" if mapping else "name", "mapping_rationale": mapping.rationale if mapping else None})
    return result


def _books(db: Session, engagement: Engagement, scheme: str, payments: list[dict[str, Any]]) -> dict[str, Any] | None:
    """The scheme's payroll as the imported books show it, in the shape app/payroll/engine.py _books takes: by month from
    vouchers, or for the period from a trial balance. None when no books are imported; no ledgers when they have no payable ledger."""
    by_role: dict[str, dict[int, str]] = defaultdict(dict)
    for row in _ledgers(db, engagement):
        by_role[row["role"]][row["ledger_account_id"]] = row["name"]
    payable, expense, salary = by_role[f"{scheme}_payable"], by_role[f"{scheme}_expense"], by_role["salary"]
    _, active_ids, snapshots = _active_snapshots(db, engagement)
    if not payable and not active_ids:
        return None
    in_books = [JournalEntry.entity_id == engagement.entity_id, JournalEntry.import_batch_id.in_(active_ids)]
    if engagement.period_start is not None:
        in_books.append(JournalEntry.posting_date >= engagement.period_start)
    if engagement.period_end is not None:
        in_books.append(JournalEntry.posting_date <= engagement.period_end)
    has_vouchers = db.scalar(select(JournalEntry.id).where(*in_books).limit(1)) is not None

    def add(amounts: dict[str, Decimal], ledger_id: int, debits: Any, credits: Any) -> None:
        debits, credits = (Decimal(str(value or 0)).quantize(Decimal("0.01")) for value in (debits, credits))
        if ledger_id in payable:
            amounts["debits"] += debits
            amounts["credits"] += credits
        else:
            amounts["expense" if ledger_id in expense else "salary"] += debits - credits

    def empty() -> dict[str, Decimal]:
        return dict.fromkeys(("credits", "debits", "expense", "salary"), Decimal("0"))

    months: dict[str, dict[str, Decimal]] = defaultdict(empty)
    wanted = [*payable, *expense, *salary]
    if has_vouchers:
        year, month = extract("year", JournalEntry.posting_date), extract("month", JournalEntry.posting_date)
        debits, credits = (func.sum(case((JournalLine.amount * sign > 0, JournalLine.amount * sign), else_=0)) for sign in (1, -1))
        for ledger_id, y, m, dr, cr in db.execute(select(JournalLine.ledger_account_id, year, month, debits, credits).join(JournalEntry, JournalLine.journal_entry_id == JournalEntry.id)
                                                  .where(*in_books, JournalLine.ledger_account_id.in_(wanted)).group_by(JournalLine.ledger_account_id, year, month)):
            add(months[f"{int(y):04d}-{int(m):02d}"], ledger_id, dr, cr)
    totals = empty()
    for row in snapshots:
        if row.ledger_account_id in wanted:
            add(totals, row.ledger_account_id, row.total_debits, row.total_credits)

    def balance(field: str) -> Decimal | None:
        found = [getattr(row, field) for row in snapshots if row.ledger_account_id in payable]
        return -sum(map(Decimal, found), Decimal("0")) if found and None not in found else None

    return {
        "ledgers": sorted(payable.values()), "expense_ledgers": sorted(expense.values()), "salary_ledgers": sorted(salary.values()),
        "basis": "vouchers" if has_vouchers else "trial_balance", "months": dict(months),
        # A trial balance without Debit and Credit columns is stored as a net movement on one side, which is no turnover.
        "totals": totals if totals["debits"] and totals["credits"] else None,
        "opening_payable": balance("opening_balance"), "closing_payable": balance("closing_balance"), "payments": payments,
    }


@router.get("/payroll/rule-packs")
def list_rule_packs(current_user: User = Depends(get_current_user)):
    return [pack.describe() for pack in rulepack.all_packs()]


@router.get(BASE + "/ledgers")
def list_ledgers(engagement_id: int, search: str = Query("", max_length=200), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Ledgers the payroll is built from and tied out to: found by name and group, or mapped by a user.
    With `search`, the first 50 other ledgers whose name contains it, so that one the names miss can be mapped."""
    engagement = _engagement(db, engagement_id, current_user)
    listed = _ledgers(db, engagement)
    if not search.strip():
        return listed
    others = select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id, LedgerAccount.name.icontains(search.strip(), autoescape=True),
                                         LedgerAccount.id.not_in([row["ledger_account_id"] for row in listed])).order_by(LedgerAccount.name, LedgerAccount.id).limit(50)
    return [{"ledger_account_id": account.id, "name": account.name, "group_name": account.group_name, "role": "none", "mapping_source": None, "mapping_rationale": None} for account in db.scalars(others)]


class LedgerMappingInput(BaseModel):
    ledger_account_id: int
    role: Literal["pf_payable", "esi_payable", "pf_expense", "esi_expense", "salary", "none"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.put(BASE + "/ledger-mappings")
def put_ledger_mapping(engagement_id: int, payload: LedgerMappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.id == payload.ledger_account_id, LedgerAccount.entity_id == engagement.entity_id))
    if account is None:
        raise HTTPException(status_code=404, detail="Ledger not found")
    row = db.scalar(select(PayrollLedgerMapping).where(PayrollLedgerMapping.entity_id == engagement.entity_id, PayrollLedgerMapping.ledger_account_id == account.id))
    before = row.role if row else None
    if row is None:
        row = PayrollLedgerMapping(organization_id=current_user.organization_id, entity_id=engagement.entity_id, ledger_account_id=account.id, role=payload.role, rationale=payload.rationale)
        db.add(row)
    row.role, row.rationale, row.confirmed_by_user_id, row.confirmed_at = payload.role, payload.rationale, current_user.id, utcnow()
    db.flush()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="payroll.ledger_mapping.confirmed",
                    object_type="ledger_account", object_id=account.id, metadata={"before": before, "after": payload.role, "rationale": payload.rationale})
    db.commit()
    return {"ledger_account_id": account.id, "role": row.role, "rationale": row.rationale}


@router.post(BASE + "/register", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_register(engagement_id: int, response: Response, files: list[UploadFile] = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Payroll register (CSV, XLSX or a PDF table), one row per employee per wage month, used by PF and ESI; several files (e.g. one per month) at once."""
    engagement = _engagement(db, engagement_id, current_user)
    return _store(db, engagement, current_user, response, scheme=REGISTER, kind="register", files=files, parse=lambda content, name: ({}, parse_register(content, name)),
                  key=lambda _meta, row: ("employee", row["employee_id"], "for", row["month"]))


@router.post(PREFIX + "/returns", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_return(engagement_id: int, scheme: Scheme, response: Response, file: UploadFile = File(...), wage_month: str | None = Form(None), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """One month's return. The portal PDF (ECR return statement, ESIC contribution history or monthly contribution report) names its wage month;
    an ECR 2.0 text file or an ESIC contribution file does not, so wage_month is required with those."""
    engagement = _engagement(db, engagement_id, current_user)
    try:
        month = parse_month(wage_month) if wage_month else None
    except AdapterValidationError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc

    def parse(content: bytes, name: str) -> tuple[dict[str, Any], list[dict[str, Any]]]:
        if is_pdf(content):
            printed, rows = SCHEMES[scheme]["parse_return_pdf"](content)
            if month not in (None, printed):
                raise AdapterValidationError(f"This {SCHEMES[scheme]['return']} is for {printed}, not {month}.")
            return {"wage_month": printed}, rows
        if month is None:
            raise AdapterValidationError("Set the wage month: this file does not name it.")
        return {"wage_month": month}, SCHEMES[scheme]["parse_return"](content, name)

    return _store(db, engagement, current_user, response, scheme=scheme, kind="return", files=[file], parse=parse,
                  key=lambda meta, _row: (f"the {SCHEMES[scheme]['return']}", "for", meta["wage_month"]))


@router.post(PREFIX + "/challans", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_challans(engagement_id: int, scheme: Scheme, response: Response, files: list[UploadFile] = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Challan listings (CSV, XLSX or a PDF table: wage month, TRRN or challan number, payment date, total, employee share),
    or challan PDFs from the portal. A provisional PF challan is kept next to the payment receipt with the same TRRN."""
    engagement = _engagement(db, engagement_id, current_user)
    return _store(db, engagement, current_user, response, scheme=scheme, kind="challan", files=files,
                  parse=lambda content, name: ({}, parse_challans(content, name, scheme)),
                  key=lambda _meta, row: ("challan" if row["paid_on"] else "provisional challan", row["trrn"]))


@router.get(PREFIX + "/sources")
def list_sources(engagement_id: int, scheme: Scheme, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The shared payroll register plus this scheme's returns and challans."""
    engagement = _engagement(db, engagement_id, current_user)
    return [_source_payload(row) for row in _sources(db, engagement, REGISTER) + _sources(db, engagement, scheme)]


@router.delete(PREFIX + "/sources/{source_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_source(engagement_id: int, scheme: Scheme, source_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Remove a wrongly uploaded file (this scheme's, or the shared register); earlier runs keep their stored results."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    source = db.scalar(select(PayrollSource).where(PayrollSource.id == source_id, PayrollSource.engagement_id == engagement.id, PayrollSource.scheme.in_((scheme, REGISTER))))
    if source is None:
        raise HTTPException(status_code=404, detail="File not found")
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=f"payroll.{scheme}.source.deleted",
                    object_type="payroll_source", object_id=source.id, metadata={"scheme": source.scheme, "kind": source.kind, "filename": source.original_filename, "rows": source.row_count, "sha256": source.content_sha256})
    db.delete(source)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _typed(kind: str, row: dict[str, Any]) -> dict[str, Any]:
    typed = {**row, **{name: Decimal(row[name]) for name in AMOUNTS[kind] if row.get(name) is not None}}
    if kind == "challan" and row["paid_on"]:
        typed["paid_on"] = date.fromisoformat(row["paid_on"])
    return typed


def _exception_payload(row: PayrollException) -> dict[str, Any]:
    return {
        "id": row.id, "run_id": row.run_id, "code": row.code, "owner": row.owner, "employee_id": row.employee_id, "employee_name": row.employee_name,
        "uan": row.uan, "period": row.period, "amount": _jsonable(row.amount), "interest": _jsonable(row.interest), "damages": _jsonable(row.damages),
        "explanation": row.explanation, "lineage": row.lineage, "state": row.state, "rationale": row.rationale, "updated_at": row.updated_at,
    }


def _run_payload(row: PayrollRun, *, with_details: bool = True) -> dict[str, Any]:
    payload = {
        "id": row.id, "engagement_id": row.engagement_id, "scheme": row.scheme,
        "pack": {"id": row.pack_id, "version": row.pack_version, "sha256": row.pack_sha256, "signed_off": row.pack_signed_off},
        "config": row.config, "input_fingerprint": row.input_fingerprint, "result_fingerprint": row.result_fingerprint, "summary": row.summary, "created_at": row.created_at,
    }
    open_codes = {item.code for item in row.exceptions if item.state == "open"}
    gates = [
        {**gate, "status": "passed" if gate["passed"] else ("waived" if gate.get("waivable") and not set(gate["codes"]) & open_codes else "failed")}
        for gate in row.summary.get("gates", ())
    ]
    payload["gates"] = gates
    payload["reconciled"] = bool(gates) and all(gate["status"] != "failed" for gate in gates)
    if with_details:
        payload["liabilities"] = row.liabilities
        payload["disallowances"] = row.disallowances
        payload["exceptions"] = [_exception_payload(item) for item in row.exceptions]
    return payload


class RunInput(BaseModel):
    as_of: date | None = None


@router.post(PREFIX + "/runs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def create_run(engagement_id: int, scheme: Scheme, payload: RunInput, response: Response, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    pack = _pack(engagement, scheme)
    name = SCHEMES[scheme]["name"]
    as_of = payload.as_of or engagement.period_end
    if as_of is None:
        raise HTTPException(status_code=422, detail="Provide as_of or set the engagement period end")
    start, end = engagement.period_start, engagement.period_end or pack.effective_to

    def in_period(month: str) -> bool:
        return start <= rulepack.month_end(month) <= end

    register = [_typed("register", row) for source in _sources(db, engagement, REGISTER, "register") for row in source.rows if in_period(row["month"])]
    returns = {source.meta["wage_month"]: [_typed("return", row) for row in source.rows] for source in _sources(db, engagement, scheme, "return") if in_period(source.meta["wage_month"])}
    loaded = [_typed("challan", row) for source in _sources(db, engagement, scheme, "challan") for row in source.rows]
    challans = [row for row in loaded if in_period(row["month"])]
    books = _books(db, engagement, scheme, [row for row in loaded if row["paid_on"] and start <= row["paid_on"] <= end])
    if books:
        first = start.year * 12 + start.month - 1
        books["period_months"] = [f"{n // 12:04d}-{n % 12 + 1:02d}" for n in range(first, end.year * 12 + end.month) if in_period(f"{n // 12:04d}-{n % 12 + 1:02d}")]
    # Salaries alone are not enough: with an empty payable ledger every check would pass with nothing tested.
    in_payable = books and (books["closing_payable"] or any(row["credits"] or row["debits"] for row in (*books["months"].values(), books["totals"] or {"credits": 0, "debits": 0})))
    if not register and not returns and not in_payable:
        raise HTTPException(status_code=422, detail=f"Upload the payroll register or the {SCHEMES[scheme]['return']}, or import books with a {name} payable ledger, before running {name}")
    config = {"as_of": as_of.isoformat(), "period_start": start.isoformat(), "period_end": end.isoformat()}
    fingerprint = _digest({"checks": CHECKS_VERSION, "pack": pack.sha256, "config": config, "register": register, "returns": returns, "challans": challans, "books": _jsonable(books)})
    existing = db.scalar(select(PayrollRun).where(PayrollRun.engagement_id == engagement.id, PayrollRun.scheme == scheme, PayrollRun.input_fingerprint == fingerprint))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _run_payload(existing)
    result = SCHEMES[scheme]["compute"](pack, register, returns, challans, as_of=as_of, books=books, period_end=end)
    run = PayrollRun(
        organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, scheme=scheme,
        pack_id=pack.pack, pack_version=pack.version, pack_sha256=pack.sha256, pack_signed_off=pack.signed_off,
        config=config, input_fingerprint=fingerprint, result_fingerprint=_digest(result), summary=_jsonable(result["summary"]),
        liabilities=_jsonable(result["liabilities"]), disallowances=_jsonable(result["disallowances"]), created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()
    for item in result["exceptions"]:
        db.add(PayrollException(run_id=run.id, organization_id=run.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, **item))
    request_documents(db, engagement, current_user, _mirror_findings(db, engagement, scheme, pack, result["exceptions"], as_of))
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=f"payroll.{scheme}.run.created",
                    object_type="payroll_run", object_id=run.id, metadata={"pack": f"{pack.pack} {pack.version}", "pack_sha256": pack.sha256, "input_fingerprint": fingerprint, "exceptions": len(result["exceptions"])})
    db.commit()
    db.refresh(run)
    return _run_payload(run)


FINDING_CODES = set(OWNERS)
ERROR_CODES = {"NOT_ENROLLED", "UNDER_DEDUCTED", "WAGE_50PCT_ADDBACK", "NOT_DEPOSITED"}


def _mirror_findings(db: Session, engagement: Engagement, scheme: str, pack: rulepack.RulePack, exceptions: list[dict[str, Any]], as_of: date) -> list[AuditException]:
    """One finding per default, like TDS; a re-run with the same default keeps the existing finding and its review state. Returns the new findings."""
    start, end = engagement.period_start or as_of, engagement.period_end or as_of
    added = []
    for item in exceptions:
        if item["code"] not in FINDING_CODES:
            continue
        who = item.get("employee_id") or item.get("uan") or ""
        fingerprint = hashlib.sha256(f"payroll|{scheme}|{item['code']}|{who}|{item.get('period') or ''}".encode()).hexdigest()
        if db.scalar(select(AuditException.id).where(AuditException.engagement_id == engagement.id, AuditException.fingerprint == fingerprint)) is not None:
            continue
        added.append(AuditException(
            fingerprint=fingerprint, rule_version=f"payroll-{scheme}-v1", engagement_id=engagement.id, entity_id=engagement.entity_id,
            period_start=start, period_end=end, rule_name=f"{scheme}_{item['code'].lower()}", rule_id=f"{scheme.upper()}-{item['code']}",
            severity="error" if item["code"] in ERROR_CODES else "warning", message=item["explanation"][:1000], status="open",
            professional_reference=f"Code on Social Security 2020; {pack.share_test['form']}",
            journal_refs=[], source_reference={"payroll_code": item["code"], "scheme": scheme, "challans": item["lineage"]["trrns"]},
        ))
        db.add(added[-1])
    return added


def _run_or_404(db: Session, engagement: Engagement, scheme: str, run_id: int) -> PayrollRun:
    row = db.scalar(select(PayrollRun).where(PayrollRun.id == run_id, PayrollRun.engagement_id == engagement.id, PayrollRun.scheme == scheme))
    if row is None:
        raise HTTPException(status_code=404, detail=f"{SCHEMES[scheme]['name']} run not found")
    return row


def tax_schedule(db: Session, engagement: Engagement) -> dict[str, Any] | None:
    """Clause 20(b)/26 or Form 26 27(b)/32(a) from the latest PF and ESI runs; None before any run. Raises RulePackError if a run's pack is gone."""
    runs = {}
    for scheme in SCHEMES:
        row = db.scalar(select(PayrollRun).where(PayrollRun.engagement_id == engagement.id, PayrollRun.scheme == scheme).order_by(PayrollRun.id.desc()))
        if row is not None:
            runs[scheme] = row
    if not runs:
        return None
    packs = {scheme: rulepack.pack_by_version(row.pack_id, row.pack_version) for scheme, row in runs.items()}
    return {**schedule.build({scheme: _run_payload(row) for scheme, row in runs.items()}, packs), "runs": {scheme: row.id for scheme, row in runs.items()}}


@router.get(BASE + "/tax-schedule", dependencies=[Depends(limit_heavy)])
def get_tax_schedule(engagement_id: int, format: Literal["json", "xlsx"] = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Tax-audit schedule for PF and ESI from the latest run of each."""
    engagement = _engagement(db, engagement_id, current_user)
    try:
        built = tax_schedule(db, engagement)
    except rulepack.RulePackError as exc:
        raise HTTPException(status_code=409, detail=f"{public_detail(exc)}; run PF and ESI again") from exc
    if built is None:
        raise HTTPException(status_code=404, detail="Run PF or ESI first")
    if format == "xlsx":
        return Response(schedule.to_xlsx(built), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                        headers={"Content-Disposition": f'attachment; filename="payroll-tax-schedule-{engagement.id}.xlsx"'})
    return _jsonable(built)


@router.get(PREFIX + "/runs")
def list_runs(engagement_id: int, scheme: Scheme, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(PayrollRun).where(PayrollRun.engagement_id == engagement.id, PayrollRun.scheme == scheme).order_by(PayrollRun.id.desc())).all()
    return [_run_payload(row, with_details=False) for row in rows]


@router.get(PREFIX + "/runs/{run_id}")
def get_run(engagement_id: int, scheme: Scheme, run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _run_payload(_run_or_404(db, _engagement(db, engagement_id, current_user), scheme, run_id))


class ExceptionUpdate(BaseModel):
    state: Literal["open", "reviewed", "resolved", "accepted"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.patch(PREFIX + "/exceptions/{exception_id}")
def update_exception(engagement_id: int, scheme: Scheme, exception_id: int, payload: ExceptionUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = db.scalar(select(PayrollException).join(PayrollRun).where(PayrollException.id == exception_id, PayrollException.engagement_id == engagement.id, PayrollRun.scheme == scheme))
    if row is None:
        raise HTTPException(status_code=404, detail=f"{SCHEMES[scheme]['name']} exception not found")
    before = row.state
    row.state, row.rationale, row.updated_by_user_id, row.updated_at = payload.state, payload.rationale, current_user.id, utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=f"payroll.{scheme}.exception.dispositioned",
                    object_type="payroll_exception", object_id=row.id, metadata={"code": row.code, "before": before, "after": payload.state, "rationale": payload.rationale})
    db.commit()
    return _exception_payload(row)
