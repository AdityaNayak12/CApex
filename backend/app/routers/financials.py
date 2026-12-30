"""Engagement-scoped draft financial statements API (docs/financial-statements-prd.md, docs/financial-statements-p2-plan.md)."""

from __future__ import annotations

import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response, status
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session, defer

from app import build_process, settings
from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.base import lock_row
from app.db.models import AccountMapping, AuditException, Entity, LedgerAccount, User
from app.db.session import get_db
from app.financials import captions, compare, disclosures, engine, formatpack, head_model
from app.financials.models import Adjustment, Disclosure, FinancialStatementDraft, HeadSuggestion, ReclassOverride
from app.financials.pdf import to_pdf
from app.financials.render import to_xlsx
from app.ingestion.datasets import dataset_summary
from app.jobs import enqueue_job
from app.jobs.models import BackgroundJob
from app.rendered_json import cached_json, encode, prepare
from app.routers.analytics import _dataset_for_engagement, _financial_year, _inputs_stamp, one_heavy_build_at_a_time
from app.routers.reconciliations import WRITE_ROLES, _engagement
from app.errors import public_detail
from app.clock import utcnow

router = APIRouter(tags=["financials"])

APPROVER_ROLES = ("admin", "partner", "manager")
REVIEWED_STATES = ("APPROVED", "REVIEWED")
SUGGEST_SECONDS = 25 * 60  # one run of the model, inside the job timeout; the page then offers the ledgers left
SUGGEST_BATCH = 10
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
Format = Literal["json", "xlsx", "pdf"]


class MappingInput(BaseModel):
    ledger_account_id: int
    line_code: str = Field(min_length=1, max_length=40)
    reason: str | None = Field(default=None, max_length=2000)


class BulkMappingInput(BaseModel):
    mappings: list[MappingInput] = Field(min_length=1, max_length=1000)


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


def _settled(mappings: dict[int, AccountMapping], pack: dict[str, Any]) -> set[int]:
    """Ledgers a suggestion must not map by itself: they have a head, or a person rejected the one they had."""
    return set(_reviewed_codes(mappings, pack)) | {ledger_id for ledger_id, row in mappings.items() if str(row.review_state).upper() == "REJECTED"}


def _prior_codes(db: Session, engagement: Engagement, year: int) -> dict[int, str]:
    rows = db.scalars(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.financial_year == year - 1,
        AccountMapping.line_code.is_not(None),
        func.upper(AccountMapping.review_state).in_(REVIEWED_STATES),
    ).order_by(AccountMapping.id)).all()
    return {row.ledger_account_id: row.line_code for row in rows}


def _set_mapping(db: Session, engagement: Engagement, year: int, pack: formatpack.FormatPack, own: dict[int, AccountMapping], account: LedgerAccount, code: str, source: str, user: User, reason: str | None) -> AccountMapping:
    """Set one ledger's head in `own`, the engagement's mappings by ledger. No query and no flush: a client can have 20,000 ledgers."""
    line = pack.line(code)
    mapping = own.get(account.id)
    if mapping is None:
        mapping = own[account.id] = AccountMapping(entity_id=engagement.entity_id, ledger_account_id=account.id, engagement_id=engagement.id, financial_year=year)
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
    return mapping


@router.get("/financials/format-packs")
def list_format_packs(current_user: User = Depends(get_current_user)):
    return [pack.summary() for pack in formatpack.all_packs()]


