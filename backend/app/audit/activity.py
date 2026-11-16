from typing import Any

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.db.models import AuditActivity, Entity, User, VALID_ROLES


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
    actor = db.get(User, actor_id)
    if actor is None or actor.organization_id != organization_id:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Actor is outside the organization")

    if entity_id is not None:
        entity = db.get(Entity, entity_id)
        if entity is None or entity.organization_id != organization_id:
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Entity is outside the organization")
    if engagement_id is not None:
        from app.audit.planning import Engagement
        engagement = db.get(Engagement, engagement_id)
        if engagement is None or engagement.organization_id != organization_id or (entity_id is not None and engagement.entity_id != entity_id):
            raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Engagement is outside the organization or entity")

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
    user_role = getattr(user, "role", None)
    if user_role not in VALID_ROLES or user_role not in roles:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Insufficient role")


def require_auditor(user: Any) -> None:
    """Apply the platform-wide evidence-only policy for client users."""
    require_role(user, "admin", "partner", "manager", "preparer")


def client_engagement_ids(user: User):
    """Subquery of engagement ids a client user is an active member of."""
    from app.audit.planning import EngagementMember  # planning imports this module

    return select(EngagementMember.engagement_id).where(EngagementMember.user_id == user.id, EngagementMember.is_active.is_(True))


def get_engagement(db: Session, engagement_id: int, user: User, *, auditors_only: bool = True):
    """The engagement if it belongs to the user's firm, else 404. Client users are refused unless auditors_only=False,
    and then only see engagements they are an active member of."""
    from app.audit.planning import Engagement  # planning imports this module

    if auditors_only:
        require_auditor(user)
    query = select(Engagement).where(Engagement.id == engagement_id, Engagement.organization_id == user.organization_id)
    if getattr(user, "role", None) == "client":
        query = query.where(Engagement.id.in_(client_engagement_ids(user)))
    row = db.scalar(query)
    if row is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Engagement not found")
    return row
