"""Engagement-scoped draft financial statements API (PRD docs/financial-statements-prd.md, P1)."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.planning import Engagement
from app.auth.security import get_current_user
from app.db.models import AccountMapping, AuditException, LedgerAccount, User
from app.db.session import get_db
from app.financials import engine, formatpack
from app.financials.models import Adjustment, FinancialStatementDraft
from app.financials.render import to_xlsx
from app.routers.analytics import _dataset_for_engagement, _financial_year
from app.routers.reconciliations import WRITE_ROLES, _engagement

router = APIRouter(tags=["financials"])

APPROVER_ROLES = ("admin", "partner", "manager")
REVIEWED_STATES = ("APPROVED", "REVIEWED")
BULK_SOURCES = {"carry_forward", "reserved_group"}
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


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


class AdjustmentPatch(BaseModel):
    kind: Literal["proposed", "agreed", "reclassification", "passed"] | None = None
    narration: str | None = Field(default=None, min_length=1, max_length=1000)
    lines: list[AdjustmentLineInput] | None = None


def _utc(value: datetime | None) -> str | None:
    # Stored naive in UTC; say so, or browsers read it as local time.
    return value.replace(tzinfo=timezone.utc).isoformat() if value else None


def _pack() -> formatpack.FormatPack:
    # shortcut: every engagement uses Schedule III Division I; per-entity pack choice arrives with the NCE pack (P2).
    return formatpack.load(formatpack.DEFAULT_PACK)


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
    line = _pack().line(code)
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
    mapping.schedule = "Schedule III"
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
    pack = _pack()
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
    pack = _pack()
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
    pack = _pack()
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
        engine.validate_adjustment_lines(cleaned, _pack())
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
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


def _build(db: Session, engagement: Engagement, include_proposed: bool) -> dict[str, Any]:
    year = _year(engagement)
    pack = _pack()
    dataset = _dataset_for_engagement(db, engagement)
    adjustments = db.scalars(select(Adjustment).where(Adjustment.engagement_id == engagement.id).order_by(Adjustment.id)).all()
    return engine.build(
        accounts=[_account_payload(a) for a in _accounts(db, engagement).values()],
        snapshots=dataset["snapshots"],
        prior_snapshots=dataset["prior_snapshots"],
        mappings=_reviewed_codes(_mappings(db, engagement, year), pack),
        adjustments=[{"id": a.id, "kind": a.kind, "narration": a.narration, "lines": a.lines} for a in adjustments],
        pack=pack,
        include_proposed=include_proposed,
    )


def _respond(statements: dict[str, Any], format: str, filename: str):
    if format == "xlsx":
        return Response(content=to_xlsx(statements), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    return engine.jsonable(statements)


@router.get("/engagements/{engagement_id}/financials/statements")
def get_statements(engagement_id: int, include_proposed: bool = False, format: Literal["json", "xlsx"] = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return _respond(_build(db, engagement, include_proposed), format, f"financial-statements-draft-{engagement.id}")


def _draft_summary(row: FinancialStatementDraft) -> dict[str, Any]:
    return {"id": row.id, "version": row.version, "pack": f"{row.pack_id} {row.pack_version}", "pack_sha256": row.pack_sha256, "input_fingerprint": row.input_fingerprint, "result_fingerprint": row.result_fingerprint, "released_by_user_id": row.released_by_user_id, "created_at": _utc(row.created_at)}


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
    return [_draft_summary(row) for row in rows]


@router.get("/engagements/{engagement_id}/financials/drafts/{draft_id}")
def get_draft(engagement_id: int, draft_id: int, format: Literal["json", "xlsx"] = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    row = db.scalar(select(FinancialStatementDraft).where(FinancialStatementDraft.id == draft_id, FinancialStatementDraft.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    if format == "xlsx":
        return _respond(row.statements, format, f"financial-statements-v{row.version}-{engagement.id}")
    return {**_draft_summary(row), "statements": row.statements}
