"""Acceptance tests for the P1 spec item H4: /engagements/{id}/planning/approve and /planning/lock.

Both now delegate to ControlService.approve_engagement / lock_engagement. Written from the criteria.
"""

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditActivity, User
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
PASSWORD = "Password123!"


def _register():
    response = client.post("/auth/register", json={
        "organization_name": f"H4 Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(org_id: int, role: str) -> dict[str, str]:
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}


def _engagement(headers) -> int:
    entity = client.post("/entities", headers=headers, json={"name": "H4 Client", "materiality_threshold": "1000.00"})
    assert entity.status_code == 201, entity.text
    response = client.post("/engagements", headers=headers, json={
        "entity_id": entity.json()["id"], "name": f"FY25 {uuid.uuid4().hex[:6]}", "period_start": "2025-04-01", "period_end": "2026-03-31",
    })
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _action(headers, engagement_id: int, action: str, note: str | None = None):
    body = {} if note is None else {"note": note}
    return client.post(f"/engagements/{engagement_id}/planning/{action}", headers=headers, json=body)


def _status(headers, engagement_id: int) -> str:
    response = client.get(f"/engagements/{engagement_id}", headers=headers)
    assert response.status_code == 200, response.text
    return response.json()["status"]


def _under_review(headers, engagement_id: int) -> None:
    assert _action(headers, engagement_id, "prepare").status_code == 200
    assert _action(headers, engagement_id, "submit").status_code == 200
    assert _status(headers, engagement_id) == "under_review"


def _actions(engagement_id: int) -> list[str]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(AuditActivity.action).where(AuditActivity.engagement_id == engagement_id).order_by(AuditActivity.id)))


