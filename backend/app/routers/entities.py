"""Client entities: create, list, update, delete, and the periods each one has data for."""

import logging
import re
from typing import List, Literal, Optional
from decimal import Decimal
from datetime import date, datetime
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import or_, select
from email_validator import EmailNotValidError, validate_email
from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.session import get_db
from app.audit.activity import append_activity, require_auditor, require_role
from app.audit.evidence import EvidenceVersion, _storage_path
from app.audit.immutability import require_mutable_engagement
from app.audit.planning import Engagement
from app.db.models import Entity, FinancialPeriod, ImportBatch, TrialBalanceSnapshot, User
from app.auth.security import get_current_user
from app.clock import utcnow
from app.errors import public_detail
from app.gstin import GstinError, mask_pan, parse_gstin, parse_pan, parse_tan, suggest_constitution
from app.rules.rulepack import SECTOR_IDS, SECTORS, get_pack

logger = logging.getLogger(__name__)
router = APIRouter(tags=["entities"])


# Pydantic schemas
Constitution = Literal["company", "partnership", "proprietorship", "llp", "trust", "aop"]


class EntityCreate(BaseModel):
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    pan: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[Constitution] = None
    # Makes the new entity a branch (head office included) of this group entity.
    parent_entity_id: Optional[int] = None
    tan: Optional[str] = None


class EntityUpdate(BaseModel):
    """Only the fields sent are changed; an explicit null clears gstin, sector, rule_pack or constitution."""
    name: Optional[str] = None
    # Used by scrutiny only when the engagement has no planning materiality.
    materiality_threshold: Optional[Decimal] = Field(None, ge=0, max_digits=15, decimal_places=2)
    gstin: Optional[str] = None
    # Left out with a GSTIN change, the PAN follows the new GSTIN.
    pan: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[Constitution] = None
    # null detaches the branch from its group.
    parent_entity_id: Optional[int] = None
    tan: Optional[str] = None
    contact_name: Optional[str] = Field(None, max_length=255)
    contact_email: Optional[str] = Field(None, max_length=255)
    contact_phone: Optional[str] = Field(None, max_length=30)

    @field_validator("contact_name")
    @classmethod
    def _name(cls, value: Optional[str]) -> Optional[str]:
        return (value or "").strip() or None

    @field_validator("contact_email")
    @classmethod
    def _email(cls, value: Optional[str]) -> Optional[str]:
        value = (value or "").strip().lower()
        if not value:
            return None
        try:
            return validate_email(value, check_deliverability=False).normalized
        except EmailNotValidError as exc:
            raise ValueError("Enter a valid client email address") from exc

    @field_validator("contact_phone")
    @classmethod
    def _phone(cls, value: Optional[str]) -> Optional[str]:
        """Kept as + and digits only, the form a WhatsApp link needs; a bare 10-digit number is Indian."""
        value = (value or "").strip()
        if not value:
            return None
        digits = re.sub(r"[\s()-]", "", value)
        if not re.fullmatch(r"\+?\d{10,15}", digits):
            raise ValueError("Enter the client's phone number with its country code, for example +91 98200 12345")
        return digits if digits.startswith("+") else f"+91{digits}" if len(digits) == 10 else f"+{digits}"


class EntityResponse(BaseModel):
    id: int
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    pan: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[str] = None
    tally_company_guid: Optional[str] = None
    tally_company_name: Optional[str] = None
    parent_entity_id: Optional[int] = None
    tan: Optional[str] = None
    contact_name: Optional[str] = None
    contact_email: Optional[str] = None
    contact_phone: Optional[str] = None
    tally_rollforward_rejection: Optional[dict] = None
    tally_rollforward_override: Optional[dict] = None

    model_config = ConfigDict(from_attributes=True)


class PeriodResponse(BaseModel):
    period_start: date
    period_end: date
    source: Optional[str] = None
    # Latest active batch of that source: which file (or Tally company, for connector syncs) and when.
    original_filename: Optional[str] = None
    tally_company: Optional[str] = None
    imported_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class GstinParseRequest(BaseModel):
    gstin: str


@router.post("/gstin/parse")
def parse_gstin_route(body: GstinParseRequest, current_user: User = Depends(get_current_user)):
    """State and PAN holder type read from the GSTIN itself, after checking its check character."""
    try:
        return parse_gstin(body.gstin)
    except GstinError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc


