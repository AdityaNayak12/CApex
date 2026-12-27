"""One search over an engagement's findings, workpapers, evidence, review points and reconciliations.

Scoped to a single engagement on purpose: it is the unit people work in, it keeps client users to what they
may see, and it needs no cross-engagement ranking. Pages are matched in the browser, not here.
"""

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.audit.activity import get_engagement
from app.audit.controls import ReviewPoint
from app.audit.evidence import EvidenceFile, EvidenceRequest, client_can_see_file
from app.audit.reconciliations import Reconciliation
from app.audit.workpapers import Workpaper
from app.auth.security import get_current_user
from app.db.models import AuditException, User
from app.db.session import get_db
from app.routers.findings import _scoped_query, _search

router = APIRouter(tags=["search"])

PER_KIND = 5


def _short(text: str | None, size: int = 110) -> str:
    text = (text or "").strip()
    return text if len(text) <= size else text[: size - 1] + "…"


@router.get("/engagements/{engagement_id}/search")
def search_engagement(
    engagement_id: int,
    q: str = Query(..., min_length=2, max_length=100),
    current_user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    engagement = get_engagement(db, engagement_id, current_user, auditors_only=False)
    text = q.strip()
    if len(text) < 2:
        return {"results": []}
    results: list[dict] = []

    # Client users are evidence-only, so evidence is all they can find.
    requests = select(EvidenceRequest).where(EvidenceRequest.engagement_id == engagement.id, EvidenceRequest.title.icontains(text, autoescape=True))
    files = select(EvidenceFile).where(EvidenceFile.engagement_id == engagement.id, EvidenceFile.name.icontains(text, autoescape=True))
    if current_user.role == "client":
        requests = requests.where(EvidenceRequest.published_at.is_not(None))  # drafts the firm has not sent
        files = files.where(client_can_see_file())
    for row in db.scalars(requests.order_by(EvidenceRequest.id.desc()).limit(PER_KIND)):
        results.append({"kind": "evidence_request", "id": row.id, "title": _short(row.title), "detail": f"Evidence request · {row.status.replace('_', ' ')}"})
    for row in db.scalars(files.order_by(EvidenceFile.id.desc()).limit(PER_KIND)):
        results.append({"kind": "evidence_file", "id": row.id, "title": _short(row.name), "detail": "Evidence file"})
    if current_user.role == "client":
        return {"results": results}

    for row in db.scalars(_search(_scoped_query(db, engagement), text).order_by(AuditException.id.desc()).limit(PER_KIND)):
        results.append({"kind": "finding", "id": row.id, "title": _short(row.message), "detail": f"Finding F-{row.id:04d} · {row.rule_id or row.rule_name} · {row.status}"})
    for row in db.scalars(select(Workpaper).where(Workpaper.engagement_id == engagement.id, Workpaper.name.icontains(text, autoescape=True)).order_by(Workpaper.id.desc()).limit(PER_KIND)):
        results.append({"kind": "workpaper", "id": row.id, "title": _short(row.name), "detail": f"Workpaper · {row.status}"})
    for row in db.scalars(select(ReviewPoint).where(ReviewPoint.engagement_id == engagement.id, ReviewPoint.title.icontains(text, autoescape=True)).order_by(ReviewPoint.id.desc()).limit(PER_KIND)):
        results.append({"kind": "review_point", "id": row.id, "title": _short(row.title), "detail": f"Review point · {row.status.replace('_', ' ')}"})
    for row in db.scalars(select(Reconciliation).where(Reconciliation.engagement_id == engagement.id, Reconciliation.status != "discarded", Reconciliation.kind.icontains(text, autoescape=True)).order_by(Reconciliation.id.desc()).limit(PER_KIND)):
        results.append({"kind": "reconciliation", "id": row.id, "title": row.kind.replace("_", " ").upper(), "detail": f"Reconciliation · {row.status.replace('_', ' ')}"})
    return {"results": results}
