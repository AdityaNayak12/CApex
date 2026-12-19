"""Engagement-scoped PF and ESI compliance API: upload the payroll register (shared by both schemes), then each
scheme's returns (ECR or ESIC contribution file) and challans, and run that scheme's engine.

Mirrors app/routers/tds.py: uploads are idempotent on content hash and kept as evidence, runs are idempotent
on an input fingerprint and record the rule pack hash, and every change is in the activity log.
"""

from __future__ import annotations

import hashlib
import re
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.next_steps import request_documents
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.clock import utcnow
from app.db.models import AuditException, LedgerAccount, User
from app.db.session import get_db
from app.errors import public_detail
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.ingestion.source_common import AdapterValidationError
from app.payroll import rulepack, schedule
from app.payroll.engine import OWNERS, compute, compute_esi
from app.payroll.models import PayrollException, PayrollLedgerMapping, PayrollRun, PayrollSource
from app.payroll.parsers import parse_challans, parse_ecr, parse_esi_return, parse_month, parse_register
from app.routers.analytics import _dataset_for_engagement, one_heavy_build_at_a_time
from app.routers.reconciliations import WRITE_ROLES, _engagement
from app.rules.account_groups import account_in_group
from app.routers.tds import MAX_FILES_PER_UPLOAD, _digest, _jsonable

