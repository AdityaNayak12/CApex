"""Engagement-scoped TDS reconciliation API (PRD docs/tds-reconciliation-prd.md, P0 + P1)."""

from __future__ import annotations

import hashlib
import json
from datetime import date, datetime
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
from app.db.models import AuditException, LedgerAccount, User
from app.db.session import get_db
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.ingestion.source_common import AdapterValidationError
from app.routers.analytics import _dataset_for_engagement
from app.routers.reconciliations import WRITE_ROLES, _engagement
from app.rules.account_groups import account_in_group
from app.tds import clause34, rulepack
from app.tds.challan import parse_challans
from app.tds.engine import NOT_APPLICABLE, _yes, compute
from app.tds.form26as import parse_form26as
from app.tds.statement import parse_statement
from app.tds.models import TdsException, TdsNatureMapping, TdsRun, TdsSource
from app.errors import public_detail
from app.gstin import mask_pan
from app.clock import utcnow

router = APIRouter(tags=["tds"])

PARTY_GROUPS = ("Sundry Creditors", "Sundry Debtors", "Capital Account", "Current Liabilities", "Loans (Liability)", "Unsecured Loans")
RECEIVABLE_GROUPS = ("Loans & Advances (Asset)", "Current Assets", "Deposits (Asset)")


def _is_tds_receivable(account: LedgerAccount) -> bool:
    """Customer-deducted TDS sits in an asset ledger named for TDS; the TDS payable duty ledger is excluded."""
    details = account.tax_details or {}
    return "tds" in account.name.casefold() and str(details.get("tax_type") or "").upper() != "TDS" and account_in_group(account, *RECEIVABLE_GROUPS)
CASH_BANK_GROUPS = ("Bank Accounts", "Cash-in-hand", "Bank OD A/c")


def _jsonable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return format(value, "f")
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, dict):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_jsonable(item) for item in value]
    return value


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(_jsonable(value), sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _pack(engagement: Engagement) -> rulepack.RulePack:
    if engagement.period_start is None:
        raise HTTPException(status_code=422, detail="Engagement needs a period start to choose a TDS rule pack")
    try:
        pack = rulepack.pack_for_date(engagement.period_start)
    except rulepack.RulePackError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    if engagement.period_end is not None and engagement.period_end > pack.effective_to:
        # shortcut: one pack per run; split the engagement by financial year if a period ever spans two laws.
        raise HTTPException(status_code=422, detail=f"Engagement period runs past {pack.effective_to.isoformat()}, the end of rule pack {pack.pack} {pack.version}; TDS runs must stay within one financial year")
    return pack


def _accounts(db: Session, engagement: Engagement) -> list[LedgerAccount]:
    return db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.id)).all()


def _overrides(db: Session, engagement: Engagement) -> dict[int, TdsNatureMapping]:
    rows = db.scalars(select(TdsNatureMapping).where(TdsNatureMapping.entity_id == engagement.entity_id)).all()
    return {row.ledger_account_id: row for row in rows}


def _sources(db: Session, engagement: Engagement, kind: str) -> list[TdsSource]:
    return db.scalars(select(TdsSource).where(TdsSource.engagement_id == engagement.id, TdsSource.kind == kind).order_by(TdsSource.id)).all()


def _challans(db: Session, engagement: Engagement) -> list[TdsSource]:
    return _sources(db, engagement, "challan")


def _latest_statements(db: Session, engagement: Engagement) -> list[dict[str, Any]]:
    """Latest upload per quarter (a revised statement replaces the earlier one), with types restored."""
    latest: dict[str, TdsSource] = {}
    for source in _sources(db, engagement, "statement"):
        latest[source.meta["quarter"]] = source
    statements = []
    for quarter in sorted(latest):
        meta = latest[quarter].meta
        statements.append({
            **meta,
            "due_date": date.fromisoformat(meta["due_date"]),
            "filed_on": date.fromisoformat(meta["filed_on"]) if meta.get("filed_on") else None,
            "challans": [{**c, "tax_amount": Decimal(c["tax_amount"]), "fee": Decimal(c["fee"]), "interest": Decimal(c["interest"]), "deposit_date": date.fromisoformat(c["deposit_date"]) if c.get("deposit_date") else None} for c in meta["challans"]],
            "deductees": [{**r, "tds": Decimal(r["tds"])} for r in latest[quarter].rows],
        })
    return statements


