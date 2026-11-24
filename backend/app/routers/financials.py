"""Engagement-scoped draft financial statements API (docs/financial-statements-prd.md, docs/financial-statements-p2-plan.md)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.models import AccountMapping, AuditException, Entity, LedgerAccount, User
from app.db.session import get_db
from app.financials import compare, disclosures, engine, formatpack
from app.financials.models import Adjustment, Disclosure, DraftApproval, FinancialStatementDraft, ReclassOverride
from app.financials.pdf import to_pdf
from app.financials.render import to_xlsx
from app.financials import prior_year
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.routers.analytics import _dataset_for_engagement, _financial_year
from app.routers.reconciliations import WRITE_ROLES, _engagement
from app.errors import public_detail
from app.clock import utcnow

router = APIRouter(tags=["financials"])

APPROVER_ROLES = ("admin", "partner", "manager")
REVIEWED_STATES = ("APPROVED", "REVIEWED")
BULK_SOURCES = {"carry_forward", "reserved_group"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
# Last year's signed figures live in the engagement's disclosure store under this code; no pack form uses it.
PRIOR_YEAR_CODE = "prior_year_figures"
Format = Literal["json", "xlsx", "pdf"]


class MappingInput(BaseModel):
    ledger_account_id: int
    line_code: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=2000)


class BulkAcceptInput(BaseModel):
    sources: list[Literal["carry_forward", "reserved_group"]] = Field(min_length=1)


class AdjustmentLineInput(BaseModel):
    ledger_account_id: int | None = None
    line_code: str | None = None
    debit: str = "0"
    credit: str = "0"


class AdjustmentInput(BaseModel):
    kind: Literal["proposed", "agreed", "reclassification", "passed"]
    narration: str = Field(min_length=1, max_length=1000)
    lines: list[AdjustmentLineInput]
    finding_id: int | None = None


class DisclosureInput(BaseModel):
    payload: dict[str, Any]


class DisclosureConfirm(BaseModel):
    status: Literal["confirmed", "not_applicable"]
    reason: str | None = Field(default=None, max_length=2000)
    payload: dict[str, Any] | None = None


class ApprovalInput(BaseModel):
    meeting: Literal["board_meeting", "partners_meeting", "proprietor"]
    approved_on: date
    approvers: list[str] = Field(min_length=1, max_length=20)
    note: str | None = Field(default=None, max_length=1000)


class ReclassOverrideInput(BaseModel):
    rule: str = Field(min_length=1, max_length=60)
    ledger_account_id: int
    reason: str = Field(min_length=3, max_length=2000)


class AdjustmentPatch(BaseModel):
    kind: Literal["proposed", "agreed", "reclassification", "passed"] | None = None
    narration: str | None = Field(default=None, min_length=1, max_length=1000)
    lines: list[AdjustmentLineInput] | None = None


def _utc(value: datetime | None) -> str | None:
    # Stored naive in UTC; say so, or browsers read it as local time.
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def _pack(db: Session, engagement: Engagement) -> formatpack.FormatPack:
    """The statement format for the engagement's entity, chosen by its constitution."""
    try:
        return formatpack.pack_for(db.scalar(select(Entity.constitution).where(Entity.id == engagement.entity_id)))
    except formatpack.FormatPackError as exc:
        raise HTTPException(status_code=409, detail={"code": "constitution_required", "message": public_detail(exc)}) from exc


def _year(engagement: Engagement) -> int:
    year = _financial_year(engagement)
    if year is None:
        raise HTTPException(status_code=422, detail="Engagement needs a period start to draft financial statements")
    return year


def _log(db: Session, user: User, engagement: Engagement, action: str, object_type: str, object_id: int, metadata: dict[str, Any]) -> None:
    append_activity(db, actor_id=user.id, organization_id=user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id, action=action, object_type=object_type, object_id=object_id, metadata=engine.jsonable(metadata))


def _accounts(db: Session, engagement: Engagement) -> dict[int, LedgerAccount]:
    rows = db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.id)).all()
    return {row.id: row for row in rows}


def _account_payload(account: LedgerAccount) -> dict[str, Any]:
    return {"id": account.id, "name": account.name, "group_name": account.group_name, "group_path": account.group_path}


