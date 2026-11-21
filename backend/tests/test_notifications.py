import uuid
from datetime import timedelta

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.audit.planning import EngagementMember
from app.auth.security import create_access_token, hash_password
from app.clock import utcnow
from app.db.models import AuditActivity, User
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
PASSWORD = "Password123!"


def _register():
    response = client.post("/auth/register", json={"organization_name": f"Notify Firm {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex[:8]}@example.com", "password": PASSWORD})
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        user = db.scalar(select(User).where(User.email == response.json()["email"]))
        return {"Authorization": f"Bearer {response.json()['access_token']}"}, user.organization_id, user.id


def _user(org_id: int, role: str, name: str):
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{name}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, org_id)}"}, user.id


def _engagement(headers, name="FY25") -> int:
    entity = client.post("/entities", headers=headers, json={"name": f"Client {uuid.uuid4().hex[:6]}", "materiality_threshold": "1000.00"}).json()["id"]
    response = client.post("/engagements", headers=headers, json={"entity_id": entity, "name": name, "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _activity(org_id, actor_id, engagement_id, action, metadata=None, age=timedelta(0)):
    with TestingSessionLocal() as db:
        db.add(AuditActivity(organization_id=org_id, actor_id=actor_id, engagement_id=engagement_id, action=action, object_type="x", object_id=1, metadata_json=metadata or {}, created_at=utcnow() - age))
        db.commit()


def test_notifications_need_a_login():
    assert client.get("/notifications").status_code == 401
    assert client.post("/notifications/read").status_code == 401


def test_others_activity_is_listed_newest_first_and_your_own_is_not():
    admin, org, admin_id = _register()
    _, peer_id = _user(org, "preparer", "asha")
    engagement = _engagement(admin, "FY25 audit")
    _activity(org, peer_id, engagement, "review_point.created", age=timedelta(hours=2))
    _activity(org, peer_id, engagement, "review_point.status_changed", {"to_status": "in_progress"}, age=timedelta(hours=1))
    _activity(org, admin_id, engagement, "review_point.created")

    body = client.get("/notifications", headers=admin).json()

    assert body["unread"] == 2
    assert [item["text"] for item in body["items"]] == ["asha moved a review point to in progress", "asha raised a review point"]
    assert body["items"][0]["engagement_name"] == "FY25 audit"
    assert all(item["unread"] for item in body["items"])


def test_planning_and_status_phrases():
    admin, org, _ = _register()
    _, peer_id = _user(org, "manager", "ravi")
    engagement = _engagement(admin)
    _activity(org, peer_id, engagement, "engagement.planning_under_review", age=timedelta(minutes=2))
    _activity(org, peer_id, engagement, "reconciliation.status_changed", age=timedelta(minutes=1))

    texts = [item["text"] for item in client.get("/notifications", headers=admin).json()["items"]]

    assert texts == ["ravi moved a reconciliation", "ravi set planning to under review"]


def test_only_notifiable_recent_actions_of_the_own_firm_are_listed():
    admin, org, _ = _register()
    _, peer_id = _user(org, "preparer", "asha")
    engagement = _engagement(admin)
    _activity(org, peer_id, engagement, "analytics.mapping_saved")
    _activity(org, peer_id, engagement, "audit_pack.approved", age=timedelta(days=15))
    _activity(org, peer_id, engagement, "audit_pack.issued")
    other, other_org, other_id = _register()
    _activity(other_org, other_id, _engagement(other), "audit_pack.issued")

    items = client.get("/notifications", headers=admin).json()["items"]

    assert [item["action"] for item in items] == ["audit_pack.issued"]


def test_marking_read_clears_the_count_until_something_newer_arrives():
    admin, org, _ = _register()
    _, peer_id = _user(org, "preparer", "asha")
    engagement = _engagement(admin)
    _activity(org, peer_id, engagement, "evidence.version_uploaded", age=timedelta(minutes=5))

    assert client.get("/notifications", headers=admin).json()["unread"] == 1
    assert client.post("/notifications/read", headers=admin).json() == {"unread": 0}
    after_read = client.get("/notifications", headers=admin).json()
    assert after_read["unread"] == 0
    assert [item["unread"] for item in after_read["items"]] == [False]

    _activity(org, peer_id, engagement, "evidence.comment_added", age=-timedelta(seconds=30))
    newer = client.get("/notifications", headers=admin).json()
    assert newer["unread"] == 1
    assert [item["unread"] for item in newer["items"]] == [True, False]


def test_a_client_hears_only_evidence_activity_on_their_own_engagements():
    admin, org, admin_id = _register()
    client_headers, client_id = _user(org, "client", "cathy")
    own, other = _engagement(admin, "Mine"), _engagement(admin, "Not mine")
    with TestingSessionLocal() as db:
        db.add(EngagementMember(engagement_id=own, user_id=client_id, role="client"))
        db.commit()
    _activity(org, admin_id, own, "evidence.request_created", age=timedelta(minutes=3))
    _activity(org, admin_id, own, "audit_pack.issued", age=timedelta(minutes=2))
    _activity(org, admin_id, other, "evidence.request_created", age=timedelta(minutes=1))

    items = client.get("/notifications", headers=client_headers).json()["items"]

    assert [(item["action"], item["engagement_name"]) for item in items] == [("evidence.request_created", "Mine")]