@router.get("/entities/{entity_id}/constitution-suggestion")
def get_constitution_suggestion(entity_id: int, current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """A suggested constitution from the entity's GSTIN and name, or null when they settle nothing."""
    entity = db.execute(
        select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id)
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    return suggest_constitution(entity.name, entity.gstin)


@router.get("/sectors")
def list_sectors(current_user: User = Depends(get_current_user)):
    """Sectors an entity can be assigned; the sector decides which rule packs apply."""
    return list(SECTORS)


@router.get("/entities", response_model=List[EntityResponse])
def list_entities(
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all business entities belonging to the user's organization."""
    require_auditor(current_user)
    return db.execute(
        select(Entity).where(Entity.organization_id == current_user.organization_id)
    ).scalars().all()


def _entity_pan(pan: Optional[str], gstin: Optional[str]) -> Optional[str]:
    """The PAN to store: the one given, else the one inside the GSTIN. The two must agree."""
    pan = parse_pan(pan)
    if pan and gstin and pan != gstin[2:12]:
        raise GstinError("PAN does not match the PAN inside the GSTIN.")
    return pan or (gstin[2:12] if gstin else None)


def _check_parent(db: Session, organization_id: int, parent_id: Optional[int], entity_id: Optional[int] = None) -> None:
    """A branch sits one level under a group: the parent must be in the firm, not a branch itself, and the entity must have no branches of its own."""
    if parent_id is None:
        return
    if parent_id == entity_id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="An entity cannot be its own branch.")
    parent = db.execute(select(Entity).where(Entity.id == parent_id, Entity.organization_id == organization_id)).scalar_one_or_none()
    if parent is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Group entity not found.")
    if parent.parent_entity_id is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"{parent.name} is itself a branch; add branches to its group instead.")
    if entity_id is not None and db.scalar(select(Entity.id).where(Entity.parent_entity_id == entity_id).limit(1)) is not None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="This entity has branches of its own, so it cannot become a branch.")


def _company_pans(db: Session, organization_id: int, group_id: int, exclude_id: Optional[int]) -> set[str]:
    """PANs already on the company: the group and its branches, leaving out the entity being changed."""
    query = select(Entity.pan).where(
        Entity.organization_id == organization_id,
        or_(Entity.id == group_id, Entity.parent_entity_id == group_id),
        Entity.pan.is_not(None),
    )
    if exclude_id is not None:
        query = query.where(Entity.id != exclude_id)
    return set(db.scalars(query))


def _check_company_pan(db: Session, organization_id: int, *, entity_id: Optional[int], parent_id: Optional[int], pan: Optional[str]) -> None:
    """A company has one PAN: every branch, and the group, must carry the same one (a GSTIN's PAN included)."""
    group_id = parent_id if parent_id is not None else entity_id
    if pan is None or group_id is None:
        return
    others = _company_pans(db, organization_id, group_id, entity_id)
    if others and others != {pan}:
        company = ", ".join(sorted(mask_pan(p) for p in others))
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"A company and its branches share one PAN ({company}); this one is {mask_pan(pan)}. Check the GSTIN or PAN.")