router = APIRouter(tags=["payroll"])
Scheme = Literal["pf", "esi"]
SCHEMES = {
    "pf": {"name": "PF", "return": "ECR", "parse_return": parse_ecr, "compute": compute},
    "esi": {"name": "ESI", "return": "ESI contribution file", "parse_return": parse_esi_return, "compute": compute_esi},
}
REGISTER = "payroll"  # scheme stored on register sources: one register serves PF and ESI
BASE = "/engagements/{engagement_id}/payroll"
PREFIX = BASE + "/{scheme}"
LIABILITY_GROUPS = ("Current Liabilities", "Duties & Taxes", "Provisions")
PAYABLE_NAMES = {
    "pf_payable": re.compile(r"\b(e?pf|provident)\b", re.IGNORECASE),
    "esi_payable": re.compile(r"\b(esic?|e\.s\.i\.?|employees'? state insurance)\b", re.IGNORECASE),
}
AMOUNTS = {
    "register": ("gross", "basic_da", "employee_pf", "employee_esi"),
    "return": ("gross_wages", "epf_wages", "eps_wages", "edli_wages", "ee_share", "eps_share", "er_share", "ncp_days", "refund", "wages"),
    "challan": ("total", "employee_share"),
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


def _store(db: Session, engagement: Engagement, user: User, response: Response, *, scheme: str, kind: str, files: list[UploadFile], parse, key, meta: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    """All files stored or none; idempotent on content hash; rejects rows (by `key`) already loaded from another file."""
    require_role(user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    if len(files) > MAX_FILES_PER_UPLOAD:
        raise HTTPException(status_code=413, detail=f"Upload at most {MAX_FILES_PER_UPLOAD} files at a time.")
    meta = meta or {}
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
        existing = next((source for source in stored if source.content_sha256 == sha), None)
        if existing is not None:
            if (existing.meta or {}) != meta:
                raise HTTPException(status_code=409, detail=f"{name}: the same file is already loaded as {existing.original_filename} for another wage month. Delete it first to load it again.")
            results.append(existing)
            continue
        try:
            rows = _jsonable(parse(content, name))
        except AdapterValidationError as exc:
            raise HTTPException(status_code=422, detail=f"{name}: {public_detail(exc)}") from exc
        keys = [key(meta, row) for row in rows]
        clash = next((k for k in keys if k in loaded), None)
        if clash is not None:
            raise HTTPException(status_code=409, detail=f"{name}: {' '.join(clash)} is already loaded from {loaded[clash]}. Delete that file first.")
        loaded.update(dict.fromkeys(keys, name))
        source = PayrollSource(organization_id=user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, scheme=scheme, kind=kind,
                               original_filename=name, content_sha256=sha, row_count=len(rows), rows=rows, meta=meta, raw_evidence=content, uploaded_by_user_id=user.id)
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
    """Liability ledgers named for PF or ESI, plus any ledger the user mapped, with the effective role."""
    mappings = {row.ledger_account_id: row for row in db.scalars(select(PayrollLedgerMapping).where(PayrollLedgerMapping.entity_id == engagement.entity_id))}
    result = []
    for account in db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.id)):
        mapping = mappings.get(account.id)
        named = next((role for role, pattern in PAYABLE_NAMES.items() if pattern.search(account.name or "")), None) if account_in_group(account, *LIABILITY_GROUPS) else None
        if mapping is None and named is None:
            continue
        result.append({"ledger_account_id": account.id, "name": account.name, "group_name": account.group_name,
                       "role": mapping.role if mapping else named, "mapping_source": "user" if mapping else "name", "mapping_rationale": mapping.rationale if mapping else None})
    return result


def _books(db: Session, engagement: Engagement, scheme: str, in_period) -> dict[str, Any] | None:
    """Monthly credits and debits on the scheme's payable ledgers and their year-end credit balance, from the imported books."""
    ledgers = {row["ledger_account_id"]: row["name"] for row in _ledgers(db, engagement) if row["role"] == f"{scheme}_payable"}
    if not ledgers:
        return None
    dataset = _dataset_for_engagement(db, engagement)
    months: dict[str, dict[str, Decimal]] = defaultdict(lambda: {"credits": Decimal("0"), "debits": Decimal("0")})
    for entry in dataset["journal_entries"]:
        month = f"{entry['posting_date']:%Y-%m}"
        if not in_period(month):
            continue
        for line in entry["lines"]:
            if line["ledger_account_id"] in ledgers:
                amount = Decimal(str(line["amount"]))
                months[month]["debits" if amount > 0 else "credits"] += abs(amount)
    balances = [row["closing_balance"] for row in dataset["snapshots"] if row["ledger_account_id"] in ledgers]
    closing = None if not balances or any(b is None for b in balances) else -sum((Decimal(str(b)) for b in balances), Decimal("0"))
    return {"ledgers": sorted(ledgers.values()), "months": dict(months), "closing_payable": closing}


@router.get("/payroll/rule-packs")
def list_rule_packs(current_user: User = Depends(get_current_user)):
    return [pack.describe() for pack in rulepack.all_packs()]


@router.get(BASE + "/ledgers")
def list_ledgers(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """PF and ESI payable ledgers for the books tie-out: found by name in liability groups, or mapped by a user."""
    return _ledgers(db, _engagement(db, engagement_id, current_user))


class LedgerMappingInput(BaseModel):
    ledger_account_id: int
    role: Literal["pf_payable", "esi_payable", "none"]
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
    """Payroll register (CSV/XLSX), one row per employee per wage month, used by PF and ESI; several files (e.g. one per month) at once."""
    engagement = _engagement(db, engagement_id, current_user)
    return _store(db, engagement, current_user, response, scheme=REGISTER, kind="register", files=files, parse=parse_register,
                  key=lambda _meta, row: ("employee", row["employee_id"], "for", row["month"]))


@router.post(PREFIX + "/returns", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_return(engagement_id: int, scheme: Scheme, response: Response, file: UploadFile = File(...), wage_month: str = Form(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """One return plus its wage month, which the file does not carry: an ECR 2.0 text file (PF) or an ESIC contribution file (ESI)."""
    engagement = _engagement(db, engagement_id, current_user)
    try:
        month = parse_month(wage_month)
    except AdapterValidationError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    return _store(db, engagement, current_user, response, scheme=scheme, kind="return", files=[file], parse=SCHEMES[scheme]["parse_return"],
                  key=lambda meta, _row: (f"the {SCHEMES[scheme]['return']}", "for", meta["wage_month"]), meta={"wage_month": month})


@router.post(PREFIX + "/challans", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_challans(engagement_id: int, scheme: Scheme, response: Response, files: list[UploadFile] = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Challan listing (CSV/XLSX): wage month, TRRN or challan number, payment date, total and the employee share."""
    engagement = _engagement(db, engagement_id, current_user)
    return _store(db, engagement, current_user, response, scheme=scheme, kind="challan", files=files, parse=parse_challans,
                  key=lambda _meta, row: ("challan", row["trrn"]))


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
    if kind == "challan":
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
@one_heavy_build_at_a_time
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
    if not register:
        raise HTTPException(status_code=422, detail=f"Upload the payroll register for this period before running {name}")
    returns = {source.meta["wage_month"]: [_typed("return", row) for row in source.rows] for source in _sources(db, engagement, scheme, "return") if in_period(source.meta["wage_month"])}
    challans = [_typed("challan", row) for source in _sources(db, engagement, scheme, "challan") for row in source.rows if in_period(row["month"])]
    books = _books(db, engagement, scheme, in_period)
    config = {"as_of": as_of.isoformat(), "period_start": start.isoformat(), "period_end": end.isoformat()}
    fingerprint = _digest({"pack": pack.sha256, "config": config, "register": register, "returns": returns, "challans": challans, "books": _jsonable(books)})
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