@router.get("/engagements/{engagement_id}/financials/mapping")
def get_mapping(engagement_id: int, request: Request, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every ledger in this year's trial balance with its mapping and the engine's suggestion."""
    engagement = _engagement(db, engagement_id, current_user)
    return cached_json(request, lambda: _mapping_stamp(db, engagement), lambda: mapping_body(db, engagement.id))


def prepare_mapping(db: Session, engagement: Engagement) -> None:
    prepare(lambda: _mapping_stamp(db, engagement), lambda: build_process.run(db, mapping_body, engagement.id))


def _mapping_stamp(db: Session, engagement: Engagement) -> str:
    modelled = db.execute(select(func.count(), func.max(HeadSuggestion.updated_at)).join(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id)).one()
    return engine.digest(["mapping", _books_stamp(db, engagement, _pack(db, engagement)), list(modelled)])


def mapping_body(db: Session, engagement_id: int) -> bytes:
    engagement = db.get(Engagement, engagement_id)
    return encode(_mapping_rows(db, engagement, _pack(db, engagement)))


def _books_stamp(db: Session, engagement: Engagement, pack: formatpack.FormatPack) -> list[Any]:
    """Identity of the books, ledgers and mappings, how the year resolved, and the statement format."""
    return [_inputs_stamp(db, engagement), dataset_summary(db, engagement.entity_id, _year(engagement), store=True), pack.sha256]


def _asked(account: LedgerAccount, pack: formatpack.FormatPack) -> str:
    return engine.digest([pack.pack, account.name, account.group_name, account.group_path, head_model.QUESTION])


def _model_heads(db: Session, engagement: Engagement, accounts: dict[int, LedgerAccount], pack: formatpack.FormatPack) -> dict[int, str | None]:
    """The model's answers for the ledgers as they are named and grouped now; None where it was not sure."""
    rows = db.scalars(select(HeadSuggestion).join(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id)).all()
    # A ledger mapped from an earlier answer keeps its mark, so the reviewer can still find it.
    mapped = set(db.scalars(select(AccountMapping.ledger_account_id).where(
        AccountMapping.entity_id == engagement.entity_id, AccountMapping.financial_year == _year(engagement), AccountMapping.mapping_source == "model",
    ))) if rows else set()
    return {row.ledger_account_id: row.line_code for row in rows if row.ledger_account_id in mapped or row.asked == _asked(accounts[row.ledger_account_id], pack)}


def _suggestion(account: LedgerAccount, pack: formatpack.FormatPack, prior_code: str | None, modelled: dict[int, str | None]) -> tuple[str | None, str]:
    """The rules' suggestion, else the model's. The one-click accept takes only the rules'; a run of the model maps its own heads."""
    code, source = engine.suggest_line(_account_payload(account), pack, prior_code)
    if source == "none" and account.id in modelled:
        return modelled[account.id], "model" if modelled[account.id] else "model_unsure"
    return code, source


def _mapping_rows(db: Session, engagement: Engagement, pack: formatpack.FormatPack) -> dict[str, Any]:
    year = _year(engagement)
    accounts = _accounts(db, engagement)
    dataset = _dataset_for_engagement(db, engagement, with_lines=False)
    closing: dict[int, Any] = {}
    for snap in dataset["snapshots"]:
        closing[snap["ledger_account_id"]] = closing.get(snap["ledger_account_id"], 0) + snap["closing_balance"]
    prior_ids = {snap["ledger_account_id"] for snap in dataset["prior_snapshots"] or ()}
    mappings = _mappings(db, engagement, year)
    prior = _prior_codes(db, engagement, year)
    modelled = _model_heads(db, engagement, accounts, pack)
    rows = []
    for ledger_id in sorted(closing, key=lambda i: accounts[i].name if i in accounts else ""):
        account = accounts.get(ledger_id)
        if account is None:
            continue
        code, source = _suggestion(account, pack, prior.get(ledger_id), modelled)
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


def _confirm_mappings(db: Session, engagement: Engagement, items: list[MappingInput], user: User) -> list[AccountMapping]:
    """Save reviewed heads; every item is checked before any is written. The caller commits."""
    require_role(user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    year = _year(engagement)
    pack = _pack(db, engagement)
    accounts = _accounts(db, engagement)
    prior = _prior_codes(db, engagement, year)
    modelled = _model_heads(db, engagement, accounts, pack)
    checked = []
    for item in items:
        if item.line_code not in pack.line_items:
            raise HTTPException(status_code=422, detail=f"'{item.line_code}' is not a line item in {pack.pack} {pack.version}")
        account = accounts.get(item.ledger_account_id)
        if account is None:
            raise HTTPException(status_code=404, detail="Ledger account not found")
        suggested, source = _suggestion(account, pack, prior.get(account.id), modelled)
        if suggested and source != "model" and item.line_code != suggested and not (item.reason or "").strip():
            raise HTTPException(status_code=422, detail="A reason is required when the head differs from the suggestion")
        checked.append((item, account, suggested, source))
    own = {row.ledger_account_id: row for row in db.scalars(select(AccountMapping).where(
        AccountMapping.entity_id == engagement.entity_id,
        AccountMapping.engagement_id == engagement.id,
        AccountMapping.financial_year == year,
        AccountMapping.ledger_account_id.in_([item.ledger_account_id for item in items]),
    ))}
    saved = [_set_mapping(db, engagement, year, pack, own, account, item.line_code, "manual" if item.line_code != suggested else "model" if source == "model" else "suggestion", user, item.reason) for item, account, suggested, source in checked]
    db.flush()  # the log below needs the ids
    for (item, account, suggested, source), mapping in zip(checked, saved):
        _log(db, user, engagement, "financials.mapping.confirmed", "account_mapping", mapping.id, {"ledger_account_id": account.id, "line_code": item.line_code, "suggested": suggested, "suggestion_source": source, "reason": item.reason})
    return saved


@router.put("/engagements/{engagement_id}/financials/mapping")
def put_mapping(engagement_id: int, payload: MappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    [mapping] = _confirm_mappings(db, engagement, [payload], current_user)
    db.commit()
    return {"ledger_account_id": mapping.ledger_account_id, "line_code": mapping.line_code, "review_state": mapping.review_state}


@router.put("/engagements/{engagement_id}/financials/mapping/bulk")
def put_mappings(engagement_id: int, payload: BulkMappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Save the heads a reviewer picked for several ledgers at once, whatever the suggestion source."""
    engagement = _engagement(db, engagement_id, current_user)
    saved = _confirm_mappings(db, engagement, payload.mappings, current_user)
    db.commit()
    return {"saved": len(saved)}


@router.post("/engagements/{engagement_id}/financials/mapping/accept")
def accept_suggestions(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Map every ledger without a head to its suggested one, whatever gave it. The pages call this on opening: nobody
    confirms suggestions one by one. A head already saved stays, and a ledger whose head was rejected waits for a person."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    lock_row(db, Engagement, engagement.id)  # two open pages must not map the same ledger twice
    require_mutable_engagement(engagement)
    year = _year(engagement)
    pack = _pack(db, engagement)
    accounts = _accounts(db, engagement)
    in_tb = {snap["ledger_account_id"] for snap in _dataset_for_engagement(db, engagement, with_lines=False)["snapshots"]}
    mappings = _mappings(db, engagement, year)
    own = {ledger_id: row for ledger_id, row in mappings.items() if row.engagement_id == engagement.id}
    prior = _prior_codes(db, engagement, year)
    modelled = _model_heads(db, engagement, accounts, pack)
    accepted = []
    for ledger_id in sorted((in_tb & set(accounts)) - _settled(mappings, pack)):
        code, source = _suggestion(accounts[ledger_id], pack, prior.get(ledger_id), modelled)
        if code:
            _set_mapping(db, engagement, year, pack, own, accounts[ledger_id], code, source, current_user, None)
            accepted.append({"ledger_account_id": ledger_id, "line_code": code, "source": source})
    if accepted:
        _log(db, current_user, engagement, "financials.mapping.bulk_accepted", "engagement", engagement.id, {"automatic": True, "sources": Counter(row["source"] for row in accepted), "count": len(accepted)})
    db.commit()
    return {"accepted": accepted}


def _running_suggestions(db: Session, engagement: Engagement) -> str | None:
    return db.scalar(select(BackgroundJob.id).where(
        BackgroundJob.entity_id == engagement.entity_id, BackgroundJob.kind == "head_suggestions", BackgroundJob.status.in_(("queued", "running")),
    ).order_by(BackgroundJob.created_at.desc()))


@router.get("/engagements/{engagement_id}/financials/mapping/suggest")
def get_head_suggester(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Whether this server has the suggestion model, and the run to follow if one is going."""
    job_id = _running_suggestions(db, _engagement(db, engagement_id, current_user))
    return {"available": settings.head_model_url() is not None, "status_url": f"/jobs/{job_id}" if job_id else None}


@router.post("/engagements/{engagement_id}/financials/mapping/suggest", status_code=status.HTTP_202_ACCEPTED, dependencies=[Depends(limit_heavy)])
def start_head_suggestions(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Map the ledgers no rule covers with the small model's heads, in the background. They stay marked as the model's."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    _pack(db, engagement)
    if settings.head_model_url() is None:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="The suggestion model is not set up on this server.")
    if job_id := _running_suggestions(db, engagement):
        return JSONResponse(status_code=status.HTTP_202_ACCEPTED, content={"job_id": job_id, "status_url": f"/jobs/{job_id}"})
    return enqueue_job(db, kind="head_suggestions", user=current_user, entity=db.get(Entity, engagement.entity_id), params={"engagement_id": engagement.id})


def suggest_heads(db: Session, user: User, engagement_id: int) -> dict[str, int]:
    """The background job. Each batch of answers is saved and mapped at once, so a run cut short keeps what it has."""
    engagement = _engagement(db, engagement_id, user)
    pack = _pack(db, engagement)
    accounts = _accounts(db, engagement)
    rows = _mapping_rows(db, engagement, pack)["rows"]
    paths = {row["ledger_account_id"]: tuple(captions.group_path(_account_payload(accounts[row["ledger_account_id"]]))) for row in rows}
    grouped: dict[tuple[str, ...], list[int]] = defaultdict(list)
    for ledger_id, path in paths.items():
        if path:
            grouped[path].append(ledger_id)
    waiting = [
        {**_account_payload(accounts[ledger_id]), "closing_balance": Decimal(row["closing_balance"]), "asked": _asked(accounts[ledger_id], pack),
         "group_ledgers": [accounts[other].name for other in grouped[paths[ledger_id]][:head_model.GROUP_LEDGERS + 1] if other != ledger_id]}
        for row in rows if (ledger_id := row["ledger_account_id"]) and row["suggestion_source"] == "none" and row["line_code"] is None
    ]
    waiting.sort(key=lambda ledger: -abs(ledger["closing_balance"]))  # the largest first, in case time runs out
    db.commit()  # hold no connection while the model works
    deadline = time.monotonic() + SUGGEST_SECONDS
    done = unsure = mapped = 0
    stopped = None
    try:
        if waiting:
            head_model.wait_until_ready()
        while done < len(waiting) and time.monotonic() < deadline:
            batch = waiting[done:done + SUGGEST_BATCH]
            codes = [head_model.suggest(pack, ledger) for ledger in batch]
            for ledger, code in zip(batch, codes):
                db.merge(HeadSuggestion(ledger_account_id=ledger["id"], asked=ledger["asked"], line_code=code, updated_at=utcnow()))
            db.flush()
            settled = _settled(_mappings(db, engagement, _year(engagement)), pack)  # read again: heads are saved by hand while the model works
            heads = [MappingInput(ledger_account_id=ledger["id"], line_code=code) for ledger, code in zip(batch, codes) if code and ledger["id"] not in settled]
            _confirm_mappings(db, engagement, heads, user)
            db.commit()
            mapped += len(heads)
            done += len(batch)
            unsure += codes.count(None)
    except head_model.HeadModelUnavailable as exc:
        stopped = exc
    if stopped:
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail=str(stopped)) from stopped
    return {"mapped": mapped, "unsure": unsure, "left": len(waiting) - done}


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


def _prior_release(db: Session, engagement: Engagement, *columns: Any) -> Any:
    """These columns of last year's latest released draft; `statements` alone can be 13 MB, so ask only for what is used."""
    prior = _prior_engagement(db, engagement)
    return db.execute(select(*columns).where(FinancialStatementDraft.engagement_id == prior.id).order_by(FinancialStatementDraft.version.desc()).limit(1)).first() if prior else None


def _statements_stamp(db: Session, engagement: Engagement, include_proposed: bool) -> str:
    """Identity of everything `_build` reads. Give `_build` a new input and it must be added here too."""
    def rows(*columns: Any) -> list[list[Any]]:  # columns, not objects: the session would hand back objects it already read
        model = columns[0].class_
        return [list(row) for row in db.execute(select(*columns).where(model.engagement_id == engagement.id).order_by(model.id)).all()]

    prior_release = _prior_release(db, engagement, FinancialStatementDraft.id, FinancialStatementDraft.result_fingerprint)
    return engine.digest([
        "statements", include_proposed, _books_stamp(db, engagement, _pack(db, engagement)),
        rows(Adjustment.id, Adjustment.kind, Adjustment.narration, Adjustment.lines),
        rows(Disclosure.form_code, Disclosure.status, Disclosure.payload, Disclosure.reason),
        rows(ReclassOverride.rule, ReclassOverride.ledger_account_id, ReclassOverride.reason),
        list(prior_release) if prior_release else None,
    ])


@one_heavy_build_at_a_time
def _build(db: Session, engagement: Engagement, include_proposed: bool) -> dict[str, Any]:
    year = _year(engagement)
    pack = _pack(db, engagement)
    dataset = _dataset_for_engagement(db, engagement)
    adjustments = db.scalars(select(Adjustment).where(Adjustment.engagement_id == engagement.id).order_by(Adjustment.id)).all()
    prior_release = _prior_release(db, engagement, FinancialStatementDraft.statements, FinancialStatementDraft.result_fingerprint)
    return engine.build(
        accounts=[_account_payload(a) for a in _accounts(db, engagement).values()],
        snapshots=dataset["snapshots"],
        prior_snapshots=dataset["prior_snapshots"],
        mappings=_reviewed_codes(_mappings(db, engagement, year), pack),
        adjustments=[{"id": a.id, "kind": a.kind, "narration": a.narration, "lines": a.lines} for a in adjustments],
        pack=pack,
        include_proposed=include_proposed,
        disclosures={code: {"status": row.status, "payload": row.payload, "reason": row.reason} for code, row in _saved_disclosures(db, engagement.id).items()},
        reclass_overrides=[{"rule": o.rule, "ledger_account_id": o.ledger_account_id, "reason": o.reason} for o in _overrides(db, engagement)],
        journals=[
            {"posting_date": entry["posting_date"], **{key: line[key] for key in ("ledger_account_id", "side", "amount", "customer", "supplier", "due_date")}}
            for entry in dataset["journal_entries"] for line in entry["lines"]
        ],
        period=(dataset["period_start"], dataset["period_end"]),
        prior_release={**prior_release.statements, "result_fingerprint": prior_release.result_fingerprint} if prior_release else None,
    )


def _file(db: Session, engagement: Engagement, statements: dict[str, Any], format: str, filename: str, version: str | None = None) -> Response:
    entity = db.get(Entity, engagement.entity_id)
    try:
        forms = formatpack.load(statements["pack"]["pack"]).forms
    except formatpack.FormatPackError:
        forms = {}
    meta = {"entity": entity.name, "constitution": entity.constitution, "period_end": (statements.get("period") or {}).get("end") or engagement.period_end, "version": version}
    if format == "xlsx":
        return Response(content=to_xlsx(statements, meta, forms), media_type=XLSX, headers={"Content-Disposition": f'attachment; filename="{filename}.xlsx"'})
    return Response(content=to_pdf(engine.jsonable(statements), meta, forms), media_type="application/pdf", headers={"Content-Disposition": f'attachment; filename="{filename}.pdf"'})


def _statements_json(statements: dict[str, Any]) -> dict[str, Any]:
    """Without the adjusted trial balance: a third of the size, and only the Excel, PDF and saved drafts use it."""
    return engine.jsonable({key: value for key, value in statements.items() if key != "adjusted_trial_balance"})


@router.get("/engagements/{engagement_id}/financials/statements", dependencies=[Depends(limit_heavy)])
def get_statements(engagement_id: int, request: Request, include_proposed: bool = False, format: Format = "json", db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    if format == "json":
        return cached_json(request, lambda: _statements_stamp(db, engagement, include_proposed), lambda: build_process.run(db, statements_body, engagement.id, include_proposed))
    return build_process.run(db, statements_file, engagement.id, include_proposed, format)


def prepare_statements(db: Session, engagement: Engagement) -> None:
    prepare(lambda: _statements_stamp(db, engagement, False), lambda: build_process.run(db, statements_body, engagement.id, False))


def statements_body(db: Session, engagement_id: int, include_proposed: bool) -> bytes:
    """Runs in the build process."""
    return encode(_statements_json(_build(db, db.get(Engagement, engagement_id), include_proposed)))


def statements_file(db: Session, engagement_id: int, include_proposed: bool, format: str) -> Response:
    """Runs in the build process."""
    engagement = db.get(Engagement, engagement_id)
    return _file(db, engagement, _build(db, engagement, include_proposed), format, f"financial-statements-draft-{engagement.id}")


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
    rows = db.scalars(select(FinancialStatementDraft).options(defer(FinancialStatementDraft.statements)).where(FinancialStatementDraft.engagement_id == engagement.id).order_by(FinancialStatementDraft.version)).all()
    return [_draft_summary(row) for row in rows]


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
    row = db.scalar(select(FinancialStatementDraft).options(defer(FinancialStatementDraft.statements)).where(FinancialStatementDraft.id == draft_id, FinancialStatementDraft.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="Draft not found")
    if format != "json":
        return build_process.run(db, draft_file, row.id, format)
    return {**_draft_summary(row), "statements": row.statements}


def draft_file(db: Session, draft_id: int, format: str) -> Response:
    """Runs in the build process."""
    row = db.get(FinancialStatementDraft, draft_id)
    return _file(db, db.get(Engagement, row.engagement_id), row.statements, format, f"financial-statements-v{row.version}-{row.engagement_id}", f"v{row.version}")
