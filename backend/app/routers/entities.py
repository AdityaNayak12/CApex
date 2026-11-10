"""Client entities: create, list, update, delete, and the periods each one has data for."""

from typing import List, Literal, Optional
from decimal import Decimal
from datetime import date
from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session
from sqlalchemy import select
from pydantic import BaseModel, ConfigDict

from app.db.session import get_db
from app.audit.activity import append_activity, require_auditor
from app.db.models import Entity, FinancialPeriod, ImportBatch, TrialBalanceSnapshot, User
from app.auth.security import get_current_user
from app.errors import public_detail
from app.gstin import GstinError, parse_gstin
from app.rules.rulepack import SECTOR_IDS, SECTORS, get_pack

router = APIRouter(tags=["entities"])


# Pydantic schemas
Constitution = Literal["company", "partnership", "proprietorship", "llp", "trust", "aop"]


class EntityCreate(BaseModel):
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[Constitution] = None


class EntityUpdate(BaseModel):
    constitution: Constitution


class EntityResponse(BaseModel):
    id: int
    name: str
    materiality_threshold: Decimal
    gstin: Optional[str] = None
    sector: Optional[str] = None
    rule_pack: Optional[str] = None
    constitution: Optional[str] = None
    tally_company_guid: Optional[str] = None
    tally_company_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class PeriodResponse(BaseModel):
    period_start: date
    period_end: date
    source: Optional[str] = None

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
    except GstinError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=public_detail(exc)) from exc
    if entity_in.sector is not None and entity_in.sector not in SECTOR_IDS:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported sector.")
    pack = get_pack(entity_in.rule_pack)
    if entity_in.rule_pack is not None and pack is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Unsupported scrutiny rule pack.")
    if pack and pack.sectors and entity_in.sector not in pack.sectors:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=f"Rule pack {pack.name} requires sector: {', '.join(pack.sectors)}.")
    entity = Entity(
        organization_id=current_user.organization_id,
        name=entity_in.name,
        materiality_threshold=entity_in.materiality_threshold,
        gstin=gstin,
        sector=entity_in.sector,
        rule_pack=entity_in.rule_pack,
        constitution=entity_in.constitution,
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
    """Set the entity's constitution, which picks its financial statement format."""
    require_auditor(current_user)
    entity = db.execute(
        select(Entity).where(Entity.id == entity_id, Entity.organization_id == current_user.organization_id)
    ).scalar_one_or_none()
    if not entity:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"Entity with ID {entity_id} not found.")
    before = entity.constitution
    entity.constitution = entity_in.constitution
    append_activity(db, actor_id=current_user.id, organization_id=current_user.organization_id, entity_id=entity.id, engagement_id=None, action="entity.constitution.updated", object_type="entity", object_id=entity.id, metadata={"before": before, "after": entity.constitution})
    db.commit()
    db.refresh(entity)
    return entity


@router.delete("/entities/{entity_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_entity(
    entity_id: int,
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db)
):
    """Delete a business entity and all its associated data (cascade)."""
    require_auditor(current_user)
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
    db.delete(entity)
    db.commit()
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

    periods = db.execute(
        select(FinancialPeriod)
        .join(ImportBatch, ImportBatch.financial_period_id == FinancialPeriod.id)
        .where(
            FinancialPeriod.entity_id == entity_id,
            ImportBatch.status == "ACTIVE",
        )
        .distinct()
    ).scalars().all()
    
    # If a period is missing from FinancialPeriod (legacy), fallback to distinct TrialBalanceSnapshots
    legacy_results = db.execute(
        select(TrialBalanceSnapshot.period_start, TrialBalanceSnapshot.period_end)
        .where(TrialBalanceSnapshot.entity_id == entity_id)
        .distinct()
    ).all()
    
    period_dict = {}
    for r in legacy_results:
        period_dict[(r.period_start, r.period_end)] = None
        
    for p in periods:
        period_dict[(p.period_start, p.period_end)] = p.source

    sorted_results = sorted(period_dict.items(), key=lambda x: x[0][0], reverse=True)
    return [
        PeriodResponse(period_start=k[0], period_end=k[1], source=v)
        for k, v in sorted_results
    ]
