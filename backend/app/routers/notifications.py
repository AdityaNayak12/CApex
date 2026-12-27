"""In-app notifications: what other people did on the user's engagements, with one read mark per user.

Built from the audit activity log, so it adds no new write sites. Only a short list of actions that a
colleague would want to hear about is shown, never the user's own, and never older than two weeks.
"""

from datetime import timedelta

from fastapi import APIRouter, Depends
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.audit.activity import client_engagement_ids
from app.audit.evidence import EvidenceFile, client_can_see_file
from app.audit.planning import Engagement
from app.auth.security import get_current_user
from app.clock import utcnow
from app.db.models import AuditActivity, User
from app.db.session import get_db

router = APIRouter(tags=["notifications"])

WINDOW = timedelta(days=14)
LIMIT = 30

# action -> phrase after the actor's name; {to} is the target status when the activity recorded one.
PHRASES = {
    "review_point.created": "raised a review point",
    "review_point.status_changed": "moved a review point to {to}",
    "engagement.approved": "approved the engagement",
    "engagement.locked": "locked the engagement",
    "audit_pack.generated": "built an audit pack",
    "audit_pack.approved": "approved the audit pack",
    "audit_pack.issued": "issued the audit pack",
    "audit_pack.locked": "locked the audit pack",
    "workpaper.review_note_added": "added a review note on a workpaper",
    "reconciliation.status_changed": "moved a reconciliation to {to}",
    "evidence.request_created": "requested evidence",
    "evidence.requests_sent": "sent document requests",
    "evidence.request_transition": "moved an evidence request to {to}",
    "evidence.version_uploaded": "uploaded evidence",
    "evidence.comment_added": "commented on evidence",
}
PLANNING_PREFIX = "engagement.planning_"
# Client users are evidence-only, so they hear about evidence and nothing else.
CLIENT_ACTIONS = [action for action in PHRASES if action.startswith("evidence.")]


def _phrase(action: str, metadata: dict) -> str:
    if action.startswith(PLANNING_PREFIX):
        return "set planning to " + action[len(PLANNING_PREFIX):].replace("_", " ")
    phrase = PHRASES[action]
    if "{to}" not in phrase:
        return phrase
    to = str(metadata.get("to_status") or "").replace("_", " ")
    return phrase.format(to=to) if to else phrase.replace(" to {to}", "")


def _visible(user: User):
    """Activity this user may hear about, newest window only, never their own."""
    actions = CLIENT_ACTIONS if user.role == "client" else list(PHRASES)
    kinds = AuditActivity.action.in_(actions)
    if user.role != "client":
        kinds = or_(kinds, AuditActivity.action.like(PLANNING_PREFIX.replace("_", r"\_") + "%", escape="\\"))
    query = [
        AuditActivity.organization_id == user.organization_id,
        AuditActivity.engagement_id.is_not(None),
        or_(AuditActivity.actor_id.is_(None), AuditActivity.actor_id != user.id),
        AuditActivity.created_at >= utcnow() - WINDOW,
        kinds,
    ]
    if user.role == "client":
        query.append(AuditActivity.engagement_id.in_(client_engagement_ids(user)))
        query.append(or_(AuditActivity.object_type != "evidence_file",
                         AuditActivity.object_id.in_(select(EvidenceFile.id).where(client_can_see_file()))))
    return query


def _unread(user: User):
    return [AuditActivity.created_at > user.notifications_seen_at] if user.notifications_seen_at else []


@router.get("/notifications")
def list_notifications(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    rows = db.scalars(select(AuditActivity).where(*_visible(current_user)).order_by(AuditActivity.created_at.desc(), AuditActivity.id.desc()).limit(LIMIT)).all()
    unread = db.scalar(select(func.count()).select_from(AuditActivity).where(*_visible(current_user), *_unread(current_user))) or 0
    actors = {u.id: u for u in db.scalars(select(User).where(User.id.in_({r.actor_id for r in rows if r.actor_id})))}
    engagements = {e.id: e.name for e in db.scalars(select(Engagement).where(Engagement.id.in_({r.engagement_id for r in rows})))}
    seen = current_user.notifications_seen_at
    items = []
    for row in rows:
        actor = actors.get(row.actor_id)
        name = actor.email.split("@")[0] if actor else "Someone"
        items.append({
            "id": row.id,
            "action": row.action,
            "text": f"{name} {_phrase(row.action, row.metadata_json or {})}",
            "engagement_id": row.engagement_id,
            "engagement_name": engagements.get(row.engagement_id),
            "created_at": row.created_at,
            "unread": seen is None or row.created_at > seen,
        })
    return {"unread": unread, "items": items}


@router.post("/notifications/read")
def mark_notifications_read(current_user: User = Depends(get_current_user), db: Session = Depends(get_db)):
    current_user.notifications_seen_at = utcnow()
    db.commit()
    return {"unread": 0}