def _blocking_point(headers, engagement_id: int, title: str = "Open blocker") -> int:
    response = client.post(f"/engagements/{engagement_id}/review-queue", headers=headers, json={"title": title, "blocking": True, "priority": "high"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


# --- approve and lock: happy path and the state machine they keep ---


def test_partner_approves_then_locks_through_the_planning_routes():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)

    approved = _action(headers, engagement_id, "approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"
    assert approved.json()["partner_review_state"] == "approved"

    locked = _action(headers, engagement_id, "lock")
    assert locked.status_code == 200, locked.text
    assert locked.json()["status"] == "locked"
    assert locked.json()["partner_review_state"] == "locked"

    actions = _actions(engagement_id)
    assert "engagement.approved" in actions and "engagement.locked" in actions


def test_approve_and_lock_write_the_controlservice_activities_with_from_and_to():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    _action(headers, engagement_id, "approve")
    _action(headers, engagement_id, "lock")
    with TestingSessionLocal() as db:
        rows = {row.action: row for row in db.scalars(select(AuditActivity).where(AuditActivity.engagement_id == engagement_id)).all()}
    assert rows["engagement.approved"].metadata_json == {"from_status": "under_review", "to_status": "approved"}
    assert rows["engagement.locked"].metadata_json == {"from_status": "approved", "to_status": "locked"}
    assert rows["engagement.approved"].actor_id is not None


@pytest.mark.parametrize("role", ["manager", "preparer"])
def test_manager_and_preparer_cannot_approve(role):
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    response = _action(_user(org_id, role), engagement_id, "approve")
    assert response.status_code == 403, response.text
    assert _status(headers, engagement_id) == "under_review"


def test_admin_may_approve_and_lock():
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    admin = _user(org_id, "admin")
    assert _action(admin, engagement_id, "approve").status_code == 200
    assert _action(admin, engagement_id, "lock").status_code == 200


@pytest.mark.parametrize("role", ["manager", "preparer"])
def test_manager_and_preparer_cannot_lock(role):
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    assert _action(headers, engagement_id, "approve").status_code == 200
    response = _action(_user(org_id, role), engagement_id, "lock")
    assert response.status_code == 403, response.text
    assert _status(headers, engagement_id) == "approved"


def test_client_role_cannot_approve_or_lock():
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    client_headers = _user(org_id, "client")
    assert _action(client_headers, engagement_id, "approve").status_code in (403, 404)
    assert _status(headers, engagement_id) == "under_review"


def test_approve_is_idempotent_and_records_one_activity():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    first = _action(headers, engagement_id, "approve")
    second = _action(headers, engagement_id, "approve")
    assert first.status_code == 200, first.text
    assert second.status_code == 200, second.text
    assert second.json()["status"] == "approved"
    assert _actions(engagement_id).count("engagement.approved") == 1


def test_lock_before_approval_is_409_and_the_engagement_stays_put():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    response = _action(headers, engagement_id, "lock")
    assert response.status_code == 409, response.text
    assert _status(headers, engagement_id) == "under_review"


def test_lock_twice_is_409_the_second_time():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    _action(headers, engagement_id, "approve")
    assert _action(headers, engagement_id, "lock").status_code == 200
    again = _action(headers, engagement_id, "lock")
    assert again.status_code == 409, again.text


@pytest.mark.parametrize("prepare_steps", [0, 1])
def test_approve_before_under_review_is_409(prepare_steps):
    headers, _ = _register()
    engagement_id = _engagement(headers)
    for _ in range(prepare_steps):
        assert _action(headers, engagement_id, "prepare").status_code == 200
    response = _action(headers, engagement_id, "approve")
    assert response.status_code == 409, response.text
    assert _status(headers, engagement_id) == ("prepared" if prepare_steps else "draft")


# --- approve with a blocking review point ---


def test_approve_is_refused_while_a_blocking_review_point_is_open():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    _blocking_point(headers, engagement_id)
    response = _action(headers, engagement_id, "approve")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Blocking review points must be resolved before approval"
    assert _status(headers, engagement_id) == "under_review"
    assert "engagement.approved" not in _actions(engagement_id)


def test_approve_is_refused_while_a_blocking_point_is_in_progress():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    point_id = _blocking_point(headers, engagement_id)
    moved = client.patch(f"/engagements/{engagement_id}/review-queue/{point_id}", headers=headers, json={"status": "in_progress"})
    assert moved.status_code == 200, moved.text
    response = _action(headers, engagement_id, "approve")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Blocking review points must be resolved before approval"


def test_approve_succeeds_once_the_blocking_point_is_resolved():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    point_id = _blocking_point(headers, engagement_id)
    assert _action(headers, engagement_id, "approve").status_code == 409
    resolved = client.patch(f"/engagements/{engagement_id}/review-queue/{point_id}", headers=headers, json={"status": "resolved", "resolution": "Evidence obtained"})
    assert resolved.status_code == 200, resolved.text
    response = _action(headers, engagement_id, "approve")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "approved"


def test_a_waived_blocking_point_does_not_block_approval():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    point_id = _blocking_point(headers, engagement_id)
    waived = client.patch(f"/engagements/{engagement_id}/review-queue/{point_id}", headers=headers, json={"status": "waived", "resolution": "Immaterial"})
    assert waived.status_code == 200, waived.text
    assert _action(headers, engagement_id, "approve").status_code == 200


def test_a_non_blocking_review_point_does_not_block_approval():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    created = client.post(f"/engagements/{engagement_id}/review-queue", headers=headers, json={"title": "Minor note", "blocking": False})
    assert created.status_code == 201, created.text
    assert _action(headers, engagement_id, "approve").status_code == 200


def test_blocked_approval_by_a_manager_is_403_not_409():
    # The role check comes first, so a manager learns nothing about the blocker.
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    _blocking_point(headers, engagement_id)
    response = _action(_user(org_id, "manager"), engagement_id, "approve")
    assert response.status_code == 403, response.text


# --- draft, prepared and under_review transitions stay as they were ---


def test_prepare_submit_and_reject_keep_their_activities_and_rules():
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    preparer = _user(org_id, "preparer")
    prepared = _action(preparer, engagement_id, "prepare")
    assert prepared.status_code == 200, prepared.text
    assert prepared.json()["status"] == "prepared"
    submitted = _action(_user(org_id, "manager"), engagement_id, "submit")
    assert submitted.status_code == 200, submitted.text
    assert submitted.json()["status"] == "under_review"
    rejected_no_note = _action(headers, engagement_id, "reject")
    assert rejected_no_note.status_code == 422, rejected_no_note.text
    rejected = _action(headers, engagement_id, "reject", note="Needs the bank confirmations")
    assert rejected.status_code == 200, rejected.text
    assert rejected.json()["status"] == "draft"
    assert rejected.json()["rejection_note"] == "Needs the bank confirmations"
    actions = _actions(engagement_id)
    assert "engagement.planning_prepared" in actions
    assert "engagement.planning_under_review" in actions
    assert "engagement.planning_draft" in actions


def test_prepare_from_prepared_is_409():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    assert _action(headers, engagement_id, "prepare").status_code == 200
    response = _action(headers, engagement_id, "prepare")
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == "Invalid planning transition"


def test_lock_from_draft_is_409():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    response = _action(headers, engagement_id, "lock")
    assert response.status_code == 409, response.text
    assert _status(headers, engagement_id) == "draft"


def test_unknown_planning_action_is_404():
    headers, _ = _register()
    engagement_id = _engagement(headers)
    response = _action(headers, engagement_id, "archive")
    assert response.status_code == 404, response.text
    assert response.json()["detail"] == "Unknown planning action"


def test_engagement_row_reflects_the_approver_and_locker():
    headers, org_id = _register()
    engagement_id = _engagement(headers)
    _under_review(headers, engagement_id)
    partner = _user(org_id, "partner")
    _action(partner, engagement_id, "approve")
    _action(partner, engagement_id, "lock")
    with TestingSessionLocal() as db:
        row = db.get(Engagement, engagement_id)
        assert row.status == "locked"
        assert row.approved_by_user_id is not None and row.locked_by_user_id == row.approved_by_user_id
