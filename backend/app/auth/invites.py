"""One-time links: joining an organization, password resets, and confirming a sign-up email address."""
import hashlib
import secrets
from datetime import datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import User, UserInvite
from app.clock import utcnow

INVITE_TTL = timedelta(days=7)
RESET_TTL = timedelta(hours=24)
VERIFY_TTL = timedelta(hours=24)
INVALID_LINK = "This link is invalid, expired or already used. Ask your administrator for a new one."


def _hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _open(query, now: datetime):
    return query.where(UserInvite.used_at.is_(None), UserInvite.revoked_at.is_(None), UserInvite.expires_at > now)


def _issue(db: Session, *, kind: str, organization_id: int, email: str, actor: User, ttl: timedelta,
           role: str | None = None, user_id: int | None = None) -> tuple[UserInvite, str]:
    """Revoke any open link of the same kind for this person, then mint a new one."""
    now = utcnow()
    target = UserInvite.user_id == user_id if user_id is not None else UserInvite.email == email.strip().lower()
    for old in db.scalars(_open(select(UserInvite).where(
        UserInvite.organization_id == organization_id, UserInvite.kind == kind, target,
    ), now)):
        old.revoked_at = now
    token = secrets.token_urlsafe(32)
    row = UserInvite(
        organization_id=organization_id, kind=kind, email=email, role=role, user_id=user_id,
        token_hash=_hash(token), created_by_user_id=actor.id, expires_at=now + ttl,
    )
    db.add(row)
    db.flush()
    return row, token


def issue_invite(db: Session, actor: User, email: str, role: str) -> tuple[UserInvite, str]:
    return _issue(db, kind="invite", organization_id=actor.organization_id, email=email, actor=actor, ttl=INVITE_TTL, role=role)


def issue_password_reset(db: Session, actor: User, user: User) -> tuple[UserInvite, str]:
    return _issue(db, kind="password_reset", organization_id=user.organization_id, email=user.email, actor=actor,
                  ttl=RESET_TTL, user_id=user.id)


def issue_email_verification(db: Session, user: User) -> tuple[UserInvite, str]:
    return _issue(db, kind="email_verification", organization_id=user.organization_id, email=user.email, actor=user,
                  ttl=VERIFY_TTL, user_id=user.id)


def redeemable(db: Session, token: str) -> UserInvite:
    """The open link for this token, or 400. Every failure gets the same message."""
    row = db.scalar(_open(select(UserInvite).where(UserInvite.token_hash == _hash(token)), utcnow()))
    if row is None:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK)
    if row.kind != "invite":  # a reset or a verification: the account must still be usable
        user = db.get(User, row.user_id) if row.user_id is not None else None
        if user is None or not user.is_active or user.organization_id != row.organization_id:
            raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=INVALID_LINK)
    return row


def pending_invites_for(db: Session, email: str) -> list[UserInvite]:
    """Open invites for this address, newest first: what someone new signing in with Google may choose from."""
    return list(db.scalars(_open(select(UserInvite).where(
        UserInvite.kind == "invite", UserInvite.email == email.strip().lower(),
    ), utcnow()).order_by(UserInvite.created_at.desc(), UserInvite.id.desc())))


def mark_used(row: UserInvite) -> None:
    row.used_at = utcnow()


def open_invites(db: Session, organization_id: int) -> list[UserInvite]:
    return list(db.scalars(_open(select(UserInvite).where(
        UserInvite.organization_id == organization_id, UserInvite.kind == "invite",
    ), utcnow()).order_by(UserInvite.created_at.desc(), UserInvite.id.desc())))


def revoke(row: UserInvite) -> None:
    if row.used_at is None and row.revoked_at is None:
        row.revoked_at = utcnow()
