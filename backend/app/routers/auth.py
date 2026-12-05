import secrets
import time
from typing import Annotated, Optional
import jwt
from urllib.parse import quote

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import AfterValidator, BaseModel, EmailStr
from sqlalchemy.orm import Session

from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests

from app import mailer, settings
from app.audit.activity import append_activity
from app.db.session import get_db
from app.db.models import Organization, User
from app.auth import invites
from app.auth.rate_limit import LOGIN_EMAIL_MAX_FAILURES, LOGIN_LOCKOUT_SECONDS, LOGIN_MAX_FAILURES, client_ip, limiter
from app.auth.security import (
    ALGORITHM, MAX_SESSION_HOURS, create_access_token, get_current_user, get_google_client_id, get_secret_key,
    hash_password, revoke_sessions, security_bearer, verify_password,
)

router = APIRouter(prefix="/auth", tags=["auth"])

INVALID_CREDENTIALS = "Invalid credentials. If you signed up with Google, use Continue with Google."
DEACTIVATED = "This account has been deactivated. Contact your firm's administrator."
# Checked when there is no stored hash, so every failed login pays the same bcrypt cost.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))


PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_BYTES = 72  # bcrypt only reads the first 72 bytes


def _password_policy(value: str) -> str:
    if len(value) < PASSWORD_MIN_LENGTH:
        raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters.")
    if len(value.encode("utf-8")) > PASSWORD_MAX_BYTES:
        raise ValueError(f"Password must be at most {PASSWORD_MAX_BYTES} bytes.")
    return value


NormalizedEmail = Annotated[EmailStr, AfterValidator(lambda value: value.strip().lower())]
NewPassword = Annotated[str, AfterValidator(_password_policy)]


class RegisterRequest(BaseModel):
    organization_name: str
    email: NormalizedEmail
    password: NewPassword


class LoginRequest(BaseModel):
    # No length rule here: accounts created before the policy must still sign in.
    email: NormalizedEmail
    password: str


class GoogleAuthRequest(BaseModel):
    id_token: str
    organization_name: Optional[str] = None


class ForgotPasswordRequest(BaseModel):
    email: NormalizedEmail


class InviteTokenRequest(BaseModel):
    token: str


class InviteAcceptRequest(BaseModel):
    token: str
    password: NewPassword


class InviteInfo(BaseModel):
    kind: str
    email: str
    role: Optional[str]
    organization_name: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    organization_id: int
    email: str
    organization_name: str
    role: str


def _token_response(db: Session, user: User, auth_time: int | None = None) -> TokenResponse:
    org = db.get(Organization, user.organization_id)
    return TokenResponse(
        access_token=create_access_token(user_id=user.id, organization_id=user.organization_id, token_version=user.token_version, auth_time=auth_time),
        user_id=user.id,
        organization_id=user.organization_id,
        email=user.email,
        organization_name=org.name if org else "",
        role=user.role,
    )


def _require_open_signup() -> None:
    if not settings.registration_enabled():
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Sign-up is closed. Ask your firm admin for an invite link.")


def _new_org_admin(db: Session, *, organization_name: str, email: str, **user_fields) -> User:
    """Self sign-up creates a firm, and its creator administers it."""
    _require_open_signup()
    org = Organization(name=organization_name)
    db.add(org)
    db.flush()
    user = User(organization_id=org.id, email=email, role="admin", **user_fields)
    db.add(user)
    db.commit()
    db.refresh(user)
    return user


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    limiter.hit(f"register:ip:{client_ip(request)}", limit=5, window_seconds=3600)
    existing_user = db.query(User).filter(User.email == req.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User with this email already exists"
        )
    user = _new_org_admin(db, organization_name=req.organization_name, email=req.email, hashed_password=hash_password(req.password))
    return _token_response(db, user)


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    ip = client_ip(request)
    limiter.hit(f"login:ip:{ip}", limit=20, window_seconds=60)
    failure_limits = {
        f"login:failures:{ip}:{req.email}": LOGIN_MAX_FAILURES,
        f"login:failures:{req.email}": LOGIN_EMAIL_MAX_FAILURES,
    }
    for failures_key, limit in failure_limits.items():
        limiter.hit(
            failures_key,
            limit=limit,
            window_seconds=LOGIN_LOCKOUT_SECONDS,
            record=False,
            detail="Too many failed sign-in attempts. Please try again later.",
        )
    user = db.query(User).filter(User.email == req.email).first()
    # Unknown, Google-only, deactivated and wrong-password logins must look identical (same message,
    # same bcrypt cost, same lockout count) so the response never reveals whether an email has an account.
    stored_hash = user.hashed_password if user and user.hashed_password else _DUMMY_PASSWORD_HASH
    password_ok = verify_password(req.password, stored_hash)
    if not user or not user.hashed_password or not user.is_active or not password_ok:
        for failures_key in failure_limits:
            limiter.record(failures_key, LOGIN_LOCKOUT_SECONDS)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_CREDENTIALS)

    for failures_key in failure_limits:
        limiter.clear(failures_key)
    return _token_response(db, user)


