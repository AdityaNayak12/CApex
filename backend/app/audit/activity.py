from typing import Any

from fastapi import HTTPException, status
from sqlalchemy.orm import Session

from app.db.models import AuditActivity


def append_activity(
    db: Session,
    *,
    actor_id: int,
    organization_id: int,
    action: str,
    object_type: str,
    object_id: int,
    entity_id: int | None = None,
    engagement_id: int | None = None,
    metadata: dict[str, Any] | None = None,
) -> AuditActivity:
    row = AuditActivity(
        actor_id=actor_id,
        organization_id=organization_id,
        action=action,
        object_type=object_type,
        object_id=object_id,
        entity_id=entity_id,
        engagement_id=engagement_id,
        metadata_json=dict(metadata or {}),
    )
    db.add(row)
    db.flush()
    return row


def require_role(user: Any, *roles: str) -> None:
    if getattr(user, "role", None) not in roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")