@router.post("/entities", response_model=EntityResponse, status_code=status.HTTP_201_CREATED)
def create_entity(
    entity_in: EntityCreate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Create a new business entity associated with the user's organization."""
    require_auditor(current_user)
    try:
        gstin = parse_gstin(entity_in.gstin)["gstin"] if entity_in.gstin and entity_in.gstin.strip() else None
        pan = _entity_pan(entity_in.pan, gstin)
        tan = parse_tan(entity_in.tan)
    except GstinError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc
    if entity_in.sector is not None and entity_in.sector not in SECTOR_IDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported sector.")
    pack = get_pack(entity_in.rule_pack)
    if entity_in.rule_pack is not None and pack is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported scrutiny rule pack.")
    if pack and pack.sectors and entity_in.sector not in pack.sectors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Rule pack {pack.name} requires sector: {', '.join(pack.sectors)}.")
    _check_parent(db, current_user.organization_id, entity_in.parent_entity_id)
    if entity_in.parent_entity_id is not None:
        if pan is None:  # a branch with no GSTIN or PAN of its own takes the company's
            pan = next(iter(_company_pans(db, current_user.organization_id, entity_in.parent_entity_id, None)), None)
        _check_company_pan(db, current_user.organization_id, entity_id=None, parent_id=entity_in.parent_entity_id, pan=pan)
    entity = Entity(
        organization_id=current_user.organization_id,
        name=entity_in.name,
        materiality_threshold=entity_in.materiality_threshold,
        gstin=gstin,
        pan=pan,
        sector=entity_in.sector,
        rule_pack=entity_in.rule_pack,
        constitution=entity_in.constitution,
        parent_entity_id=entity_in.parent_entity_id,
        tan=tan,
    )
    db.add(entity)
    db.commit()
    db.refresh(entity)
    return entity


@router.patch("/entities/{entity_id}", response_model=EntityResponse)
def update_entity(
    entity_id: int,
    entity_in: EntityUpdate,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Edit the entity's name, materiality, GSTIN, sector, scrutiny rule pack or constitution (the constitution picks its statement format)."""
    require_auditor(current_user)
    entity = db.execute(
        select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id)
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    changes = entity_in.model_dump(exclude_unset=True)
    if "name" in changes:
        if not (changes["name"] or "").strip():
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Entity name is required.")
        changes["name"] = changes["name"].strip()
    if "materiality_threshold" in changes and changes["materiality_threshold"] is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Materiality cannot be cleared.")
    if "gstin" in changes:
        try:
            changes["gstin"] = parse_gstin(changes["gstin"])["gstin"] if changes["gstin"] and changes["gstin"].strip() else None
        except GstinError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc
    if "gstin" in changes or "pan" in changes:
        gstin = changes.get("gstin", entity.gstin)
        pan = changes["pan"] if "pan" in changes else (None if "gstin" in changes and gstin else entity.pan)
        try:
            changes["pan"] = _entity_pan(pan, gstin)
        except GstinError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc
    if "tan" in changes:
        try:
            changes["tan"] = parse_tan(changes["tan"])
        except GstinError as exc:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc
    if "parent_entity_id" in changes:
        _check_parent(db, current_user.organization_id, changes["parent_entity_id"], entity.id)
    if changes.get("parent_entity_id") is not None and changes.get("pan", entity.pan) is None:
        changes["pan"] = next(iter(_company_pans(db, current_user.organization_id, changes["parent_entity_id"], entity.id)), None)
    if "pan" in changes or "parent_entity_id" in changes:
        _check_company_pan(db, current_user.organization_id, entity_id=entity.id, parent_id=changes.get("parent_entity_id", entity.parent_entity_id), pan=changes.get("pan", entity.pan))
    if changes.get("sector") is not None and changes["sector"] not in SECTOR_IDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported sector.")
    if changes.get("rule_pack") is not None and get_pack(changes["rule_pack"]) is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported scrutiny rule pack.")
    # Checked on the resulting pair, so a sector change cannot strand a sector-specific pack.
    sector = changes.get("sector", entity.sector)
    pack = get_pack(changes.get("rule_pack", entity.rule_pack))
    if pack and pack.sectors and sector not in pack.sectors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Rule pack {pack.name} requires sector: {', '.join(pack.sectors)}.")
    for field, after in changes.items():
        before = getattr(entity, field)
        if before == after:
            continue
        setattr(entity, field, after)
        if isinstance(after, Decimal):  # activity metadata is JSON
            before, after = format(before, "f"), format(after, "f")
        elif field == "pan":
            before, after = mask_pan(before), mask_pan(after)
        append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=entity.id, engagement_id=None, action=f"entity.{field}.updated", object_type="entity", object_id=entity.id, metadata={"before": before, "after": after})
    db.commit()
    db.refresh(entity)
    return entity


# Who may let a connector sync import ledgers that do not roll forward.
ROLLFORWARD_APPROVER_ROLES = ("admin", "partner", "manager")


def _rollforward_entity(db: Session, user: User, entity_id: int) -> Entity:
    require_role(user, *ROLLFORWARD_APPROVER_ROLES)
    entity = db.execute(
        select(Entity).where(Entity.id == entity_id, Entity.organization_id == user.organization_id)
    ).scalar_one_or_none()
    if entity is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    return entity


@router.post("/entities/{entity_id}/tally-rollforward-override", response_model=EntityResponse)
def allow_rollforward_override(entity_id: int, current_user: User = Depends(get_current_user),
                               db: Session = Depends(get_db)):
    """Let the next connector sync import although its ledgers do not roll forward. Used up by that import."""
    entity = _rollforward_entity(db, current_user, entity_id)
    rejection = entity.tally_rollforward_rejection
    if not rejection:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT,
                            detail="No connector sync was refused for this client, so there is nothing to allow.")
    entity.tally_rollforward_override = {"by_user_id": current_user.id, "by": current_user.email,
                                         "at": utcnow().isoformat()}
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id,
                    action="tally_rollforward_override_allowed", object_type="entity", object_id=entity.id,
                    entity_id=entity.id, metadata={"period_end": rejection.get("period_end"),
                                                   "ledger_count": rejection.get("ledger_count")})
    db.commit()
    db.refresh(entity)
    return entity


