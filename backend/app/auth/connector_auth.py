import logging
import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional

from fastapi import Depends, Header, HTTPException, status
from sqlalchemy.orm import Session

from app.db.models import ConnectorToken, User
from app.db.session import get_db

logger = logging.getLogger(__name__)

TOKEN_PREFIX = "tcn_"
DISPLAY_PREFIX_LENGTH = 8
REQUIRED_SCOPE = "ingest"
LAST_USED_THROTTLE = timedelta(seconds=60)
TOKEN_MANAGER_ROLES = frozenset({"admin", "partner", "manager"})


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def mint_token() -> tuple[str, str, str]:
    """Return (plaintext, display_prefix, sha256_hex). Plaintext is never stored."""
    plaintext = f"{TOKEN_PREFIX}{secrets.token_urlsafe(32)}"
    prefix = plaintext[len(TOKEN_PREFIX):len(TOKEN_PREFIX) + DISPLAY_PREFIX_LENGTH]
    return plaintext, prefix, hash_token(plaintext)


def _token_invalid() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail={
            "code": "token_invalid",
            "message": "Connector token is invalid or revoked. Pair the connector again.",
        },
    )


def _naive_utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def get_connector_token(
    authorization: Optional[str] = Header(None),
    db: Session = Depends(get_db),
) -> ConnectorToken:
    if not authorization:
        raise _token_invalid()
    scheme, _, credential = authorization.partition(" ")
    credential = credential.strip()
    if scheme.lower() != "bearer" or not credential:
        raise _token_invalid()

    digest = hash_token(credential)
    row = db.query(ConnectorToken).filter(ConnectorToken.token_hash == digest).first()
    if row is None or not hmac.compare_digest(row.token_hash, digest) or row.revoked_at is not None:
        raise _token_invalid()

    if REQUIRED_SCOPE not in row.scopes.replace(",", " ").split():
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={"code": "scope_missing", "message": "Connector token lacks the 'ingest' scope."},
        )

    now = _naive_utc_now()
    if row.last_used_at is None or now - row.last_used_at > LAST_USED_THROTTLE:
        row.last_used_at = now
        try:
            db.commit()
        except Exception:  # best-effort bookkeeping must never fail a valid request
            logger.warning("Could not record connector token use", exc_info=True)
            db.rollback()
    return row


def require_token_manager(user: User) -> None:
    if user.role not in TOKEN_MANAGER_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "forbidden_role",
                "message": "Only admins, partners, and managers can manage connector tokens.",
            },
        )