@router.get("/tds/rule-packs")
def list_rule_packs(current_user: User = Depends(get_current_user)):
    return [pack.describe() for pack in rulepack.all_packs()]


@router.get("/engagements/{engagement_id}/tds/ledgers")
def list_tds_ledgers(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Ledgers that carry TDS data, with Tally values, the effective nature, and data gaps."""
    engagement = _engagement(db, engagement_id, current_user)
    pack = _pack(engagement)
    overrides = _overrides(db, engagement)
    result = []
    for account in _accounts(db, engagement):
        details = account.tax_details or {}
        override = overrides.get(account.id)
        tally_nature = details.get("nature_of_payment")
        # Tally writes ISTDSAPPLICABLE=No on every ledger, so only a Yes (or real PAN/deductee data) marks a deductee.
        is_party = bool(details.get("pan") or details.get("deductee_type") or _yes(details.get("is_tds_applicable")) or details.get("pan_invalid"))
        is_duty = str(details.get("tax_type") or "").upper() == "TDS"
        has_nature = str(tally_nature or "").strip().casefold() not in NOT_APPLICABLE
        if not (is_party or is_duty or has_nature or override):
            continue
        effective = override.nature_code if override else pack.nature_for_tally_name(tally_nature)
        result.append({
            "ledger_account_id": account.id,
            "name": account.name,
            "group_name": account.group_name,
            "role": "tds_duty" if is_duty else ("party" if is_party else "expense"),
            "pan": mask_pan(details.get("pan")),
            "pan_missing": is_party and not details.get("pan"),
            "deductee_type": details.get("deductee_type"),
            "tally_nature_of_payment": tally_nature,
            "nature_code": effective,
            "section": pack.natures[effective]["section"] if effective in pack.natures else None,
            "mapping_source": "user" if override else ("tally" if effective else None),
            "mapping_rationale": override.rationale if override else None,
        })
    return result


class NatureMappingInput(BaseModel):
    ledger_account_id: int
    nature_code: str | None = None
    rationale: str = Field(min_length=3, max_length=2000)


@router.put("/engagements/{engagement_id}/tds/nature-mappings")
def put_nature_mapping(engagement_id: int, payload: NatureMappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    pack = _pack(engagement)
    if payload.nature_code is not None and payload.nature_code not in pack.natures:
        raise HTTPException(status_code=422, detail=f"Unknown nature code; expected one of {sorted(pack.natures)} or null")
    account = db.scalar(select(LedgerAccount).where(LedgerAccount.id == payload.ledger_account_id, LedgerAccount.entity_id == engagement.entity_id))
    if account is None:
        raise HTTPException(status_code=404, detail="Ledger not found")
    row = _overrides(db, engagement).get(account.id)
    before = row.nature_code if row else None
    if row is None:
        row = TdsNatureMapping(organization_id=current_user.organization_id, entity_id=engagement.entity_id, ledger_account_id=account.id, rationale=payload.rationale)
        db.add(row)
    row.nature_code = payload.nature_code
    row.rationale = payload.rationale
    row.confirmed_by_user_id = current_user.id
    row.confirmed_at = utcnow()
    db.flush()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="tds.nature_mapping.confirmed", object_type="ledger_account", object_id=account.id, metadata={"before": before, "after": payload.nature_code, "rationale": payload.rationale})
    db.commit()
    return {"ledger_account_id": account.id, "nature_code": row.nature_code, "rationale": row.rationale}


def _source_payload(row: TdsSource) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "original_filename": row.original_filename, "content_sha256": row.content_sha256, "row_count": row.row_count, "rows": row.rows, "meta": row.meta or {}, "created_at": row.created_at}


def _store_source(db: Session, engagement: Engagement, user: User, response: Response, *, kind: str, file: UploadFile, parse, action: str) -> dict[str, Any]:
    """Shared upload path: size limit, parse, idempotent on content hash, evidence kept, activity logged."""
    require_role(user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    try:
        content = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=public_detail(exc)) from exc
    sha = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(TdsSource).where(TdsSource.engagement_id == engagement.id, TdsSource.kind == kind, TdsSource.content_sha256 == sha))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _source_payload(existing)
    try:
        rows, meta = parse(content)
    except AdapterValidationError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    source = TdsSource(organization_id=user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, kind=kind, original_filename=file.filename or kind, content_sha256=sha, row_count=len(rows), rows=_jsonable(rows), meta=_jsonable(meta), raw_evidence=content, uploaded_by_user_id=user.id)
    db.add(source)
    db.flush()
    append_activity(db, actor_id=user.id, organization_id=user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=action, object_type="tds_source", object_id=source.id, metadata={"rows": len(rows), "sha256": sha, **{k: v for k, v in _jsonable(meta).items() if k in ("quarter", "filed_on", "as_of")}})
    db.commit()
    return _source_payload(source)


@router.post("/engagements/{engagement_id}/tds/statements", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_statement(engagement_id: int, response: Response, file: UploadFile = File(...), filed_on: date = Form(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """26Q statement text (.txt/.fvu) plus the date it was filed, which the file does not carry."""
    engagement = _engagement(db, engagement_id, current_user)

    def parse(content: bytes):
        statement = parse_statement(content)
        deductees = statement.pop("deductees")
        return deductees, {**statement, "filed_on": filed_on}

    return _store_source(db, engagement, current_user, response, kind="statement", file=file, parse=parse, action="tds.statement.uploaded")


@router.post("/engagements/{engagement_id}/tds/form26as", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_form26as(engagement_id: int, response: Response, file: UploadFile = File(...), as_of: date = Form(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """26AS (TRACES text or CSV/XLSX) plus the date it was downloaded; the latest upload is used."""
    engagement = _engagement(db, engagement_id, current_user)
    return _store_source(db, engagement, current_user, response, kind="form26as", file=file, parse=lambda content: (parse_form26as(content, file.filename), {"as_of": as_of}), action="tds.form26as.uploaded")


@router.get("/engagements/{engagement_id}/tds/form26as")
def list_form26as(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return [_source_payload(row) for row in _sources(db, _engagement(db, engagement_id, current_user), "form26as")]


@router.get("/engagements/{engagement_id}/tds/statements")
def list_statements(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return [_source_payload(row) for row in _sources(db, _engagement(db, engagement_id, current_user), "statement")]


@router.post("/engagements/{engagement_id}/tds/challans", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_challans(engagement_id: int, response: Response, file: UploadFile = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    try:
        content = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=public_detail(exc)) from exc
    try:
        rows = parse_challans(content, file.filename)
    except AdapterValidationError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    sha = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(TdsSource).where(TdsSource.engagement_id == engagement.id, TdsSource.kind == "challan", TdsSource.content_sha256 == sha))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _source_payload(existing)
    known = {row["cin"] for source in _challans(db, engagement) for row in source.rows}
    clash = sorted(known & {row["cin"] for row in rows})
    if clash:
        raise HTTPException(status_code=409, detail=f"Challan {clash[0]} is already loaded from another file")
    source = TdsSource(organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, kind="challan", original_filename=file.filename or "challans", content_sha256=sha, row_count=len(rows), rows=_jsonable(rows), raw_evidence=content, uploaded_by_user_id=current_user.id)
    db.add(source)
    db.flush()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="tds.challans.uploaded", object_type="tds_source", object_id=source.id, metadata={"rows": len(rows), "sha256": sha})
    db.commit()
    return _source_payload(source)


@router.get("/engagements/{engagement_id}/tds/challans")
def list_challans(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return [_source_payload(row) for row in _challans(db, _engagement(db, engagement_id, current_user))]


class RunInput(BaseModel):
    as_of: date | None = None


def _exception_payload(row: TdsException) -> dict[str, Any]:
    return {
        "id": row.id, "run_id": row.run_id, "code": row.code, "owner": row.owner, "party": row.party,
        "party_account_id": row.party_account_id, "nature_code": row.nature_code, "section": row.section, "period": row.period,
        "amount": _jsonable(row.amount), "base_amount": _jsonable(row.base_amount), "interest": _jsonable(row.interest), "explanation": row.explanation,
        "lineage": row.lineage, "state": row.state, "rationale": row.rationale, "updated_at": row.updated_at,
    }


def _run_payload(row: TdsRun, *, with_details: bool = True) -> dict[str, Any]:
    payload = {
        "id": row.id, "engagement_id": row.engagement_id, "pack": {"id": row.pack_id, "version": row.pack_version, "sha256": row.pack_sha256, "signed_off": row.pack_signed_off},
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
        payload["exceptions"] = [_exception_payload(item) for item in row.exceptions]
    return payload


@router.post("/engagements/{engagement_id}/tds/runs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def create_run(engagement_id: int, payload: RunInput, response: Response, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    pack = _pack(engagement)
    as_of = payload.as_of or engagement.period_end
    if as_of is None:
        raise HTTPException(status_code=422, detail="Provide as_of or set the engagement period end")
    accounts = [
        {"id": a.id, "name": a.name, "tax_details": a.tax_details or {}, "is_party_group": account_in_group(a, *PARTY_GROUPS), "is_cash_bank": account_in_group(a, *CASH_BANK_GROUPS), "is_tds_receivable": _is_tds_receivable(a)}
        for a in _accounts(db, engagement)
    ]
    dataset = _dataset_for_engagement(db, engagement)
    entries = [
        {"id": e["id"], "posting_date": e["posting_date"], "source_document_id": e["source_document_id"], "lines": [{"id": line["id"], "ledger_account_id": line["ledger_account_id"], "amount": line["amount"]} for line in e["lines"]]}
        for e in dataset.get("journal_entries", ())
    ]
    overrides = {account_id: row.nature_code for account_id, row in _overrides(db, engagement).items()}
    challans = [
        {**row, "deposit_date": date.fromisoformat(row["deposit_date"]), "tax_amount": Decimal(row["tax_amount"])}
        for source in _challans(db, engagement) for row in source.rows
    ]
    statements = _latest_statements(db, engagement)
    latest_26as = (_sources(db, engagement, "form26as") or [None])[-1]
    form26as = [{**r, "transaction_date": date.fromisoformat(r["transaction_date"])} for r in latest_26as.rows] if latest_26as else []
    form26as_as_of = date.fromisoformat(latest_26as.meta["as_of"]) if latest_26as else None
    config = {"as_of": as_of.isoformat()}
    fingerprint = _digest({"pack": pack.sha256, "config": config, "accounts": accounts, "entries": entries, "overrides": overrides, "challans": challans, "statements": statements, "form26as": form26as, "form26as_as_of": form26as_as_of})
    existing = db.scalar(select(TdsRun).where(TdsRun.engagement_id == engagement.id, TdsRun.input_fingerprint == fingerprint))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _run_payload(existing)
    result = compute(pack, accounts, entries, overrides, challans, as_of=as_of, statements=statements, form26as=form26as, form26as_as_of=form26as_as_of)
    result["summary"]["disallowances"] = result.pop("disallowances")
    run = TdsRun(
        organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id,
        pack_id=pack.pack, pack_version=pack.version, pack_sha256=pack.sha256, pack_signed_off=pack.signed_off,
        config=config, input_fingerprint=fingerprint, result_fingerprint=_digest(result),
        summary=_jsonable(result["summary"]), liabilities=_jsonable(result["liabilities"]), created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()
    for item in result["exceptions"]:
        db.add(TdsException(run_id=run.id, organization_id=run.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, **{**item, "lineage": _jsonable(item["lineage"])}))
    request_documents(db, engagement, current_user, _mirror_findings(db, engagement, result["exceptions"], as_of))
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="tds.run.created", object_type="tds_run", object_id=run.id, metadata={"pack": f"{pack.pack} {pack.version}", "pack_sha256": pack.sha256, "input_fingerprint": fingerprint, "exceptions": len(result["exceptions"])})
    db.commit()
    db.refresh(run)
    return _run_payload(run)


FINDING_CODES = {"NOT_DEDUCTED", "SHORT_DEDUCTION", "NOT_DEPOSITED", "LATE_DEDUCTION", "LATE_DEPOSIT", "NOT_REPORTED", "PAN_MISMATCH", "SECTION_MISMATCH", "QUARTER_ERROR", "LATE_FILING", "PAN_INOPERATIVE", "CREDIT_NOT_IN_26AS"}


def _mirror_findings(db: Session, engagement: Engagement, exceptions: list[dict[str, Any]], as_of: date) -> list[AuditException]:
    """One finding per default; a re-run with the same default keeps the existing finding and its review state. Returns the new findings."""
    start = engagement.period_start or as_of
    end = engagement.period_end or as_of
    added = []
    for item in exceptions:
        if item["code"] not in FINDING_CODES:
            continue
        fingerprint = hashlib.sha256(f"tds|{item['code']}|{item.get('party') or ''}|{item.get('section') or ''}|{item.get('period') or ''}".encode()).hexdigest()
        if db.scalar(select(AuditException.id).where(AuditException.engagement_id == engagement.id, AuditException.fingerprint == fingerprint)) is not None:
            continue
        added.append(AuditException(
            fingerprint=fingerprint, rule_version="tds-v1", engagement_id=engagement.id, entity_id=engagement.entity_id,
            period_start=start, period_end=end, rule_name=f"tds_{item['code'].lower()}", rule_id=f"TDS-{item['code']}",
            ledger_account_id=item.get("party_account_id"),
            severity="error" if item["code"] in {"NOT_DEDUCTED", "SHORT_DEDUCTION", "NOT_DEPOSITED"} else "warning",
            message=item["explanation"][:1000], status="open", professional_reference="Form 3CD Clause 34 / 21(b)",
            journal_refs=item["lineage"]["journal_line_ids"], source_reference={"tds_code": item["code"], "challan_cins": item["lineage"]["challan_cins"]},
        ))
        db.add(added[-1])
    return added


def _run_or_404(db: Session, engagement: Engagement, run_id: int) -> TdsRun:
    row = db.scalar(select(TdsRun).where(TdsRun.id == run_id, TdsRun.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="TDS run not found")
    return row


def clause34_schedule(row: TdsRun) -> dict[str, Any]:
    try:
        law = rulepack.pack_by_version(row.pack_id, row.pack_version).law
    except rulepack.RulePackError:
        law = "unknown"
    return clause34.build(_run_payload(row), law=law)


@router.get("/engagements/{engagement_id}/tds/runs/{run_id}/clause34", dependencies=[Depends(limit_heavy)])
def get_clause34(engagement_id: int, run_id: int, format: Literal["json", "xlsx"] = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    schedule = clause34_schedule(_run_or_404(db, _engagement(db, engagement_id, current_user), run_id))
    if format == "xlsx":
        return Response(clause34.to_xlsx(schedule), media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", headers={"Content-Disposition": f'attachment; filename="clause34-run-{run_id}.xlsx"'})
    return _jsonable(schedule)


@router.get("/engagements/{engagement_id}/tds/runs")
def list_runs(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(TdsRun).where(TdsRun.engagement_id == engagement.id).order_by(TdsRun.id.desc())).all()
    return [_run_payload(row, with_details=False) for row in rows]


@router.get("/engagements/{engagement_id}/tds/runs/{run_id}")
def get_run(engagement_id: int, run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _run_payload(_run_or_404(db, _engagement(db, engagement_id, current_user), run_id))


class ExceptionUpdate(BaseModel):
    state: Literal["open", "reviewed", "resolved", "accepted"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.patch("/engagements/{engagement_id}/tds/exceptions/{exception_id}")
def update_exception(engagement_id: int, exception_id: int, payload: ExceptionUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = db.scalar(select(TdsException).where(TdsException.id == exception_id, TdsException.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="TDS exception not found")
    before = row.state
    row.state, row.rationale, row.updated_by_user_id, row.updated_at = payload.state, payload.rationale, current_user.id, utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action="tds.exception.dispositioned", object_type="tds_exception", object_id=row.id, metadata={"code": row.code, "before": before, "after": payload.state, "rationale": payload.rationale})
    db.commit()
    return _exception_payload(row)
