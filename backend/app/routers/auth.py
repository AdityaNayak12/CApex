import secrets
from typing import Annotated, Optional
from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import AfterValidator, BaseModel, EmailStr, field_validator
from sqlalchemy.orm import Session

from google.oauth2 import id_token as google_id_token
from google.auth.transport import requests as google_requests

from app.db.session import get_db
from app.db.models import Organization, User
from app.auth.rate_limit import LOGIN_LOCKOUT_SECONDS, LOGIN_MAX_FAILURES, client_ip, limiter
from app.auth.security import hash_password, verify_password, create_access_token, get_google_client_id

router = APIRouter(prefix="/auth", tags=["auth"])

INVALID_CREDENTIALS = "Invalid credentials. If you signed up with Google, use Continue with Google."
# Checked when there is no stored hash, so every failed login pays the same bcrypt cost.
_DUMMY_PASSWORD_HASH = hash_password(secrets.token_urlsafe(16))


PASSWORD_MIN_LENGTH = 12
PASSWORD_MAX_BYTES = 72  # bcrypt only reads the first 72 bytes

NormalizedEmail = Annotated[EmailStr, AfterValidator(lambda value: value.strip().lower())]


class RegisterRequest(BaseModel):
    organization_name: str
    email: NormalizedEmail
    password: str

    @field_validator("password")
    @classmethod
    def password_policy(cls, value: str) -> str:
        if len(value) < PASSWORD_MIN_LENGTH:
            raise ValueError(f"Password must be at least {PASSWORD_MIN_LENGTH} characters.")
        if len(value.encode("utf-8")) > PASSWORD_MAX_BYTES:
            raise ValueError(f"Password must be at most {PASSWORD_MAX_BYTES} bytes.")
        return value


class LoginRequest(BaseModel):
    # No length rule here: accounts created before the policy must still sign in.
    email: NormalizedEmail
    password: str


class GoogleAuthRequest(BaseModel):
    id_token: str
    organization_name: Optional[str] = None


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user_id: int
    organization_id: int
    email: str
    organization_name: str
    role: str


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register(req: RegisterRequest, request: Request, db: Session = Depends(get_db)):
    limiter.hit(f"register:ip:{client_ip(request)}", limit=5, window_seconds=3600)
    existing_user = db.query(User).filter(User.email == req.email).first()
    if existing_user:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="User with this email already exists"
        )

    org = Organization(name=req.organization_name)
    db.add(org)
    db.flush()

    hashed = hash_password(req.password)
    user = User(
        organization_id=org.id,
        email=req.email,
        hashed_password=hashed
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.refresh(org)

    token = create_access_token(user_id=user.id, organization_id=org.id)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user_id=user.id,
        organization_id=org.id,
        email=user.email,
        organization_name=org.name,
        role=user.role,
    )


@router.post("/login", response_model=TokenResponse)
def login(req: LoginRequest, request: Request, db: Session = Depends(get_db)):
    limiter.hit(f"login:ip:{client_ip(request)}", limit=20, window_seconds=60)
    failures_key = f"login:failures:{req.email}"
    limiter.hit(
        failures_key,
        limit=LOGIN_MAX_FAILURES,
        window_seconds=LOGIN_LOCKOUT_SECONDS,
        record=False,
        detail="Too many failed sign-in attempts. Please try again later.",
    )
    user = db.query(User).filter(User.email == req.email).first()
    # Unknown, Google-only and wrong-password logins must look identical (same message, same
    # bcrypt cost, same lockout count) so the response never reveals whether an email has an account.
    stored_hash = user.hashed_password if user and user.hashed_password else _DUMMY_PASSWORD_HASH
    password_ok = verify_password(req.password, stored_hash)
    if not user or not user.hashed_password or not password_ok:
        limiter.record(failures_key, LOGIN_LOCKOUT_SECONDS)
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=INVALID_CREDENTIALS)

    limiter.clear(failures_key)
    token = create_access_token(user_id=user.id, organization_id=user.organization_id)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user_id=user.id,
        organization_id=user.organization_id,
        email=user.email,
        organization_name=user.organization.name,
        role=user.role,
    )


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
            if user.google_sub and user.google_sub != google_sub:
                raise HTTPException(
                    status_code=status.HTTP_401_UNAUTHORIZED,
                    detail="Google account does not match existing user"
                )

            user.google_sub = google_sub
            if not user.email_verified:
                # Password registration has no email-verification flow yet.
                user.hashed_password = None
            user.email_verified = True
            db.commit()
            db.refresh(user)

    if user:
        org = db.query(Organization).filter(Organization.id == user.organization_id).first()
        token = create_access_token(user_id=user.id, organization_id=user.organization_id)
        return TokenResponse(
            access_token=token,
            token_type="bearer",
            user_id=user.id,
            organization_id=user.organization_id,
            email=user.email,
            organization_name=org.name if org else "",
            role=user.role,
        )

    if not req.organization_name or not req.organization_name.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="New account: organization_name is required"
        )

    org = Organization(name=req.organization_name.strip())
    db.add(org)
    db.flush()

    user = User(
        organization_id=org.id,
        email=email,
        hashed_password=None,
        google_sub=google_sub,
        email_verified=True,
    )
    db.add(user)
    db.commit()
    db.refresh(user)
    db.refresh(org)

    token = create_access_token(user_id=user.id, organization_id=org.id)
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        user_id=user.id,
        organization_id=org.id,
        email=user.email,
        organization_name=org.name,
        role=user.role,
    )
