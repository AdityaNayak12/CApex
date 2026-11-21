from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.models import AuditActivity, User
from app.main import app
from conftest import TestingSessionLocal
from test_user_management import PASSWORD, _join, _register

client = TestClient(app)


def test_export_contains_my_account_and_my_actions_only():
    admin, owner = _register()
    member, _ = _join(admin, "member@firm.com")
    res = client.get("/account/export", headers=admin)
    assert res.status_code == 200
    assert res.headers["content-disposition"] == 'attachment; filename="capex-my-data.json"'
    body = res.json()
    assert body["account"]["email"] == owner["email"]
    assert body["account"]["sign_in_methods"] == ["password"]
    assert body["account"]["organization"]["name"] == owner["organization_name"]
    assert "user.invited" in [a["action"] for a in body["activity"]]
    assert client.get("/account/export", headers=member).json()["activity"] == []
    assert client.get("/account/export").status_code in (401, 403)


def test_account_details_are_my_own():
    admin, owner = _register()
    body = client.get("/account", headers=admin).json()
    assert body["email"] == owner["email"]
    assert body["role"] == "admin"
    assert body["organization_name"] == owner["organization_name"]
    assert body["sign_in_methods"] == ["password"]
    assert body["created_at"]
    assert client.get("/account").status_code in (401, 403)


def test_closing_needs_my_own_email_and_another_admin():
    admin, owner = _register()
    assert client.post("/account/close", headers=admin, json={"confirm_email": "someone@else.com"}).status_code == 400
    res = client.post("/account/close", headers=admin, json={"confirm_email": owner["email"]})
    assert res.status_code == 409 and "another team member an admin" in res.json()["detail"]


def test_closed_account_cannot_sign_in_but_stays_on_records():
    admin, _ = _register()
    member, joined = _join(admin, "leaver@firm.com")
    reset_link = client.post(f"/org/users/{joined['user_id']}/password-reset", headers=admin).json()["token"]

    assert client.post("/account/close", headers=member, json={"confirm_email": " Leaver@Firm.com "}).status_code == 204
    assert client.get("/account/export", headers=member).status_code == 401  # signed out everywhere
    assert client.post("/auth/login", json={"email": "leaver@firm.com", "password": PASSWORD}).status_code == 401
    assert client.post("/auth/invite/accept", json={"token": reset_link, "password": "a-new-password-123"}).status_code == 400

    with TestingSessionLocal() as db:
        user = db.get(User, joined["user_id"])
        assert (user.email, user.is_active, user.hashed_password, user.google_sub) == ("leaver@firm.com", False, None, None)
        actions = db.scalars(select(AuditActivity.action).where(AuditActivity.actor_id == user.id)).all()
        assert "user.account_closed" in actions


def test_google_sign_in_does_not_relink_a_closed_account():
    admin, _ = _register()
    member, joined = _join(admin, "googler@firm.com")
    client.post("/account/close", headers=member, json={"confirm_email": "googler@firm.com"})
    with patch("google.oauth2.id_token.verify_oauth2_token") as verify:
        verify.return_value = {"email": "googler@firm.com", "email_verified": True, "sub": "g-googler"}
        assert client.post("/auth/google", json={"id_token": "t"}).status_code == 401
    with TestingSessionLocal() as db:
        assert db.get(User, joined["user_id"]).google_sub is None
