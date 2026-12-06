"""AIS reconciliation API (engagement-scoped). M1: upload and list AIS files."""

from __future__ import annotations

import hashlib
from collections import defaultdict
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, Form, HTTPException, Response, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ais.models import AisSource
from app.ais.parsers.pdf_parser import parse_ais_pdf
from app.audit.activity import append_activity, require_role
from app.audit.immutability import require_mutable_engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.models import Entity, User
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