def _mappings(db: Session, engagement: Engagement, year: int) -> dict[int, AccountMapping]:
    """This year's mapping per ledger; the engagement's own mapping wins over an entity-wide one."""
    rows = db.scalars(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.financial_year == year,
        or_(AccountMapping.engagement_id == engagement.id, AccountMapping.engagement_id.is_(None)),
    ).order_by(AccountMapping.engagement_id.is_(None).desc(), AccountMapping.id)).all()
    return {row.ledger_account_id: row for row in rows}


def _reviewed_codes(mappings: dict[int, AccountMapping], pack: formatpack.FormatPack) -> dict[int, str]:
    return {
        ledger_id: row.line_code
        for ledger_id, row in mappings.items()
        if row.line_code in pack.line_items and str(row.review_state).upper() in REVIEWED_STATES
    }


def _prior_codes(db: Session, engagement: Engagement, year: int) -> dict[int, str]:
    rows = db.scalars(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.financial_year == year - 1,
        AccountMapping.line_code.is_not(None),
        func.upper(AccountMapping.review_state).in_(REVIEWED_STATES),
    ).order_by(AccountMapping.id)).all()
    return {row.ledger_account_id: row.line_code for row in rows}


def _upsert_mapping(db: Session, engagement: Engagement, year: int, account: LedgerAccount, code: str, source: str, user: User, reason: str | None) -> AccountMapping:
    pack = _pack(db, engagement)
    line = pack.line(code)
    mapping = db.scalar(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.ledger_account_id == account.id,
        AccountMapping.engagement_id == engagement.id,
        AccountMapping.financial_year == year,
    ))
    if mapping is None:
        mapping = AccountMapping(entity_id=engagement.entity_id, ledger_account_id=account.id, engagement_id=engagement.id, financial_year=year)
        db.add(mapping)
    mapping.line_code = code
    mapping.line_item = line["label"]
    mapping.statement_section = line["statement"]
    mapping.schedule = pack.title[:100]
    mapping.review_state = "APPROVED"
    mapping.mapping_source = source
    mapping.reviewed_by_user_id = user.id
    if reason is not None:
        mapping.reviewer_notes = reason
    db.flush()
    return mapping


@router.get("/financials/format-packs")
def list_format_packs(current_user: User = Depends(get_current_user)):
    return [pack.summary() for pack in formatpack.all_packs()]


