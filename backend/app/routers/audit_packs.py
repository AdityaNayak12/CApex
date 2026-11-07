from __future__ import annotations

from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.evidence import EvidenceVersion
from app.audit.activity import require_auditor
from app.audit.packs import AuditPack, AuditPackService, export_audit_pack
from app.audit.planning import Engagement
from app.auth.rate_limit import limit_heavy
from app.auth.security import get_current_user
from app.db.models import User
from app.db.session import get_db
from app.errors import public_detail


router = APIRouter(tags=["audit-packs"])


class OpinionInput(BaseModel):
    opinion_type: str = Field(min_length=1, max_length=80)
    metadata: dict[str, Any] = Field(default_factory=dict)
    opinion_metadata: dict[str, Any] | None = None
    sa_700: dict[str, Any] = Field(default_factory=dict)
    sa_705: dict[str, Any] = Field(default_factory=dict)
    sa_706: dict[str, Any] = Field(default_factory=dict)
    udin: dict[str, Any] = Field(default_factory=dict)


def _engagement(db: Session, engagement_id: int, user: User) -> Engagement:
    require_auditor(user)
    row = db.scalar(select(Engagement).where(Engagement.id == engagement_id, Engagement.organization_id == user.organization_id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found")
    return row


def _pack(db: Session, engagement: Engagement, pack_id: int) -> AuditPack:
    row = db.scalar(select(AuditPack).where(AuditPack.id == pack_id, AuditPack.organization_id == engagement.organization_id, AuditPack.engagement_id == engagement.id))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Audit pack not found")
    return row


def _serialize(row: AuditPack) -> dict[str, Any]:
    return {
        "id": row.id,
        "organization_id": row.organization_id,
        "engagement_id": row.engagement_id,
        "entity_id": row.entity_id,
        "version": row.version,
        "status": row.status,
        "completeness_status": row.completeness_status,
        "missing_inputs": row.missing_inputs_json,
        "blocking_reasons": row.blocking_reasons_json,
        "unresolved_items": row.unresolved_items_json,
        "evidence_index": row.evidence_index_json,
        "source_dataset_fingerprint": row.source_dataset_fingerprint,
        "source_references": row.source_references_json,
        "professional_references": row.professional_references_json,
        "audit_trail": row.audit_trail_json,
        "review_status": row.review_status_json,
        "signoff": row.signoff_json,
        "sections": row.sections_json,
        "manifest": row.manifest_json,
        "manifest_sha256": row.manifest_sha256,
        "opinion_type": row.opinion_type,
        "opinion_metadata": row.opinion_metadata_json,
        "sa_700": row.sa700_metadata_json,
        "sa_705": row.sa705_metadata_json,
        "sa_706": row.sa706_metadata_json,
        "udin": row.udin_metadata_json,
        "partner_approved_by_user_id": row.partner_approved_by_user_id,
        "partner_approved_at": row.partner_approved_at,
        "issued_by_user_id": row.issued_by_user_id,
        "issued_at": row.issued_at,
        "locked_by_user_id": row.locked_by_user_id,
        "locked_at": row.locked_at,
        "created_by_user_id": row.created_by_user_id,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }


def _service_error(exc: ValueError) -> HTTPException:
    detail = public_detail(exc)
    code = status.HTTP_404_NOT_FOUND if "not found" in detail.lower() or "outside" in detail.lower() else status.HTTP_409_CONFLICT
    return HTTPException(status_code=code, detail=detail)


@router.get("/engagements/{engagement_id}/audit-packs")
def list_audit_packs(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    rows = db.scalars(select(AuditPack).where(AuditPack.organization_id == engagement.organization_id, AuditPack.engagement_id == engagement.id).order_by(AuditPack.version.desc())).all()
    return [_serialize(row) for row in rows]


@router.post("/engagements/{engagement_id}/audit-packs", status_code=status.HTTP_201_CREATED, dependencies=[Depends(limit_heavy)])
def build_audit_pack(engagement_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _engagement(db, engagement_id, current_user)
    try:
        row = AuditPackService(db).build(engagement_id, actor=current_user)
        db.commit()
        db.refresh(row)
        return _serialize(row)
    except ValueError as exc:
        raise _service_error(exc) from exc


@router.get("/engagements/{engagement_id}/audit-packs/{pack_id}")
def get_audit_pack(engagement_id: int, pack_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    return _serialize(_pack(db, _engagement(db, engagement_id, current_user), pack_id))


@router.patch("/engagements/{engagement_id}/audit-packs/{pack_id}/opinion")
def set_audit_pack_opinion(engagement_id: int, pack_id: int, payload: OpinionInput, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _pack(db, _engagement(db, engagement_id, current_user), pack_id)
    try:
        row = AuditPackService(db).set_opinion(pack_id, actor=current_user, opinion_type=payload.opinion_type, metadata=payload.opinion_metadata if payload.opinion_metadata is not None else payload.metadata, sa700=payload.sa_700, sa705=payload.sa_705, sa706=payload.sa_706, udin=payload.udin)
        db.commit()
        db.refresh(row)
        return _serialize(row)
    except ValueError as exc:
        raise _service_error(exc) from exc


@router.post("/engagements/{engagement_id}/audit-packs/{pack_id}/approve")
def approve_audit_pack(engagement_id: int, pack_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _pack(db, _engagement(db, engagement_id, current_user), pack_id)
    try:
        row = AuditPackService(db).approve(pack_id, actor=current_user)
        db.commit()
        db.refresh(row)
        return _serialize(row)
    except ValueError as exc:
        raise _service_error(exc) from exc


@router.post("/engagements/{engagement_id}/audit-packs/{pack_id}/issue")
def issue_audit_pack(engagement_id: int, pack_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _pack(db, _engagement(db, engagement_id, current_user), pack_id)
    try:
        row = AuditPackService(db).issue(pack_id, actor=current_user)
        db.commit()
        db.refresh(row)
        return _serialize(row)
    except ValueError as exc:
        raise _service_error(exc) from exc


@router.post("/engagements/{engagement_id}/audit-packs/{pack_id}/lock")
def lock_audit_pack(engagement_id: int, pack_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    _pack(db, _engagement(db, engagement_id, current_user), pack_id)
    try:
        row = AuditPackService(db).lock(pack_id, actor=current_user)
        db.commit()
        db.refresh(row)
        return _serialize(row)
    except ValueError as exc:
        raise _service_error(exc) from exc


@router.get("/engagements/{engagement_id}/audit-packs/{pack_id}/export/{kind}", dependencies=[Depends(limit_heavy)])
def export_pack(engagement_id: int, pack_id: int, kind: Literal["pdf", "xlsx", "zip"], current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    engagement = _engagement(db, engagement_id, current_user)
    pack = _pack(db, engagement, pack_id)
    version_ids = [item.get("version_id") for item in pack.evidence_index_json if item.get("version_id") is not None]
    evidence = db.scalars(select(EvidenceVersion).where(EvidenceVersion.id.in_(version_ids), EvidenceVersion.organization_id == engagement.organization_id, EvidenceVersion.engagement_id == engagement.id).order_by(EvidenceVersion.id)).all() if version_ids else []
    media_type, suffix = {
        "pdf": ("application/pdf", "pdf"),
        "xlsx": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
        "zip": ("application/zip", "zip"),
    }[kind]
    return Response(export_audit_pack(pack, kind, evidence), media_type=media_type, headers={"Content-Disposition": f'attachment; filename="audit-pack-{pack.id}.{suffix}"'})
