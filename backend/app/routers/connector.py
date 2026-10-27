from datetime import datetime, timezone
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.auth.connector_auth import mint_token, require_token_manager
from app.auth.security import get_current_user
from app.db.models import ConnectorToken, User
from app.db.session import get_db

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
        row.revoked_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