@router.post("/refresh", response_model=TokenResponse)
def refresh_token(
    credentials: HTTPAuthorizationCredentials = Depends(security_bearer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Swap a still-valid token for a fresh one. get_current_user has already checked the signature, expiry,
    that the user is active and that the token was not revoked; this adds the cap on total session length."""
    limiter.hit(f"refresh:user:{user.id}", limit=30, window_seconds=3600)
    # Expiry was just checked by get_current_user; checking again could fail on a token that expired in between (a 500).
    claims = jwt.decode(credentials.credentials, get_secret_key(), algorithms=[ALGORITHM], options={"verify_exp": False})
    auth_time = claims.get("auth_time")
    if type(auth_time) is not int or auth_time <= 0:
        auth_time = claims.get("iat")  # tokens from before auth_time count from when they were issued
    auth_time = auth_time if type(auth_time) is int and auth_time > 0 else 0  # anything else is treated as ancient
    if time.time() - auth_time > MAX_SESSION_HOURS * 3600:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Your session has reached its maximum length. Please sign in again.")
    return _token_response(db, user, auth_time=auth_time)


@router.post("/google", response_model=TokenResponse)
def auth_google(req: GoogleAuthRequest, request: Request, db: Session = Depends(get_db)):
    limiter.hit(f"google:ip:{client_ip(request)}", limit=20, window_seconds=60)
    google_client_id = get_google_client_id()

    try:
        id_info = google_id_token.verify_oauth2_token(
            req.id_token,
            google_requests.Request(),
            google_client_id
        )
    except ValueError:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google token"
        )

    email = (id_info.get("email") or "").strip().lower()
    if not email or not id_info.get("email_verified"):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google token: email not verified"
        )

    google_sub = id_info.get("sub")
    if not google_sub:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid Google token: subject not found"
        )

    user = db.query(User).filter(User.google_sub == google_sub).first()

    if user is None:
        user = db.query(User).filter(User.email == email).first()

        if user:
            if not user.is_active:  # before linking: a closed account must not get a sign-in method back
                raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=DEACTIVATED)
            if user.google_sub and user.google_sub != google_sub:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Google account does not match existing user"
                )

            user.google_sub = google_sub
            if not user.email_verified:
                # Password registration has no email-verification flow yet.
                user.hashed_password = None
                revoke_sessions(user)  # whoever registered this address with a password is signed out
            user.email_verified = True
            db.commit()
            db.refresh(user)

    if user:
        if not user.is_active:
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=DEACTIVATED)
        return _token_response(db, user)

    # Google has verified this address, which is enough to accept an invite sent to it.
    invite = invites.pending_invite_for(db, email)
    if invite is not None:
        user = User(organization_id=invite.organization_id, email=email, role=invite.role or "preparer",
                    google_sub=google_sub, email_verified=True)
        db.add(user)
        invites.mark_used(invite)
        db.commit()
        db.refresh(user)
        return _token_response(db, user)

    _require_open_signup()  # before asking for a firm name that would be refused anyway
    if not req.organization_name or not req.organization_name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="New account: organization_name is required"
        )
    user = _new_org_admin(db, organization_name=req.organization_name.strip(), email=email,
                          google_sub=google_sub, email_verified=True)
    return _token_response(db, user)


@router.post("/invite/inspect", response_model=InviteInfo)
def inspect_invite(req: InviteTokenRequest, request: Request, db: Session = Depends(get_db)):
    """What a one-time link is for, so the page can show the firm and address before accepting."""
    limiter.hit(f"invite:ip:{client_ip(request)}", limit=30, window_seconds=600)
    row = invites.redeemable(db, req.token)
    org = db.get(Organization, row.organization_id)
    return InviteInfo(kind=row.kind, email=row.email, role=row.role, organization_name=org.name if org else "")


@router.post("/invite/accept", response_model=TokenResponse)
def accept_invite(req: InviteAcceptRequest, request: Request, db: Session = Depends(get_db)):
    """Redeem an invite (creates the account) or a password reset (sets a new password)."""
    limiter.hit(f"invite:ip:{client_ip(request)}", limit=30, window_seconds=600)
    row = invites.redeemable(db, req.token)
    if row.kind == "password_reset":
        user = db.get(User, row.user_id)
        user.hashed_password = hash_password(req.password)
        revoke_sessions(user)
    else:
        if db.query(User).filter(User.email == row.email).first() is not None:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="An account with this email already exists. Sign in instead.")
        user = User(organization_id=row.organization_id, email=row.email, role=row.role or "preparer",
                    hashed_password=hash_password(req.password))
        db.add(user)
    invites.mark_used(row)
    db.commit()
    db.refresh(user)
    # shortcut: clears this IP's pair and the email backstop only; other IPs' pair counters expire after the lockout window.
    limiter.clear(f"login:failures:{client_ip(request)}:{user.email}")
    limiter.clear(f"login:failures:{user.email}")
    return _token_response(db, user)


@router.post("/forgot-password", status_code=status.HTTP_202_ACCEPTED)
def forgot_password(req: ForgotPasswordRequest, request: Request, background: BackgroundTasks, db: Session = Depends(get_db)):
    """Email a one-time reset link. The answer is the same whether or not the address has an account."""
    if not settings.password_reset_email_enabled():
        raise HTTPException(status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                            detail="Email reset is not set up. Ask your firm's administrator for a reset link.")
    limiter.hit(f"forgot:ip:{client_ip(request)}", limit=10, window_seconds=3600)
    limiter.hit(f"forgot:email:{req.email}", limit=3, window_seconds=3600)  # stops mailbombing one address
    user = db.query(User).filter(User.email == req.email).first()
    if user is not None and user.is_active:
        row, token = invites.issue_password_reset(db, user, user)
        append_activity(db, actor_id=user.id, organization_id=user.organization_id, action="user.password_reset_requested",
                        object_type="user", object_id=user.id, metadata={"expires_at": row.expires_at.isoformat()})
        db.commit()
        background.add_task(mailer.send_password_reset, user.email, f"{settings.app_base_url()}/invite?token={quote(token)}")
    return {"detail": "If that address has an account, a reset link is on its way."}


@router.post("/logout-all", status_code=status.HTTP_204_NO_CONTENT)
def logout_all(user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    """Sign this user out on every device, including the one making the request."""
    revoke_sessions(user)
    db.commit()
