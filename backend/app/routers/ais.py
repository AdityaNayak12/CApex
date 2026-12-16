"""AIS reconciliation API (engagement-scoped): upload (M1), mapping and party links (M2), runs and exceptions (M4)."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ais import classify, parties, service
from app.ais.matching import _canonical, load_config, reconcile
from app.ais.models import AisCategoryMapping, AisException, AisPartyLink, AisRun, AisSource
from app.ais.parsers.pdf_parser import parse_ais_pdf
from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.audit.next_steps import request_documents
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.clock import utcnow
from app.db.models import AuditException, Entity, LedgerAccount, User
from app.db.session import get_db
from app.errors import public_detail
from app.financials.engine import jsonable
from app.gstin import mask_pan
from app.ingestion.limits import MAX_UPLOAD_BYTES, read_upload_limited
from app.ingestion.source_common import AdapterValidationError
from app.routers.reconciliations import WRITE_ROLES, _engagement

router = APIRouter(tags=["ais"])


def _fy_label(start: date) -> str:
    year = start.year if start.month >= 4 else start.year - 1
    return f"{year}-{(year + 1) % 100:02d}"


def _summary(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    """Active rows and amount by category, then information code."""
    out: dict[str, dict[str, Any]] = defaultdict(lambda: {"rows": 0, "amount": Decimal("0"), "codes": defaultdict(lambda: {"rows": 0, "amount": Decimal("0")})})
    for row in rows:
        if row.get("status") != "Active":
            continue
        amount = Decimal(str(row["modified_value"] if row.get("modified_value") is not None else row["reported_value"]))
        category, code = out[row["category"]], out[row["category"]]["codes"][row["info_code"]]
        category["rows"] += 1
        category["amount"] += amount
        code["rows"] += 1
        code["amount"] += amount
    return {key: {**value, "codes": dict(sorted(value["codes"].items()))} for key, value in sorted(out.items())}


def _source_payload(row: AisSource) -> dict[str, Any]:
    meta = dict(row.meta or {})
    meta["pan"] = mask_pan(meta.get("pan"))
    return jsonable({
        "id": row.id, "fy": row.fy, "as_of": row.as_of, "original_filename": row.original_filename, "content_sha256": row.content_sha256,
        "parser_version": row.parser_version, "row_count": row.row_count, "meta": meta, "summary": _summary(row.rows), "created_at": row.created_at,
    })


@router.post("/engagements/{engagement_id}/ais/sources", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def upload_source(engagement_id: int, response: Response, file: UploadFile = File(...), password: str | None = Form(None), db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """The AIS PDF from the Compliance Portal and its password (PAN in lower case + DDMMYYYY), used once and not stored."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    try:
        content = read_upload_limited(file, MAX_UPLOAD_BYTES)
    except ValueError as exc:
        raise HTTPException(status_code=413, detail=public_detail(exc)) from exc
    sha = hashlib.sha256(content).hexdigest()
    existing = db.scalar(select(AisSource).where(AisSource.engagement_id == engagement.id, AisSource.content_sha256 == sha))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _source_payload(existing)
    if (file.filename or "").lower().endswith(".json"):
        raise HTTPException(status_code=422, detail="Upload the AIS PDF. The AIS JSON download is encrypted for the department's offline utility and CAPEX does not read it.")
    try:
        parsed = parse_ais_pdf(content, password)
    except AdapterValidationError as exc:
        raise HTTPException(status_code=422, detail=public_detail(exc)) from exc
    meta, rows = parsed["meta"], parsed["rows"]
    entity = db.get(Entity, engagement.entity_id)
    if not entity.pan:
        raise HTTPException(status_code=422, detail="Set the client's PAN on the entity before uploading its AIS.")
    if meta["pan"] != entity.pan:
        raise HTTPException(status_code=422, detail=f"This AIS is for PAN {mask_pan(meta['pan'])}, not the client's PAN {mask_pan(entity.pan)}.")
    if engagement.period_start and meta["fy"] != _fy_label(engagement.period_start):
        raise HTTPException(status_code=422, detail=f"This AIS is for FY {meta['fy']}; the engagement covers FY {_fy_label(engagement.period_start)}.")
    source = AisSource(
        organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, fy=meta["fy"], as_of=meta["as_of"],
        original_filename=file.filename or "ais.pdf", content_sha256=sha, parser_version=meta["parser_version"], row_count=len(rows),
        rows=jsonable(rows), meta=jsonable(meta), raw_evidence=content, uploaded_by_user_id=current_user.id,
    )
    db.add(source)
    db.flush()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                    action="ais.source.uploaded", object_type="ais_source", object_id=source.id,
                    metadata={"rows": len(rows), "sha256": sha, "fy": meta["fy"], "as_of": meta["as_of"].isoformat(), "parser_version": meta["parser_version"], "warnings": len(meta["warnings"])})
    db.commit()
    return _source_payload(source)


