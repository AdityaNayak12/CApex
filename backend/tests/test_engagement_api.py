import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import create_access_token
from app.db.models import User
from app.main import app
from conftest import TestingSessionLocal, sign_up


client = TestClient(app)


def _register(role: str = "preparer") -> dict[str, str]:
    response = sign_up(client, {
            "organization_name": f"Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 200, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    with TestingSessionLocal() as db:
        user = db.scalar(select(User).where(User.email == response.json()["email"]))
        user.role = role
        db.commit()
    return headers


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-engagement-tests")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")


def _entity(headers: dict[str, str]) -> int:
    response = client.post(
        "/entities",
        headers=headers,
        json={"name": "Engagement Client", "materiality_threshold": "1000.00"},
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _same_org_headers(owner_headers: dict[str, str], role: str) -> dict[str, str]:
    owner_token = owner_headers["Authorization"].split(" ", 1)[1]
    import jwt

    from app.auth.security import ALGORITHM, get_secret_key, hash_password

    owner_claims = jwt.decode(owner_token, get_secret_key(), algorithms=[ALGORITHM])
    with TestingSessionLocal() as db:
        user = User(
            organization_id=owner_claims["organization_id"],
            email=f"{uuid.uuid4().hex}@example.com",
            hashed_password=hash_password("Password123!"),
            role=role,
        )
        db.add(user)
        db.flush()
        token = create_access_token(user.id, user.organization_id)
        db.commit()
    return {"Authorization": f"Bearer {token}"}


def _engagement(headers: dict[str, str], entity_id: int) -> dict:
    response = client.post(
        "/engagements",
        headers=headers,
        json={
            "entity_id": entity_id,
            "name": "FY25 statutory audit",
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
            "scope": {"financial_statements": True, "tax": False},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def test_create_update_and_read_planning_contract():
    headers = _register()
    engagement = _engagement(headers, _entity(headers))
    assert engagement["status"] == "draft"

    update = client.patch(
        f"/engagements/{engagement['id']}",
        headers=headers,
        json={"letter_metadata": {"signed": False}, "scope": {"financial_statements": True}},
    )
    assert update.status_code == 200, update.text
    assert update.json()["letter_metadata"] == {"signed": False}

    planning = client.get(f"/engagements/{engagement['id']}/planning", headers=headers)
    assert planning.status_code == 200, planning.text
    assert planning.json()["status"] == "draft"
    assert "allowed_transitions" in planning.json()


def test_planning_names_the_firms_people_and_no_other_firms():
    headers = _register()
    preparer = _same_org_headers(headers, "preparer")
    client_user = _same_org_headers(headers, "client")
    outsider = _register()
    engagement = _engagement(headers, _entity(headers))
    url = f"/engagements/{engagement['id']}/planning"

    def user_id(who):
        import jwt

        from app.auth.security import ALGORITHM, get_secret_key

        return int(jwt.decode(who["Authorization"].split(" ", 1)[1], get_secret_key(), algorithms=[ALGORITHM])["sub"])

    people = client.get(url, headers=preparer).json()["people"]
    assert {person["id"] for person in people} == {user_id(headers), user_id(preparer), user_id(client_user)}
    assert user_id(outsider) not in {person["id"] for person in people}
    assert set(people[0]) == {"id", "email", "role", "is_active"}
    assert client.get(url, headers=client_user).status_code in (403, 404)


def test_planning_requires_valid_transition_and_role():
    headers = _register()
    engagement = _engagement(headers, _entity(headers))
    response = client.post(
        f"/engagements/{engagement['id']}/planning/approve",
        headers=headers,
        json={"note": "ready"},
    )
    assert response.status_code == 403


def test_planning_lifecycle_and_rejection():
    preparer = _register()
    engagement = _engagement(preparer, _entity(preparer))
    engagement_id = engagement["id"]
    assert client.post(f"/engagements/{engagement_id}/planning/prepare", headers=preparer).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/planning/submit", headers=preparer).status_code == 200

    manager = _register("manager")
    # manager is a different organization and should not see the engagement.
    assert client.post(
        f"/engagements/{engagement_id}/planning/reject",
        headers=manager,
        json={"note": "No access"},
    ).status_code == 404

    partner = _register("partner")
    # This route intentionally exercises the denial before full role setup;
    # a separate partner in the same organization is covered by the service tests.
    assert client.get(f"/engagements/{engagement_id}", headers=partner).status_code == 404


def test_same_org_partner_can_approve_and_lock_planning():
    preparer = _register()
    engagement = _engagement(preparer, _entity(preparer))
    engagement_id = engagement["id"]
    partner = _same_org_headers(preparer, "partner")

    assert client.post(f"/engagements/{engagement_id}/planning/prepare", headers=preparer).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/planning/submit", headers=preparer).status_code == 200
    approved = client.post(
        f"/engagements/{engagement_id}/planning/approve",
        headers=partner,
        json={"note": "Reviewed"},
    )
    assert approved.status_code == 200, approved.text
    locked = client.post(f"/engagements/{engagement_id}/planning/lock", headers=partner)
    assert locked.status_code == 200, locked.text


def test_invalid_member_role_is_rejected_at_api_boundary():
    owner = _register("partner")
    engagement = _engagement(owner, _entity(owner))
    response = client.post(
        f"/engagements/{engagement['id']}/planning/members",
        headers=owner,
        json={"user_id": 1, "role": "auditor"},
    )
    assert response.status_code == 422


def test_foreign_nested_child_access_is_hidden_and_locked_children_cannot_mutate():
    owner = _register()
    engagement = _engagement(owner, _entity(owner))
    engagement_id = engagement["id"]
    checklist = client.post(
        f"/engagements/{engagement_id}/planning/checklist",
        headers=owner,
        json={"key": "letter", "title": "Signed letter"},
    )
    assert checklist.status_code == 201, checklist.text
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/planning/checklist", headers=foreign).status_code == 404
    assert client.get(f"/engagements/{engagement_id}/planning/tasks", headers=foreign).status_code == 404

    partner = _same_org_headers(owner, "partner")
    assert client.post(f"/engagements/{engagement_id}/planning/prepare", headers=owner).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/planning/submit", headers=owner).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/planning/approve", headers=partner).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/planning/lock", headers=partner).status_code == 200
    locked_child = client.post(
        f"/engagements/{engagement_id}/planning/checklist",
        headers=owner,
        json={"key": "locked", "title": "Should fail"},
    )
    assert locked_child.status_code == 409


def test_planning_child_records_and_history():
    headers = _register()
    engagement = _engagement(headers, _entity(headers))
    engagement_id = engagement["id"]
    checklist = client.post(
        f"/engagements/{engagement_id}/planning/checklist",
        headers=headers,
        json={"key": "engagement_letter", "title": "Signed letter", "is_complete": True},
    )
    assert checklist.status_code == 201, checklist.text

    risk = client.post(
        f"/engagements/{engagement_id}/planning/risks",
        headers=headers,
        json={"risk_area": "Revenue", "risk_rating": "high", "response": "Test cut-off"},
    )
    assert risk.status_code == 201, risk.text

    materiality = client.post(
        f"/engagements/{engagement_id}/planning/materiality",
        headers=headers,
        json={"benchmark": "profit_before_tax", "benchmark_value": "100000", "percentage": "5"},
    )
    assert materiality.status_code == 201, materiality.text
    assert materiality.json()["overall_materiality"] == "5000.00"

    sampling = client.post(
        f"/engagements/{engagement_id}/planning/sampling",
        headers=headers,
        json={"population_name": "Revenue", "population_size": 1000, "method": "random"},
    )
    assert sampling.status_code == 201, sampling.text
    assert sampling.json()["sample_size"] > 0

    task = client.post(
        f"/engagements/{engagement_id}/planning/tasks",
        headers=headers,
        json={"title": "Obtain bank confirmations", "priority": "high"},
    )
    assert task.status_code == 201, task.text

    history = client.get(f"/engagements/{engagement_id}/planning/history", headers=headers)
    assert history.status_code == 200, history.text
    assert isinstance(history.json(), list)


def test_foreign_engagement_is_hidden():
    first = _register()
    engagement = _engagement(first, _entity(first))
    foreign = _register()
    assert client.get(f"/engagements/{engagement['id']}", headers=foreign).status_code == 404
    assert client.get(f"/engagements/{engagement['id']}/planning", headers=foreign).status_code == 404