@router.delete("/entities/{entity_id}/tally-rollforward-override", response_model=EntityResponse)
def withdraw_rollforward_override(entity_id: int, current_user: User = Depends(get_current_user),
                                  db: Session = Depends(get_db)):
    """Take back a leave that no sync has used yet."""
    entity = _rollforward_entity(db, current_user, entity_id)
    if entity.tally_rollforward_override:
        entity.tally_rollforward_override = None
        append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id,
                        action="tally_rollforward_override_withdrawn", object_type="entity", object_id=entity.id,
                        entity_id=entity.id)
        db.commit()
        db.refresh(entity)
    return entity


@router.delete("/entities/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entity(
    entity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a business entity and all its associated data (cascade); refused while any engagement is locked."""
    require_role(current_user, "admin", "partner")
    entity = db.execute(
        select(Entity).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )
    if db.scalar(select(Entity.id).where(Entity.parent_entity_id == entity.id).limit(1)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Delete or detach this group's branches first.")
    engagement_ids = []
    # FOR UPDATE: a concurrent lock transition must not commit between this check and the delete.
    for engagement in db.scalars(select(Engagement).where(Engagement.entity_id == entity.id).order_by(Engagement.id).with_for_update().execution_options(populate_existing=True)).all():
        require_mutable_engagement(engagement)
        engagement_ids.append(engagement.id)
    storage_keys = db.scalars(select(EvidenceVersion.storage_key).where(EvidenceVersion.engagement_id.in_(engagement_ids))).all()
    # entity_id stays empty: the row must outlive the entity the cascade removes.
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, action="entity.deleted", object_type="entity", object_id=entity.id, metadata={"entity_id": entity.id, "name": entity.name})
    db.delete(entity)
    db.commit()
    for key in storage_keys:
        try:
            _storage_path(key).unlink(missing_ok=True)
        except (OSError, ValueError):
            logger.warning("Could not remove evidence file %s after deleting entity %s", key, entity_id, exc_info=True)
    return None


@router.get("/entities/{entity_id}/periods", response_model=List[PeriodResponse])
def list_periods(
    entity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """List all financial periods with data for this entity."""
    require_auditor(current_user)
    entity = db.execute(
        select(Entity.id).where(
            Entity.id == entity_id,
            Entity.organization_id == current_user.organization_id
        )
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Entity with ID {entity_id} not found."
        )

    rows = db.execute(
        select(FinancialPeriod, ImportBatch)
        .join(ImportBatch, ImportBatch.financial_period_id == FinancialPeriod.id)
        .where(
            FinancialPeriod.entity_id == entity_id,
            ImportBatch.status == "ACTIVE",
        )
        .order_by(ImportBatch.created_at, ImportBatch.id)
    ).all()
    
    # If a period is missing from FinancialPeriod (legacy), fallback to distinct TrialBalanceSnapshots
    legacy_results = db.execute(
        select(TrialBalanceSnapshot.period_start, TrialBalanceSnapshot.period_end)
        .where(TrialBalanceSnapshot.entity_id == entity_id)
        .distinct()
    ).all()
    
    period_dict = {}
    for r in legacy_results:
        period_dict[(r.period_start, r.period_end)] = None
        
    latest: dict = {}
    for p, b in rows:
        key = (p.period_start, p.period_end)
        period_dict[key] = p.source
        # Ordered oldest first, so the newest batch of the period's own source wins (a later baseline does not).
        if b.source == p.source or key not in latest:
            latest[key] = b

    sorted_results = sorted(period_dict.items(), key=lambda x: x[0][0], reverse=True)
    out = []
    for k, v in sorted_results:
        b = latest.get(k)
        out.append(PeriodResponse(
            period_start=k[0],
            period_end=k[1],
            source=v,
            original_filename=b.original_filename if b else None,
            tally_company=(b.source_metadata or {}).get("company_name") if b else None,
            imported_at=b.created_at if b else None,
        ))
    return out
