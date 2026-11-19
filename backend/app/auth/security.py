from datetime import datetime, timedelta, timezone
from typing import Any, Dict
import bcrypt
import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials
from sqlalchemy.orm import Session

from app import settings
from app.db.session import get_db
from app.db.models import User

ALGORITHM = "HS256"
# A token is good for an hour. An active browser tab renews it through /auth/refresh, but no token outlives
# MAX_SESSION_HOURS after the real sign-in, the same total a stolen token had before tokens became renewable.
ACCESS_TOKEN_EXPIRE_MINUTES = 60
MAX_SESSION_HOURS = 8

security_bearer = HTTPBearer()


get_secret_key = settings.secret_key
get_google_client_id = settings.google_client_id


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=settings.bcrypt_rounds())
    hashed = bcrypt.hashpw(plain_password.encode("utf-8"), salt)
    return hashed.decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    if len(plain_password.encode("utf-8")) > 72:  # bcrypt 5 raises past 72 bytes; such a password never matches
        return False
    return bcrypt.checkpw(plain_password.encode("utf-8"), hashed_password.encode("utf-8"))


def create_access_token(user_id: int, organization_id: int, token_version: int = 0, auth_time: int | None = None) -> str:
    """`auth_time` is when the user actually signed in; a refreshed token carries the original value forward."""
    secret_key = get_secret_key()
    now = datetime.now(timezone.utc)
    signed_in = int(now.timestamp()) if auth_time is None else auth_time
    # Never past the session cap: a renewal near the end gets a shorter token, not a full hour.
    expires = min(int((now + timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)).timestamp()), signed_in + MAX_SESSION_HOURS * 3600)
    payload: Dict[str, Any] = {
        "sub": str(user_id),
        "user_id": user_id,
        "organization_id": organization_id,
        "tv": token_version,
        "iat": int(now.timestamp()),
        "auth_time": signed_in,
        "exp": expires,
    }
    return jwt.encode(payload, secret_key, algorithm=ALGORITHM)


def get_current_user(
    credentials: HTTPAuthorizationCredentials = Depends(security_bearer),
    db: Session = Depends(get_db)
) -> User:
    credentials_exception = HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail="Could not validate credentials",
        headers={"WWW-Authenticate": "Bearer"},
    )
    
    token = credentials.credentials
    try:
        secret_key = get_secret_key()
        payload = jwt.decode(token, secret_key, algorithms=[ALGORITHM])
        user_id = payload.get("user_id")
        if user_id is None:
            raise credentials_exception
    except jwt.PyJWTError:
        raise credentials_exception
        
    user = db.query(User).filter(User.id == user_id).first()
    # A token minted before the last revocation (or before versions existed) carries a stale or missing "tv".
    if user is None or not user.is_active or payload.get("tv") != user.token_version:
        raise credentials_exception
        
    return user


def revoke_sessions(user: User) -> None:
    """Invalidate every access token already issued to this user; the caller commits."""
    user.token_version = (user.token_version or 0) + 1
