"""Organization team management: list users, change roles, deactivate, invite, reset passwords."""
from datetime import datetime
from typing import Annotated, Literal, Optional

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import AfterValidator, BaseModel, EmailStr
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity, require_auditor, require_role
from app.auth import invites
from app.auth.security import get_current_user, revoke_sessions
from app.db.models import Organization, User, UserInvite
from app.db.session import get_db
from app.routers.engagements import PersonResponse, firm_people

router = APIRouter(prefix="/org", tags=["users"])

Role = Literal["admin", "partner", "manager", "preparer", "client"]
NormalizedEmail = Annotated[EmailStr, AfterValidator(lambda value: value.strip().lower())]


class TeamUser(BaseModel):
    id: int
    email: str
    role: str
    is_active: bool
    has_password: bool
    created_at: datetime


class UserPatch(BaseModel):
    role: Optional[Role] = None
    is_active: Optional[bool] = None


class InviteCreate(BaseModel):
    email: NormalizedEmail
    role: Role = "preparer"


class InviteItem(BaseModel):
    id: int
    email: str
    role: Optional[str]
    created_at: datetime
    expires_at: datetime


class LinkIssued(BaseModel):
    """The plaintext token appears only in this response; the frontend builds the link from it."""
    id: int
    email: str
    role: Optional[str]
    token: str
    expires_at: datetime


def _admin(user: User = Depends(get_current_user)) -> User:
    require_role(user, "admin")
    return user


def _member(db: Session, admin: User, user_id: int) -> User:
    user = db.scalar(select(User).where(User.id == user_id, User.organization_id == admin.organization_id))
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="User not found")
    return user


def _team_user(user: User) -> TeamUser:
    return TeamUser(id=user.id, email=user.email, role=user.role, is_active=user.is_active,
                    has_password=user.hashed_password is not None, created_at=user.created_at)


def _log(db: Session, admin: User, action: str, object_type: str, object_id: int, metadata: dict) -> None:
    append_activity(db, actor_id=admin.id, organization_id=admin.organization_id, action=action,
                    object_type=object_type, object_id=object_id, metadata=metadata)


class FirmSettings(BaseModel):
    name: str
    email: Optional[str]


class FirmSettingsPatch(BaseModel):
    # null clears it; document requests then cannot open a Gmail draft until it is set again.
    email: Optional[NormalizedEmail] = None


@router.get("/settings", response_model=FirmSettings)
def firm_settings(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The firm's name and official email, which every auditor needs to draft a document request."""
    require_role(user, "admin", "partner", "manager", "preparer")
    org = db.get(Organization, user.organization_id)
    return FirmSettings(name=org.name, email=org.email)


@router.patch("/settings", response_model=FirmSettings)
def update_firm_settings(payload: FirmSettingsPatch, admin: User = Depends(_admin), db: Session = Depends(get_db)):
    org = db.get(Organization, admin.organization_id)
    if "email" in payload.model_fields_set and payload.email != org.email:
        _log(db, admin, "organization.email_changed", "organization", org.id, {"before": org.email, "after": payload.email})
        org.email = payload.email
    db.commit()
    return FirmSettings(name=org.name, email=org.email)


@router.get("/people", response_model=list[PersonResponse])
def list_people(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The firm's people, so any auditor's page can show a name for a user id. Client logins are refused."""
    require_auditor(user)
    return firm_people(db, user.organization_id)


@router.get("/users", response_model=list[TeamUser])
def list_users(admin: User = Depends(_admin), db: Session = Depends(get_db)):
    rows = db.scalars(select(User).where(User.organization_id == admin.organization_id).order_by(User.email))
    return [_team_user(row) for row in rows]


@router.patch("/users/{user_id}", response_model=TeamUser)
def update_user(user_id: int, payload: UserPatch, admin: User = Depends(_admin), db: Session = Depends(get_db)):
    user = _member(db, admin, user_id)
    # The acting admin always stays an active admin, so an organization can never lose its last one.
    if user.id == admin.id:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="You cannot change your own role or deactivate yourself.")
    changes = payload.model_dump(exclude_unset=True, exclude_none=True)
    if "role" in changes and changes["role"] != user.role:
        _log(db, admin, "user.role_changed", "user", user.id, {"from": user.role, "to": changes["role"]})
        user.role = changes["role"]
        revoke_sessions(user)  # the next sign-in picks up the new role everywhere
    if "is_active" in changes and changes["is_active"] != user.is_active:
        _log(db, admin, "user.activated" if changes["is_active"] else "user.deactivated", "user", user.id, {})
        user.is_active = changes["is_active"]
        revoke_sessions(user)  # reactivation must not revive tokens issued before deactivation
    db.commit()
    db.refresh(user)
    return _team_user(user)


@router.post("/users/{user_id}/password-reset", response_model=LinkIssued, status_code=status.HTTP_201_CREATED)
def issue_password_reset(user_id: int, admin: User = Depends(_admin), db: Session = Depends(get_db)):
    user = _member(db, admin, user_id)
    if not user.is_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Reactivate this user before resetting their password.")
    row, token = invites.issue_password_reset(db, admin, user)
    _log(db, admin, "user.password_reset_issued", "user", user.id, {"expires_at": row.expires_at.isoformat()})
    db.commit()
    return LinkIssued(id=row.id, email=row.email, role=None, token=token, expires_at=row.expires_at)


@router.get("/invites", response_model=list[InviteItem])
def list_invites(admin: User = Depends(_admin), db: Session = Depends(get_db)):
    return [InviteItem(id=row.id, email=row.email, role=row.role, created_at=row.created_at, expires_at=row.expires_at)
            for row in invites.open_invites(db, admin.organization_id)]


@router.post("/invites", response_model=LinkIssued, status_code=status.HTTP_201_CREATED)
def create_invite(payload: InviteCreate, admin: User = Depends(_admin), db: Session = Depends(get_db)):
    if db.scalar(select(User.id).where(User.email == payload.email)) is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="A user with this email already exists.")
    row, token = invites.issue_invite(db, admin, payload.email, payload.role)
    _log(db, admin, "user.invited", "user_invite", row.id, {"email": row.email, "role": row.role})
    db.commit()
    return LinkIssued(id=row.id, email=row.email, role=row.role, token=token, expires_at=row.expires_at)


@router.delete("/invites/{invite_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invite(invite_id: int, admin: User = Depends(_admin), db: Session = Depends(get_db)):
    row = db.scalar(select(UserInvite).where(
        UserInvite.id == invite_id, UserInvite.organization_id == admin.organization_id, UserInvite.kind == "invite",
    ))
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Invite not found")
    invites.revoke(row)
    _log(db, admin, "user.invite_revoked", "user_invite", row.id, {"email": row.email})
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
