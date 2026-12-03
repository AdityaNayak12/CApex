from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.orm import Session

from app.auth.connector_auth import get_connector_token, mint_token, require_token_manager
from app.auth.security import get_current_user
from app.db.models import ConnectorToken, Entity, Organization, User
from app.db.session import get_db
from app.ingestion import connector_upload
from app.clock import utcnow

MIN_CONNECTOR_VERSION = "0.1.0"

router = APIRouter(prefix="/connector", tags=["connector"])


class TokenCreateRequest(BaseModel):
    name: str = Field(min_length=1, max_length=100)


class TokenCreateResponse(BaseModel):
    id: int
    name: str
    token: str
    token_prefix: str
    created_at: datetime


class TokenListItem(BaseModel):
    id: int
    name: str
    token_prefix: str
    created_at: datetime
    last_used_at: Optional[datetime]
    revoked_at: Optional[datetime]
    created_by_email: Optional[str]


@router.post("/tokens", response_model=TokenCreateResponse, status_code=status.HTTP_201_CREATED)
def create_token(
    payload: TokenCreateRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    plaintext, prefix, token_hash = mint_token()
    row = ConnectorToken(
        organization_id=current_user.organization_id,
        created_by_user_id=current_user.id,
        name=payload.name,
        token_prefix=prefix,
        token_hash=token_hash,
    )
    db.add(row)
    db.commit()
    db.refresh(row)
    return TokenCreateResponse(
        id=row.id, name=row.name, token=plaintext, token_prefix=row.token_prefix, created_at=row.created_at
    )


@router.get("/tokens", response_model=list[TokenListItem])
def list_tokens(
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    rows = (
        db.query(ConnectorToken, User.email)
        .outerjoin(User, User.id == ConnectorToken.created_by_user_id)
        .filter(ConnectorToken.organization_id == current_user.organization_id)
        .order_by(ConnectorToken.created_at.desc(), ConnectorToken.id.desc())
        .all()
    )
    return [
        TokenListItem(
            id=token.id,
            name=token.name,
            token_prefix=token.token_prefix,
            created_at=token.created_at,
            last_used_at=token.last_used_at,
            revoked_at=token.revoked_at,
            created_by_email=email,
        )
        for token, email in rows
    ]


@router.delete("/tokens/{token_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_token(
    token_id: int,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    require_token_manager(current_user)
    row = (
        db.query(ConnectorToken)
        .filter(ConnectorToken.id == token_id, ConnectorToken.organization_id == current_user.organization_id)
        .first()
    )
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Connector token not found.")
    if row.revoked_at is None:
        row.revoked_at = utcnow()
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# --- token-authenticated endpoints used by the desktop connector ---


class WhoamiResponse(BaseModel):
    organization_id: int
    organization_name: str
    token_name: str
    token_prefix: str
    scopes: str
    min_connector_version: str


class ConnectorEntity(BaseModel):
    id: int
    name: str
    tally_company_guid: Optional[str] = None
    tally_company_name: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class BindCompanyRequest(BaseModel):
    company_guid: str = Field(min_length=1, max_length=64)
    company_name: str = Field(min_length=1, max_length=255)


class UploadResponse(BaseModel):
    import_batch_id: int
    entity_id: int
    idempotent_replay: bool
    ledgers: int
    vouchers: int
    vouchers_outside_period: int = 0
    message: str


@router.get("/whoami", response_model=WhoamiResponse)
def whoami(
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    organization = db.get(Organization, token.organization_id)
    return WhoamiResponse(
        organization_id=token.organization_id,
        organization_name=organization.name if organization is not None else "",
        token_name=token.name,
        token_prefix=token.token_prefix,
        scopes=token.scopes,
        min_connector_version=MIN_CONNECTOR_VERSION,
    )


@router.get("/entities", response_model=list[ConnectorEntity])
def list_entities(
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    connector_upload.resolve_uploader(db, token)
    return (
        db.query(Entity)
        .filter(Entity.organization_id == token.organization_id)
        .order_by(Entity.name, Entity.id)
        .all()
    )


@router.post("/entities/{entity_id}/bind-company", response_model=ConnectorEntity)
def bind_company(
    entity_id: int,
    payload: BindCompanyRequest,
    rebind: bool = Query(False),
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    connector_upload.resolve_uploader(db, token)
    guid = payload.company_guid.strip()
    name = payload.company_name.strip()
    if not guid or not name:
        raise connector_upload.error(
            422, "invalid_metadata", "company_guid and company_name must not be blank."
        )
    entity = connector_upload.get_org_entity(db, token.organization_id, entity_id)
    changed = connector_upload.plan_binding(db, token.organization_id, entity, guid, rebind=rebind)
    if changed or entity.tally_company_name != name:
        connector_upload.apply_binding(db, entity, guid, name)
        db.commit()
        db.refresh(entity)
    return entity


@router.post("/uploads", response_model=UploadResponse)
def upload_export(
    file: Optional[UploadFile] = File(None),
    metadata: str = Form(""),
    token: ConnectorToken = Depends(get_connector_token),
    db: Session = Depends(get_db),
):
    return connector_upload.process_upload(db, token=token, file=file, metadata_raw=metadata)