@router.get("/engagements/{engagement_id}/ais/sources")
def list_sources(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every uploaded AIS version, newest generation first."""
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(AisSource).where(AisSource.engagement_id == engagement.id).order_by(AisSource.as_of.desc(), AisSource.id.desc())).all()
    return [_source_payload(row) for row in rows]


# --- M2: category mapping and party resolution -------------------------------------------------


def _latest_source(db: Session, engagement) -> AisSource:
    row = db.scalar(select(AisSource).where(AisSource.engagement_id == engagement.id).order_by(AisSource.as_of.desc(), AisSource.id.desc()))
    if row is None:
        raise HTTPException(status_code=404, detail="Upload the client's AIS first.")
    return row


def _ledgers(db: Session, engagement) -> list[LedgerAccount]:
    return db.scalars(select(LedgerAccount).where(LedgerAccount.entity_id == engagement.entity_id).order_by(LedgerAccount.name, LedgerAccount.id)).all()


def _ledger_payload(ledger: LedgerAccount) -> dict[str, Any]:
    return {"id": ledger.id, "name": ledger.name, "group_name": ledger.group_name}


@router.get("/engagements/{engagement_id}/ais/mappings")
def get_mappings(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Categories in the latest AIS with their confirmed ledgers, or the suggested ones until someone confirms."""
    engagement = _engagement(db, engagement_id, current_user)
    source = _latest_source(db, engagement)
    ledgers = _ledgers(db, engagement)
    confirmed = {row.category: row for row in db.scalars(select(AisCategoryMapping).where(AisCategoryMapping.entity_id == engagement.entity_id))}
    result = []
    for category, totals in _summary(source.rows).items():
        spec = parties.category_spec(category)
        row = confirmed.get(category)
        result.append(jsonable({
            "category": category, "label": spec["label"], "grain": spec["grain"], "reconcile": spec["reconcile"],
            "ais_rows": totals["rows"], "ais_amount": totals["amount"], "codes": sorted(totals["codes"]),
            "ledger_account_ids": row.ledger_account_ids if row else (parties.suggest_ledgers(category, ledgers) if spec["reconcile"] else []),
            "status": "confirmed" if row else ("suggested" if spec["reconcile"] else "info_only"),
            "rationale": row.rationale if row else None, "confirmed_at": row.confirmed_at if row else None,
        }))
    return {"source_id": source.id, "categories_version": parties.categories()["version"], "categories": result, "ledgers": [_ledger_payload(l) for l in ledgers]}


class CategoryMappingItem(BaseModel):
    category: str
    ledger_account_ids: list[int] = Field(max_length=500)


class CategoryMappingInput(BaseModel):
    mappings: list[CategoryMappingItem] = Field(min_length=1, max_length=50)
    rationale: str = Field(min_length=3, max_length=2000)


@router.put("/engagements/{engagement_id}/ais/mappings")
def put_mappings(engagement_id: int, payload: CategoryMappingInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Confirm or override one or more categories' ledgers in one step; carries to later years."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    known = parties.categories()["categories"]
    ledger_ids = {l.id for l in _ledgers(db, engagement)}
    existing = {row.category: row for row in db.scalars(select(AisCategoryMapping).where(AisCategoryMapping.entity_id == engagement.entity_id))}
    for item in payload.mappings:
        if item.category not in known or not known[item.category]["reconcile"]:
            raise HTTPException(status_code=422, detail=f"{item.category} is not a category that is reconciled against ledgers.")
        if not set(item.ledger_account_ids) <= ledger_ids:
            raise HTTPException(status_code=404, detail="Ledger not found")
    for item in payload.mappings:
        row = existing.get(item.category)
        before = row.ledger_account_ids if row else None
        if row is None:
            row = AisCategoryMapping(organization_id=current_user.organization_id, entity_id=engagement.entity_id, category=item.category)
            db.add(row)
        row.ledger_account_ids, row.rationale = sorted(set(item.ledger_account_ids)), payload.rationale
        row.confirmed_by_user_id, row.confirmed_at = current_user.id, utcnow()
        db.flush()
        append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                        action="ais.category_mapping.confirmed", object_type="ais_category_mapping", object_id=row.id,
                        metadata={"category": item.category, "before": before, "after": row.ledger_account_ids, "rationale": payload.rationale})
    db.commit()
    return get_mappings(engagement_id, db, current_user)


def _links(db: Session, engagement) -> dict[str, AisPartyLink]:
    return {row.counterparty_key: row for row in db.scalars(select(AisPartyLink).where(AisPartyLink.entity_id == engagement.entity_id))}


@router.get("/engagements/{engagement_id}/ais/party-links")
def get_party_links(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Every counterparty in the latest AIS's party-level categories, resolved to a ledger or awaiting confirmation."""
    engagement = _engagement(db, engagement_id, current_user)
    source = _latest_source(db, engagement)
    ledgers = _ledgers(db, engagement)
    names = {l.id: l.name for l in ledgers}
    links = {key: {"ledger_id": row.ledger_account_id, "method": row.method} for key, row in _links(db, engagement).items()}
    result = []
    for key, item in sorted(parties.counterparties(source.rows).items(), key=lambda kv: (-kv[1]["amount"], kv[0])):
        resolution = parties.resolve(key, item["name"], ledgers, links)
        kind, _, value = key.partition(":")
        result.append(jsonable({
            "counterparty_id": parties.counterparty_id(key), "name": item["name"], "id_type": kind,
            "id_masked": mask_pan(value) if kind == "PAN" else value, "categories": item["categories"], "rows": item["rows"], "amount": item["amount"],
            **resolution, "ledger_name": names.get(resolution["ledger_id"]),
            "candidates": [{**c, "name": names.get(c["ledger_id"])} for c in resolution["candidates"]],
        }))
    return {"source_id": source.id, "counterparties": result, "ledgers": [_ledger_payload(l) for l in ledgers]}


class PartyLinkItem(BaseModel):
    counterparty_id: str = Field(min_length=16, max_length=16)
    ledger_account_id: int | None = None


class PartyLinkInput(BaseModel):
    links: list[PartyLinkItem] = Field(min_length=1, max_length=1000)
    rationale: str = Field(min_length=3, max_length=2000)


@router.put("/engagements/{engagement_id}/ais/party-links")
def put_party_links(engagement_id: int, payload: PartyLinkInput, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Confirm review-only links (or link to no ledger) in bulk; a PAN or GSTIN match needs no link."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    keys = {parties.counterparty_id(key): key for key in parties.counterparties(_latest_source(db, engagement).rows)}
    ledgers = {l.id: l for l in _ledgers(db, engagement)}
    existing = _links(db, engagement)
    for item in payload.links:
        if item.counterparty_id not in keys:
            raise HTTPException(status_code=404, detail="Counterparty not found in the latest AIS")
        if item.ledger_account_id is not None and item.ledger_account_id not in ledgers:
            raise HTTPException(status_code=404, detail="Ledger not found")
    for item in payload.links:
        key = keys[item.counterparty_id]
        row = existing.get(key)
        before = row.ledger_account_id if row else None
        if row is None:
            row = AisPartyLink(organization_id=current_user.organization_id, entity_id=engagement.entity_id, counterparty_key=key)
            db.add(row)
            existing[key] = row
        row.ledger_account_id, row.method, row.rationale = item.ledger_account_id, "manual", payload.rationale
        row.confirmed_by_user_id, row.confirmed_at = current_user.id, utcnow()
        db.flush()
        append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                        action="ais.party_link.confirmed", object_type="ais_party_link", object_id=row.id,
                        metadata={"counterparty": item.counterparty_id, "before": before, "after": item.ledger_account_id, "rationale": payload.rationale})
    db.commit()
    return get_party_links(engagement_id, db, current_user)


# --- M4: runs ----------------------------------------------------------------------------------

# Differences a reviewer must see in the findings list, not only on the AIS page.
FINDING_CODES = {"NOT_IN_BOOKS": "error", "AMOUNT_DIFF": "warning"}


def _exception_payload(row: AisException) -> dict[str, Any]:
    return jsonable({
        "id": row.id, "run_id": row.run_id, "code": row.code, "owner": row.owner, "rule_id": row.rule_id, "category": row.category,
        "category_label": parties.category_spec(row.category)["label"], "party": row.party, "party_account_id": row.party_account_id,
        "amount": row.amount, "ais_total": row.ais_total, "books_total": row.books_total, "explanation": row.explanation,
        "lineage": row.lineage, "state": row.state, "rationale": row.rationale, "updated_at": row.updated_at,
    })


def _run_payload(row: AisRun, *, with_details: bool = True) -> dict[str, Any]:
    payload = jsonable({
        "id": row.id, "engagement_id": row.engagement_id, "source_id": row.source_id, "rule_version": row.rule_version,
        "config": row.config, "config_hash": row.config_hash, "input_fingerprint": row.input_fingerprint,
        "result_fingerprint": row.result_fingerprint, "summary": row.summary, "created_at": row.created_at,
        "open_exceptions": sum(1 for item in row.exceptions if item.state == "open"),
    })
    if with_details:
        payload["matches"] = row.matches
        payload["exceptions"] = [_exception_payload(item) for item in row.exceptions]
    return payload


def _money_text(value: Decimal) -> str:
    return f"₹{value:,.2f}"


_CUTOFF_WORDS = {"before_fy_start": "before the year starts", "after_fy_start": "in the first {d} days", "before_fy_end": "in the last {d} days", "after_fy_end": "after the year ends"}


def _cutoff_text(cutoff: dict[str, Decimal], days: int) -> str:
    """The books entries near year start and end, for the CA to judge timing; never changes the status."""
    parts = [f"{_money_text(amount)} {_CUTOFF_WORDS[window].format(d=days)}" for window, amount in cutoff.items() if amount]
    return f" Books entries within {days} days of the year's start or end: {'; '.join(parts)}." if parts else ""


@router.post("/engagements/{engagement_id}/ais/runs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def create_run(engagement_id: int, response: Response, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    """Match the latest AIS against the books through the confirmed mappings and links."""
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    if engagement.period_start is None or engagement.period_end is None:
        raise HTTPException(status_code=422, detail="Set the engagement period before running the AIS reconciliation")
    start, end = engagement.period_start, engagement.period_end
    source = _latest_source(db, engagement)
    config = load_config()
    ledgers = _ledgers(db, engagement)
    mappings = {
        row.category: row.ledger_account_ids
        for row in db.scalars(select(AisCategoryMapping).where(AisCategoryMapping.entity_id == engagement.entity_id).order_by(AisCategoryMapping.category))
        if parties.category_spec(row.category)["reconcile"]
    }
    links = {key: {"ledger_id": row.ledger_account_id, "method": row.method} for key, row in _links(db, engagement).items()}
    rows = service.ais_rows(source.rows, confirmed=set(mappings), keys=service.party_keys(source.rows, ledgers, links))
    entries = service.load_entries(db, engagement.entity_id, start, end, config["cutoff_days"])
    lines = service.book_lines(entries, mappings=mappings, party_ids=service.party_ledger_ids(ledgers), gst_ids=service.gst_ledger_ids(ledgers),
                               tax_ids=service.tax_ledger_ids(ledgers), cost_ids=service.cost_ledger_ids(ledgers), money_ids=service.money_ledger_ids(ledgers),
                               income_ids=service.income_ledger_ids(ledgers), round_off_ids=service.round_off_ledger_ids(ledgers))
    fingerprint = hashlib.sha256(_canonical({"source": source.content_sha256, "config": config, "rows": rows, "lines": lines}).encode()).hexdigest()
    existing = db.scalar(select(AisRun).where(AisRun.engagement_id == engagement.id, AisRun.input_fingerprint == fingerprint))
    if existing is not None:
        response.status_code = status.HTTP_200_OK
        return _run_payload(existing)

    result = reconcile(rows, lines, fy_start=start, fy_end=end, config=config)
    ledger_names = {l.id: l.name for l in ledgers}
    ais_names = service.ais_names(source.rows)
    for group in result["matches"]:
        spec = parties.category_spec(group["category"])
        group["category_label"] = spec["label"]
        group["party"] = service.party_label(group["key"], group["source_key"], ledger_names=ledger_names, ais_names=ais_names, grain=spec["grain"])
        group["key"] = service.group_key(group["key"], group["source_key"])
        group.pop("source_key")
    for category, totals in result["summary"].items():
        totals["label"] = parties.category_spec(category)["label"]

    previous = db.scalar(select(AisRun).where(AisRun.engagement_id == engagement.id).order_by(AisRun.id.desc()))
    carried = {
        (item.code, item.category, item.group_key, item.amount): item
        for item in (previous.exceptions if previous else ()) if item.state != classify.initial_state(item.code) and item.rationale
    }
    run = AisRun(
        organization_id=current_user.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id, source_id=source.id,
        rule_version=result["rule_version"], config=jsonable(config), config_hash=result["config_hash"], input_fingerprint=fingerprint,
        result_fingerprint=result["fingerprint"], summary=jsonable(result["summary"]), matches=jsonable(result["matches"]), created_by_user_id=current_user.id,
    )
    db.add(run)
    db.flush()
    findings = []
    for group in (g for g in result["matches"] if g["code"] is not None):
        code = group["code"]
        amount = abs(group["delta"]) if code in {"AMOUNT_DIFF", "ROUNDING", "TIMING"} else group["ais_total"] if code in {"NOT_IN_BOOKS", "NEEDS_REVIEW"} else group["books_gst"] if code == "GST_COMPONENT" else group["books_total"]
        explanation = (f"{group['category_label']}, {group['party']}: AIS {_money_text(group['ais_total'])} against books {_money_text(group['books_total'])}"
                       f" (difference {_money_text(group['delta'])}). {classify.VARIANCE_CODES[code][1]}{_cutoff_text(group.get('cutoff') or {}, config['cutoff_days'])}")
        before = carried.get((code, group["category"], group["key"], amount.quantize(Decimal("0.01"))))
        db.add(AisException(
            run_id=run.id, organization_id=run.organization_id, engagement_id=engagement.id, entity_id=engagement.entity_id,
            code=code, owner=classify.owner(code), rule_id=group["rule_id"], category=group["category"], group_key=group["key"][:80],
            party=group["party"][:255], party_account_id=int(group["key"]) if group["key"].isdigit() else None,
            amount=amount, ais_total=group["ais_total"], books_total=group["books_total"], explanation=explanation[:2000],
            lineage={"ais_source_id": source.id, "ais_row_ids": group["ais_row_ids"], "journal_line_ids": group["journal_line_ids"]},
            state=before.state if before else classify.initial_state(code),
            rationale=f"Carried from run {previous.id}: {before.rationale}"[:2000] if before else None,
        ))
        if code in FINDING_CODES and (finding := _mirror_finding(db, engagement, group, code, explanation)):
            findings.append(finding)
    request_documents(db, engagement, current_user, findings)
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                    action="ais.run.created", object_type="ais_run", object_id=run.id,
                    metadata={"source_id": source.id, "rule_version": result["rule_version"], "config_hash": result["config_hash"], "input_fingerprint": fingerprint,
                              "exceptions": sum(1 for g in result["matches"] if g["code"] is not None)})
    db.commit()
    db.refresh(run)
    return _run_payload(run)


def _mirror_finding(db: Session, engagement, group: dict[str, Any], code: str, explanation: str) -> AuditException | None:
    """One finding per difference; a re-run with the same difference keeps the existing finding and its review state. Returns the new finding."""
    fingerprint = hashlib.sha256(f"ais|{code}|{group['category']}|{group['key']}".encode()).hexdigest()
    if db.scalar(select(AuditException.id).where(AuditException.engagement_id == engagement.id, AuditException.fingerprint == fingerprint)) is not None:
        return None
    finding = AuditException(
        fingerprint=fingerprint, rule_version=classify.RULE_VERSION, engagement_id=engagement.id, entity_id=engagement.entity_id,
        period_start=engagement.period_start, period_end=engagement.period_end, rule_name=f"ais_{code.lower()}", rule_id=f"AIS-{code}",
        ledger_account_id=int(group["key"]) if group["key"].isdigit() else None, severity=FINDING_CODES[code], message=explanation[:1000],
        status="open", professional_reference="Annual Information Statement (Rule 114-I)", journal_refs=group["journal_line_ids"],
        source_reference={"ais_code": code, "category": group["category"], "ais_row_ids": group["ais_row_ids"]},
    )
    db.add(finding)
    return finding


def _run_or_404(db: Session, engagement, run_id: int) -> AisRun:
    row = db.scalar(select(AisRun).where(AisRun.id == run_id, AisRun.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="AIS run not found")
    return row


@router.get("/engagements/{engagement_id}/ais/runs")
def list_runs(engagement_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    return [_run_payload(row, with_details=False) for row in db.scalars(select(AisRun).where(AisRun.engagement_id == engagement.id).order_by(AisRun.id.desc()))]


@router.get("/engagements/{engagement_id}/ais/runs/{run_id}")
def get_run(engagement_id: int, run_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    return _run_payload(_run_or_404(db, _engagement(db, engagement_id, current_user), run_id))


class ExceptionUpdate(BaseModel):
    state: Literal["open", "reviewed", "resolved", "accepted"]
    rationale: str = Field(min_length=3, max_length=2000)


@router.patch("/engagements/{engagement_id}/ais/exceptions/{exception_id}")
def update_exception(engagement_id: int, exception_id: int, payload: ExceptionUpdate, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    engagement = _engagement(db, engagement_id, current_user)
    require_role(current_user, *WRITE_ROLES)
    require_mutable_engagement(engagement)
    row = db.scalar(select(AisException).where(AisException.id == exception_id, AisException.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=404, detail="AIS exception not found")
    before = row.state
    row.state, row.rationale, row.updated_by_user_id, row.updated_at = payload.state, payload.rationale, current_user.id, utcnow()
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=engagement.entity_id, engagement_id=engagement.id,
                    action="ais.exception.dispositioned", object_type="ais_exception", object_id=row.id,
                    metadata={"code": row.code, "before": before, "after": payload.state, "rationale": payload.rationale})
    db.commit()
    return _exception_payload(row)