@router.get("/engagements/{engagement_id}/financials/mapping")
def get_mapping(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every ledger in this year's trial balance with its mapping and the engine's suggestion."""
    engagement = _engagement(db, engagement_id, current_user)
    year = _year(engagement)
    pack = _pack(db, engagement)
    accounts = _accounts(db, engagement)
    dataset = _dataset_for_engagement(db, engagement)
    closing: dict[int, Any] = {}
    for snap in dataset["snapshots"]:
        closing[snap["ledger_account_id"]] = closing.get(snap["ledger_account_id"], 0) + snap["closing_balance"]
    prior_ids = {snap["ledger_account_id"] for snap in dataset["prior_snapshots"] or ()}
    mappings = _mappings(db, engagement, year)
    prior = _prior_codes(db, engagement, year)
    rows = []
    for ledger_id in sorted(closing, key=lambda i: accounts[i].name if i in accounts else ""):
        account = accounts.get(ledger_id)
        if account is None:
            continue
        code, source = engine.suggest_line(_account_payload(account), pack, prior.get(ledger_id))
        mapping = mappings.get(ledger_id)
        reviewed = mapping is not None and mapping.line_code in pack.line_items and str(mapping.review_state).upper() in REVIEWED_STATES
        rows.append({
            "ledger_account_id": ledger_id,
            "name": account.name,
            "group_name": account.group_name,
            "closing_balance": closing[ledger_id],
            "line_code": mapping.line_code if reviewed else None,
            "review_state": mapping.review_state if mapping is not None else "UNMAPPED",
            "reason": mapping.reviewer_notes if mapping is not None else None,
            "suggested_code": code,
            "suggestion_source": source,
            "new_this_year": bool(prior_ids) and ledger_id not in prior_ids,
            "changed_from_prior": ledger_id in prior and reviewed and mapping.line_code != prior[ledger_id],
        })
    return engine.jsonable({"financial_year": year, "pack": pack.pack, "rows": rows})


@router.put("/engagements/{engagement_id}/financials/mapping")
def put_mapping(engagement_id: int, payload: MappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    year = _year(engagement)
    pack = _pack(db, engagement)
    if payload.line_code not in pack.line_items:
        raise HTTPException(status_code=422, detail=f"'{payload.line_code}' is not a line item in {pack.pack} {pack.version}")
    account = _accounts(db, engagement).get(payload.ledger_account_id)
    if account is None:
        raise HTTPException(status_code=404, detail="Ledger account not found")
    suggested, _ = engine.suggest_line(_account_payload(account), pack, _prior_codes(db, engagement, year).get(account.id))
    if suggested and payload.line_code != suggested and not (payload.reason or "").strip():
        raise HTTPException(status_code=422, detail="A reason is required when the head differs from the suggestion")
    mapping = _upsert_mapping(db, engagement, year, account, payload.line_code, "manual" if payload.line_code != suggested else "suggestion", current_user, payload.reason)
    _log(db, current_user, engagement, "financials.mapping.confirmed", "account_mapping", mapping.id, {"ledger_account_id": account.id, "line_code": payload.line_code, "suggested": suggested, "reason": payload.reason})
    db.commit()
    return {"ledger_account_id": account.id, "line_code": mapping.line_code, "review_state": mapping.review_state}


@router.post("/engagements/{engagement_id}/financials/mapping/accept")
def accept_suggestions(engagement_id: int, payload: BulkAcceptInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Bulk-accept carry-forward and Tally-group suggestions; keyword suggestions stay row by row."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    year = _year(engagement)
    pack = _pack(db, engagement)
    accounts = _accounts(db, engagement)
    in_tb = {snap["ledger_account_id"] for snap in _dataset_for_engagement(db, engagement)["snapshots"]}
    reviewed = _reviewed_codes(_mappings(db, engagement, year), pack)
    prior = _prior_codes(db, engagement, year)
    accepted = []
    for ledger_id in sorted(in_tb - set(reviewed)):
        account = accounts.get(ledger_id)
        if account is None:
            continue
        code, source = engine.suggest_line(_account_payload(account), pack, prior.get(ledger_id))
        if code and source in payload.sources:
            _upsert_mapping(db, engagement, year, account, code, source, current_user, None)
            accepted.append({"ledger_account_id": ledger_id, "line_code": code, "source": source})
    _log(db, current_user, engagement, "financials.mapping.bulk_accepted", "engagement", engagement.id, {"sources": payload.sources, "count": len(accepted)})
    db.commit()
    return {"accepted": accepted}


def _adjustment_payload(row: Adjustment) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "narration": row.narration, "lines": row.lines, "finding_id": row.finding_id, "created_by_user_id": row.created_by_user_id, "approved_by_user_id": row.approved_by_user_id, "created_at": _utc(row.created_at)}


def _clean_lines(db: Session, engagement: Engagement, lines: list[AdjustmentLineInput]) -> list[dict[str, Any]]:
    accounts = _accounts(db, engagement)
    cleaned = []
    for line in lines:
        if line.ledger_account_id is not None and line.ledger_account_id not in accounts:
            raise HTTPException(status_code=404, detail="Ledger account not found")
        cleaned.append({"ledger_account_id": line.ledger_account_id, "line_code": line.line_code or None, "debit": line.debit, "credit": line.credit})
    try:
        engine.validate_adjustment_lines(cleaned, _pack(db, engagement))
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    return engine.jsonable([{**line, "debit": engine._d(line["debit"]), "credit": engine._d(line["credit"])} for line in cleaned])


def _set_kind(row: Adjustment, kind: str, user: User) -> None:
    if kind == "agreed":
        require_role(user, *APPROVER_ROLES)
        row.approved_by_user_id = user.id
    else:
        row.approved_by_user_id = None
    row.kind = kind


@router.get("/engagements/{engagement_id}/financials/adjustments")
def list_adjustments(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(Adjustment).where(Adjustment.engagement_id == engagement.id).order_by(Adjustment.id)).all()
    return [_adjustment_payload(row) for row in rows]


@router.post("/engagements/{engagement_id}/financials/adjustments", status_code=status.HTTP_201_CREATED)
def create_adjustment(engagement_id: int, payload: AdjustmentInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    if payload.finding_id is not None and db.scalar(select(AuditException.id).where(AuditException.id == payload.finding_id, AuditException.engagement_id == engagement.id)) is None:
        raise HTTPException(status_code=404, detail="Finding not found")
    row = Adjustment(organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, narration=payload.narration, lines=_clean_lines(db, engagement, payload.lines), finding_id=payload.finding_id, created_by_user_id=current_user.id)
    _set_kind(row, payload.kind, current_user)
    db.add(row)
    db.flush()
    _log(db, current_user, engagement, "financials.adjustment.created", "fs_adjustment", row.id, {"kind": row.kind, "lines": row.lines, "finding_id": row.finding_id})
    db.commit()
    return _adjustment_payload(row)


def _adjustment(db: Session, engagement: Engagement, adjustment_id: int) -> Adjustment:
    row = db.scalar(select(Adjustment).where(Adjustment.id == adjustment_id, Adjustment.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Adjustment not found")
    return row


@router.patch("/engagements/{engagement_id}/financials/adjustments/{adjustment_id}")
def update_adjustment(engagement_id: int, adjustment_id: int, payload: AdjustmentPatch, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = _adjustment(db, engagement, adjustment_id)
    before = {"kind": row.kind, "narration": row.narration, "lines": row.lines}
    if row.kind == "agreed" and payload.model_fields_set - {"narration"}:
        require_role(current_user, *APPROVER_ROLES)
    if payload.lines is not None:
        row.lines = _clean_lines(db, engagement, payload.lines)
        if row.kind == "agreed" and payload.kind is None:
            row.approved_by_user_id = current_user.id
    if payload.narration is not None:
        row.narration = payload.narration
    if payload.kind is not None:
        _set_kind(row, payload.kind, current_user)
    _log(db, current_user, engagement, "financials.adjustment.updated", "fs_adjustment", row.id, {"before": before, "after": {"kind": row.kind, "narration": row.narration, "lines": row.lines}})
    db.commit()
    return _adjustment_payload(row)


@router.delete("/engagements/{engagement_id}/financials/adjustments/{adjustment_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_adjustment(engagement_id: int, adjustment_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = _adjustment(db, engagement, adjustment_id)
    if row.kind == "agreed":
        require_role(current_user, *APPROVER_ROLES)
    _log(db, current_user, engagement, "financials.adjustment.deleted", "fs_adjustment", row.id, {"kind": row.kind, "narration": row.narration, "lines": row.lines})
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _saved_disclosures(db: Session, engagement_id: int) -> dict[str, Disclosure]:
    return {row.form_code: row for row in db.scalars(select(Disclosure).where(Disclosure.engagement_id == engagement_id)).all()}


def _prior_engagement(db: Session, engagement: Engagement) -> Engagement | None:
    if engagement.period_start is None:
        return None
    return db.scalar(select(Engagement).where(
        Engagement.organization_id == engagement.organization_id,
        Engagement.entity_id == engagement.entity_id,
        Engagement.period_end < engagement.period_start,
    ).order_by(Engagement.period_end.desc(), Engagement.id.desc()))


def _disclosure_payload(form: dict[str, Any], row: Disclosure | None, prior: Disclosure | None) -> dict[str, Any]:
    """A form with its saved input; unsaved forms offer last year's confirmed input, else the pack default."""
    base = {"code": form["code"], "title": form["title"], "fields": form["fields"]}
    if row is not None:
        return {**base, "status": row.status, "source": "saved", "payload": row.payload, "reason": row.reason, "confirmed_by_user_id": row.confirmed_by_user_id, "confirmed_at": _utc(row.confirmed_at), "updated_at": _utc(row.updated_at)}
    if prior is not None and prior.status == "confirmed":
        return {**base, "status": "missing", "source": "carried_forward", "payload": prior.payload, "reason": None}
    if form.get("default") is not None:
        return {**base, "status": "missing", "source": "pack_default", "payload": form["default"], "reason": None}
    return {**base, "status": "missing", "source": "none", "payload": None, "reason": None}


def _form(db: Session, engagement: Engagement, code: str) -> dict[str, Any]:
    form = _pack(db, engagement).forms.get(code)
    if form is None:
        raise HTTPException(status_code=404, detail="Disclosure form not found")
    return form


def _clean_payload(db: Session, engagement: Engagement, form: dict[str, Any], payload: dict[str, Any], drafting: bool = False) -> dict[str, Any]:
    try:
        return disclosures.validate(form, payload, _accounts(db, engagement), drafting=drafting)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc


def _disclosure_row(db: Session, engagement: Engagement, code: str) -> Disclosure:
    row = _saved_disclosures(db, engagement.id).get(code)
    if row is None:
        row = Disclosure(organization_id=engagement.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, form_code=code, status="draft")
        db.add(row)
    return row


@router.get("/engagements/{engagement_id}/financials/disclosures")
def list_disclosures(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    saved = _saved_disclosures(db, engagement.id)
    prior_engagement = _prior_engagement(db, engagement)
    prior = _saved_disclosures(db, prior_engagement.id) if prior_engagement else {}
    return engine.jsonable([_disclosure_payload(form, saved.get(code), prior.get(code)) for code, form in _pack(db, engagement).forms.items()])


@router.put("/engagements/{engagement_id}/financials/disclosures/{form_code}")
def save_disclosure(engagement_id: int, form_code: str, body: DisclosureInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Save a form as a draft. Editing a confirmed form sends it back to draft."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    form = _form(db, engagement, form_code)
    row = _disclosure_row(db, engagement, form_code)
    row.payload = _clean_payload(db, engagement, form, body.payload, drafting=True)
    row.status, row.reason, row.confirmed_by_user_id, row.confirmed_at = "draft", None, None, None
    row.updated_by_user_id = current_user.id
    db.flush()
    _log(db, current_user, engagement, "financials.disclosure.saved", "fs_disclosure", row.id, {"form": form_code, "payload": row.payload})
    db.commit()
    return engine.jsonable(_disclosure_payload(form, row, None))


@router.post("/engagements/{engagement_id}/financials/disclosures/{form_code}/confirm")
def confirm_disclosure(engagement_id: int, form_code: str, body: DisclosureConfirm, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Confirm a form for this year, or mark it not applicable with a reason."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    form = _form(db, engagement, form_code)
    row = _disclosure_row(db, engagement, form_code)
    if body.status == "not_applicable":
        if len((body.reason or "").strip()) < 3:
            raise HTTPException(status_code=422, detail="Say why this disclosure does not apply")
        row.reason = body.reason.strip()
    else:
        if body.payload is not None:
            row.payload = _clean_payload(db, engagement, form, body.payload)
        elif row.payload is None:
            raise HTTPException(status_code=422, detail="Fill the form before confirming it")
        else:
            row.payload = _clean_payload(db, engagement, form, row.payload)
        row.reason = None
    row.status = body.status
    row.updated_by_user_id = row.confirmed_by_user_id = current_user.id
    row.confirmed_at = utcnow()
    db.flush()
    _log(db, current_user, engagement, f"financials.disclosure.{body.status}", "fs_disclosure", row.id, {"form": form_code, "payload": row.payload, "reason": row.reason})
    db.commit()
    return engine.jsonable(_disclosure_payload(form, row, None))


def _overrides(db: Session, engagement: Engagement) -> list[ReclassOverride]:
    return list(db.scalars(select(ReclassOverride).where(ReclassOverride.engagement_id == engagement.id).order_by(ReclassOverride.id)).all())


def _override_payload(row: ReclassOverride) -> dict[str, Any]:
    return {"id": row.id, "rule": row.rule, "ledger_account_id": row.ledger_account_id, "reason": row.reason, "created_by_user_id": row.created_by_user_id, "created_at": _utc(row.created_at)}


@router.get("/engagements/{engagement_id}/financials/reclass-overrides")
def list_reclass_overrides(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return [_override_payload(row) for row in _overrides(db, engagement)]


@router.post("/engagements/{engagement_id}/financials/reclass-overrides", status_code=status.HTTP_201_CREATED)
def create_reclass_override(engagement_id: int, payload: ReclassOverrideInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Switch one engine reclassification off for one ledger; the reason is required."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    pack = _pack(db, engagement)
    rules = {rule["code"] for rule in pack.reclassifications} | ({pack.current_maturity["code"]} if pack.current_maturity else set())
    if payload.rule not in rules:
        raise HTTPException(status_code=422, detail=f"'{payload.rule}' is not a reclassification in {pack.pack}")
    if payload.ledger_account_id not in _accounts(db, engagement):
        raise HTTPException(status_code=404, detail="Ledger account not found")
    if any(o.rule == payload.rule and o.ledger_account_id == payload.ledger_account_id for o in _overrides(db, engagement)):
        raise HTTPException(status_code=409, detail="This reclassification is already switched off")
    row = ReclassOverride(organization_id=engagement.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, rule=payload.rule, ledger_account_id=payload.ledger_account_id, reason=payload.reason.strip(), created_by_user_id=current_user.id)
    db.add(row)
    db.flush()
    _log(db, current_user, engagement, "financials.reclass.switched_off", "fs_reclass_override", row.id, {"rule": row.rule, "ledger_account_id": row.ledger_account_id, "reason": row.reason})
    db.commit()
    return _override_payload(row)


@router.delete("/engagements/{engagement_id}/financials/reclass-overrides/{override_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_reclass_override(engagement_id: int, override_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = next((o for o in _overrides(db, engagement) if o.id == override_id), None)
    if row is None:
        raise HTTPException(status_code=404, detail="Reclassification override not found")
    _log(db, current_user, engagement, "financials.reclass.switched_on", "fs_reclass_override", row.id, {"rule": row.rule, "ledger_account_id": row.ledger_account_id, "reason": row.reason})
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _prior_release(db: Session, engagement: Engagement) -> FinancialStatementDraft | None:
    prior_engagement = _prior_engagement(db, engagement)
    return db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.engagement_id == prior_engagement.id).order_by(FinancialStatementDraft.version.desc())) if prior_engagement else None


@router.get("/engagements/{engagement_id}/financials/prior-year")
def get_prior_year(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Where the comparatives check takes last year from: a released draft here, or uploaded signed figures."""
    engagement = _engagement(db, engagement_id, current_user)
    released = _prior_release(db, engagement)
    row = _saved_disclosures(db, engagement.id).get(PRIOR_YEAR_CODE)
    uploaded = {"filename": row.payload.get("filename"), "lines": len(row.payload["figures"]), "uploaded_at": _utc(row.updated_at)} if row else None
    return {"prior_release_version": released.version if released else None, "uploaded": uploaded, "source": "prior_release" if released else "signed_statements" if row else None}


@router.get("/engagements/{engagement_id}/financials/prior-year/template")
def prior_year_template(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return Response(content=prior_year.template(_pack(db, engagement)), media_type=XLSX, headers={"Content-Disposition": 'attachment; filename="last-year-figures-template.xlsx"'})


@router.post("/engagements/{engagement_id}/financials/prior-year", status_code=status.HTTP_201_CREATED)
def upload_prior_year(engagement_id: int, file: UploadFile = File(...), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Store last year's signed figures from the filled template; replaces any earlier upload."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    pack = _pack(db, engagement)
    try:
        figures = prior_year.parse(read_upload_limited(file, MAX_UPLOAD_BYTES), pack)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    row = _disclosure_row(db, engagement, PRIOR_YEAR_CODE)
    row.payload = {"figures": engine.jsonable(figures), "filename": (file.filename or "")[:255], "pack": pack.pack}
    row.status, row.updated_by_user_id = "confirmed", current_user.id
    db.flush()
    _log(db, current_user, engagement, "financials.prior_year.uploaded", "fs_disclosure", row.id, {"filename": row.payload["filename"], "lines": len(figures)})
    db.commit()
    return get_prior_year(engagement_id, db, current_user)


@router.delete("/engagements/{engagement_id}/financials/prior-year", status_code=status.HTTP_204_NO_CONTENT)
def delete_prior_year(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = _saved_disclosures(db, engagement.id).get(PRIOR_YEAR_CODE)
    if row is None:
        raise HTTPException(status_code=404, detail="No figures uploaded")
    _log(db, current_user, engagement, "financials.prior_year.removed", "fs_disclosure", row.id, {"filename": row.payload.get("filename")})
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


def _build(db: Session, engagement: Engagement, include_proposed: bool) -> dict[str, Any]:
    year = _year(engagement)
    pack = _pack(db, engagement)
    dataset = _dataset_for_engagement(db, engagement)
    adjustments = db.scalars(select(Adjustment).where(Adjustment.engagement_id == engagement.id).order_by(Adjustment.id)).all()
    prior_release = _prior_release(db, engagement)
    saved = _saved_disclosures(db, engagement.id)
    uploaded = saved.get(PRIOR_YEAR_CODE)
    if prior_release:
        release = {**prior_release.statements, "result_fingerprint": prior_release.result_fingerprint}
    elif uploaded:
        release = prior_year.as_release(uploaded.payload["figures"], pack, engine.digest(uploaded.payload["figures"]))
    else:
        release = None
    return engine.build(
        accounts=[_account_payload(a) for a in _accounts(db, engagement).values()],
        snapshots=dataset["snapshots"],
        prior_snapshots=dataset["prior_snapshots"],
        mappings=_reviewed_codes(_mappings(db, engagement, year), pack),
        adjustments=[{"id": a.id, "kind": a.kind, "narration": a.narration, "lines": a.lines} for a in adjustments],
        pack=pack,
        include_proposed=include_proposed,
        disclosures={code: {"status": row.status, "payload": row.payload, "reason": row.reason} for code, row in saved.items() if code != PRIOR_YEAR_CODE},
        reclass_overrides=[{"rule": o.rule, "ledger_account_id": o.ledger_account_id, "reason": o.reason} for o in _overrides(db, engagement)],
        journals=[{"ledger_account_id": line["ledger_account_id"], "posting_date": entry["posting_date"], "side": line["side"], "amount": line["amount"]} for entry in dataset["journal_entries"] for line in entry["lines"]],
        period=(dataset["period_start"], dataset["period_end"]),
        prior_release=release,
    )


def _respond(db: Session, engagement: Engagement, statements: dict[str, Any], format: str, filename: str, version: str | None = None, approval: DraftApproval | None = None):
    if format == "xlsx":
        return Response(content=to_xlsx(statements), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    if format == "pdf":
        entity = db.get(Entity, engagement.entity_id)
        try:
            forms = formatpack.load(statements["pack"]["pack"]).forms
        except formatpack.FormatPackError:
            forms = {}
        meta = {"entity": entity.name, "constitution": entity.constitution, "period_end": (statements.get("period") or {}).get("end") or engagement.period_end, "version": version, "approval": _approval_payload(approval)}
        return Response(content=to_pdf(engine.jsonable(statements), meta, forms), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})
    return engine.jsonable(statements)


@router.get("/engagements/{engagement_id}/financials/statements", dependencies=[Depends(limit_heavy)])
def get_statements(engagement_id: int, include_proposed: bool = False, format: Format = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return _respond(db, engagement, _build(db, engagement, include_proposed), format, f"financial-statements-draft-{engagement.id}")


def _approval_payload(row: DraftApproval | None) -> dict[str, Any] | None:
    if row is None:
        return None
    return {"meeting": row.meeting, "approved_on": row.approved_on.isoformat(), "approvers": row.approvers, "note": row.note, "recorded_by_user_id": row.recorded_by_user_id, "recorded_at": _utc(row.created_at)}


def _approvals(db: Session, draft_ids: list[int]) -> dict[int, DraftApproval]:
    return {row.draft_id: row for row in db.scalars(select(DraftApproval).where(DraftApproval.draft_id.in_(draft_ids or [-1]))).all()}


def _draft_summary(row: FinancialStatementDraft, approval: DraftApproval | None = None) -> dict[str, Any]:
    return {"id": row.id, "version": row.version, "pack": f"{row.pack_id} {row.pack_version}", "pack_sha256": row.pack_sha256, "input_fingerprint": row.input_fingerprint, "result_fingerprint": row.result_fingerprint, "released_by_user_id": row.released_by_user_id, "created_at": _utc(row.created_at), "approval": _approval_payload(approval)}


@router.post("/engagements/{engagement_id}/financials/drafts", status_code=status.HTTP_201_CREATED)
def release_draft(engagement_id: int, response: Response, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Release the current statements as an immutable draft; every check must pass."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *APPROVER_ROLES)
    require_mutable_engagement(engagement)
    statements = _build(db, engagement, include_proposed=False)
    if not statements["ready"]:
        failing = [check["label"] for check in statements["checks"] if check["status"] == "fail"]
        raise HTTPException(status_code=409, detail={"message": "Release checks failing", "failing": failing})
    latest = db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.engagement_id == engagement.id).order_by(FinancialStatementDraft.version.desc()))
    if latest is not None and latest.input_fingerprint == statements["input_fingerprint"] and latest.result_fingerprint == statements["result_fingerprint"]:
        response.status_code = status.HTTP_200_OK
        return _draft_summary(latest)
    pack = statements["pack"]
    row = FinancialStatementDraft(organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, version=(latest.version + 1) if latest else 1, pack_id=pack["pack"], pack_version=pack["version"], pack_sha256=pack["sha256"], input_fingerprint=statements["input_fingerprint"], result_fingerprint=statements["result_fingerprint"], statements=engine.jsonable(statements), released_by_user_id=current_user.id)
    db.add(row)
    db.flush()
    _log(db, current_user, engagement, "financials.draft.released", "fs_draft", row.id, {"version": row.version, "pack": f"{row.pack_id} {row.pack_version}", "input_fingerprint": row.input_fingerprint, "result_fingerprint": row.result_fingerprint})
    db.commit()
    return _draft_summary(row)


@router.get("/engagements/{engagement_id}/financials/drafts")
def list_drafts(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(FinancialStatementDraft).where(FinancialStatementDraft.engagement_id == engagement.id).order_by(FinancialStatementDraft.version)).all()
    approvals = _approvals(db, [row.id for row in rows])
    return [_draft_summary(row, approvals.get(row.id)) for row in rows]


@router.get("/engagements/{engagement_id}/financials/drafts/compare")
def compare_drafts(engagement_id: int, from_id: int = Query(alias="from"), to_id: int = Query(alias="to"), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Line, note and check differences between two released drafts of this engagement."""
    engagement = _engagement(db, engagement_id, current_user)
    rows = {row.id: row for row in db.scalars(select(FinancialStatementDraft).where(FinancialStatementDraft.engagement_id == engagement.id, FinancialStatementDraft.id.in_([from_id, to_id]))).all()}
    if from_id not in rows or to_id not in rows:
        raise HTTPException(status_code=404, detail="Draft not found")
    before, after = rows[from_id], rows[to_id]
    return engine.jsonable({"from": _draft_summary(before), "to": _draft_summary(after), **compare.compare(before.statements, after.statements)})


@router.get("/engagements/{engagement_id}/financials/drafts/{draft_id}")
def get_draft(engagement_id: int, draft_id: int, format: Format = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    row = db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.id == draft_id, FinancialStatementDraft.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    approval = _approvals(db, [row.id]).get(row.id)
    if format != "json":
        return _respond(db, engagement, row.statements, format, f"financial-statements-v{row.version}-{engagement.id}", f"v{row.version}", approval)
    return {**_draft_summary(row, approval), "statements": row.statements}


def _draft(db: Session, engagement: Engagement, draft_id: int) -> FinancialStatementDraft:
    row = db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.id == draft_id, FinancialStatementDraft.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    return row


@router.post("/engagements/{engagement_id}/financials/drafts/{draft_id}/approval", status_code=status.HTTP_201_CREATED)
def record_approval(engagement_id: int, draft_id: int, payload: ApprovalInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Record that management adopted this released draft; its PDF then drops the draft banner."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *APPROVER_ROLES)
    require_mutable_engagement(engagement)
    draft = _draft(db, engagement, draft_id)
    if _approvals(db, [draft.id]):
        raise HTTPException(status_code=409, detail="This draft's approval is already recorded")
    approvers = [name.strip() for name in payload.approvers if name.strip()]
    if not approvers or any(len(name) > 200 for name in approvers):
        raise HTTPException(status_code=422, detail="Name who approved the statements")
    # A day of slack past UTC today: Indian evenings are already tomorrow in IST.
    if payload.approved_on < draft.created_at.date() or payload.approved_on > datetime.now(timezone.utc).date() + timedelta(days=1):
        raise HTTPException(status_code=422, detail="The approval date must fall between the draft's release and today")
    row = DraftApproval(organization_id=engagement.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, draft_id=draft.id, meeting=payload.meeting, approved_on=payload.approved_on, approvers=approvers, note=(payload.note or "").strip() or None, recorded_by_user_id=current_user.id)
    db.add(row)
    db.flush()
    _log(db, current_user, engagement, "financials.draft.approved", "fs_draft", draft.id, {"version": draft.version, "meeting": row.meeting, "approved_on": row.approved_on, "approvers": approvers})
    db.commit()
    return _draft_summary(draft, row)


@router.delete("/engagements/{engagement_id}/financials/drafts/{draft_id}/approval", status_code=status.HTTP_204_NO_CONTENT)
def delete_approval(engagement_id: int, draft_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Withdraw an approval recorded in error; the activity log keeps both entries."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *APPROVER_ROLES)
    require_mutable_engagement(engagement)
    draft = _draft(db, engagement, draft_id)
    row = _approvals(db, [draft.id]).get(draft.id)
    if row is None:
        raise HTTPException(status_code=404, detail="No approval recorded for this draft")
    _log(db, current_user, engagement, "financials.draft.approval_withdrawn", "fs_draft", draft.id, {"version": draft.version, "meeting": row.meeting, "approved_on": row.approved_on, "approvers": row.approvers})
    db.delete(row)
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
