"""Self-service privacy: a user downloads their personal data or closes their own account (DPDP Act access/erasure).

Closing removes the ways to sign in but keeps the user's email on audit records they worked on: audit files must be
retained (SA 230), which DPDP permits. Client engagement data belongs to the firm and is not part of either flow.
"""
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.audit.activity import append_activity
from app.auth import invites
from app.auth.security import get_current_user, revoke_sessions
from app.db.models import AuditActivity, Organization, User, UserInvite
from app.db.session import get_db

router = APIRouter(prefix="/account", tags=["account"])


def _sign_in_methods(user: User) -> list[str]:
    return [m for m, on in (("password", user.hashed_password is not None), ("google", user.google_sub is not None)) if on]


class AccountDetails(BaseModel):
    email: str
    role: str
    organization_name: str
    sign_in_methods: list[str]
    created_at: datetime | None


@router.get("", response_model=AccountDetails)
def my_account(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """The signed-in person's own account details, for the Account page."""
    org = db.get(Organization, user.organization_id)
    return AccountDetails(email=user.email, role=user.role, organization_name=org.name if org else "",
                          sign_in_methods=_sign_in_methods(user), created_at=user.created_at)


@router.get("/export")
def export_my_data(response: Response, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Everything the app holds about this person, as a downloadable JSON file."""
    org = db.get(Organization, user.organization_id)
    activity = db.scalars(select(AuditActivity).where(AuditActivity.actor_id == user.id).order_by(AuditActivity.id))
    response.headers["Content-Disposition"] = 'attachment; filename="capex-my-data.json"'
    return {
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "account": {
            "id": user.id,
            "email": user.email,
            "role": user.role,
            "organization": {"id": user.organization_id, "name": org.name if org else None},
            "is_active": user.is_active,
            "email_verified": user.email_verified,
            "sign_in_methods": _sign_in_methods(user),
            "created_at": user.created_at.isoformat() if user.created_at else None,
        },
        # Actions only: the records they touched belong to the firm's audit file.
        "activity": [
            {"action": a.action, "object_type": a.object_type, "object_id": a.object_id,
             "entity_id": a.entity_id, "engagement_id": a.engagement_id, "at": a.created_at.isoformat() if a.created_at else None}
            for a in activity
        ],
        "not_included": "Client and engagement records belong to your firm's audit file. Ask your firm administrator for those.",
    }


class CloseAccount(BaseModel):
    confirm_email: str


@router.post("/close", status_code=status.HTTP_204_NO_CONTENT)
def close_my_account(payload: CloseAccount, user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Remove every way to sign in, sign out everywhere and deactivate. The email stays on retained audit records."""
    if payload.confirm_email.strip().lower() != user.email:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Type your own email address to confirm.")
    if user.role == "admin":
        other_admins = db.scalar(select(func.count(User.id)).where(
            User.organization_id == user.organization_id, User.role == "admin", User.is_active.is_(True), User.id != user.id,
        ))
        if not other_admins:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Make another team member an admin before closing your account.")
    append_activity(db, actor_id=user.id, organization_id=user.organization_id, action="user.account_closed",
                    object_type="user", object_id=user.id, metadata={})
    for link in db.scalars(select(UserInvite).where(UserInvite.user_id == user.id)):
        invites.revoke(link)  # an unused password-reset link must not reopen the account
    user.hashed_password = None
    user.google_sub = None
    user.is_active = False
    revoke_sessions(user)
    db.commit()
