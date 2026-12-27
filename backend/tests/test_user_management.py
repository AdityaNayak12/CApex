import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from fastapi.testclient import TestClient

from app.db.models import UserInvite
from app.main import app
from app.routers.auth import INVALID_CREDENTIALS
from conftest import TestingSessionLocal, sign_up

client = TestClient(app)
PASSWORD = "CorrectPassword"


def _register() -> tuple[dict[str, str], dict]:
    body = sign_up(client, {
        "organization_name": f"Firm {uuid.uuid4().hex[:6]}", "email": f"{uuid.uuid4().hex}@firm.com", "password": PASSWORD,
    }).json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


def _invite(admin: dict[str, str], email: str, role: str = "preparer") -> dict:
    res = client.post("/org/invites", headers=admin, json={"email": email, "role": role})
    assert res.status_code == 201, res.text
    return res.json()


def _join(admin: dict[str, str], email: str, role: str = "preparer") -> tuple[dict[str, str], dict]:
    token = _invite(admin, email, role)["token"]
    res = client.post("/auth/invite/accept", json={"token": token, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}, res.json()


def test_registrant_is_admin_and_only_admins_manage_the_team():
    admin, body = _register()
    assert body["role"] == "admin"
    preparer, _ = _join(admin, "prep@firm.com")

    users = client.get("/org/users", headers=admin)
    assert users.status_code == 200
    assert sorted(u["email"] for u in users.json()) == sorted([body["email"], "prep@firm.com"])
    for call in (
        lambda: client.get("/org/users", headers=preparer),
        lambda: client.post("/org/invites", headers=preparer, json={"email": "x@firm.com"}),
        lambda: client.get("/org/invites", headers=preparer),
    ):
        assert call().status_code == 403


def test_any_auditor_can_name_the_firms_people_but_a_client_cannot():
    admin, owner = _register()
    preparer, _ = _join(admin, f"{uuid.uuid4().hex}@firm.com")
    client_login, _ = _join(admin, f"{uuid.uuid4().hex}@client.com", "client")
    _register()  # another firm

    people = client.get("/org/people", headers=preparer)
    assert people.status_code == 200
    assert {p["id"] for p in people.json()} == {u["id"] for u in client.get("/org/users", headers=admin).json()}
    assert owner["email"] in {p["email"] for p in people.json()}
    assert set(people.json()[0]) == {"id", "email", "role", "is_active"}
    assert client.get("/org/people", headers=client_login).status_code == 403


def test_invite_is_inspectable_single_use_and_joins_the_inviting_org():
    admin, owner = _register()
    issued = _invite(admin, "  New.Person@Firm.com ", "manager")
    assert issued["email"] == "new.person@firm.com"

    info = client.post("/auth/invite/inspect", json={"token": issued["token"]})
    assert info.json() == {"kind": "invite", "email": "new.person@firm.com", "role": "manager", "organization_name": owner["organization_name"]}
    assert [i["email"] for i in client.get("/org/invites", headers=admin).json()] == ["new.person@firm.com"]

    weak = client.post("/auth/invite/accept", json={"token": issued["token"], "password": "short"})
    assert weak.status_code == 422
    accepted = client.post("/auth/invite/accept", json={"token": issued["token"], "password": PASSWORD})
    assert accepted.status_code == 200, accepted.text
    assert accepted.json()["organization_id"] == owner["organization_id"]
    assert accepted.json()["role"] == "manager"

    assert client.post("/auth/invite/accept", json={"token": issued["token"], "password": PASSWORD}).status_code == 400
    assert client.post("/auth/invite/inspect", json={"token": issued["token"]}).status_code == 400
    assert client.get("/org/invites", headers=admin).json() == []
    assert client.post("/auth/login", json={"email": "new.person@firm.com", "password": PASSWORD}).status_code == 200


def test_invite_rejects_existing_user_and_dead_links():
    admin, owner = _register()
    assert client.post("/org/invites", headers=admin, json={"email": owner["email"]}).status_code == 409

    revoked = _invite(admin, "revoked@firm.com")
    assert client.delete(f"/org/invites/{revoked['id']}", headers=admin).status_code == 204
    assert client.post("/auth/invite/accept", json={"token": revoked["token"], "password": PASSWORD}).status_code == 400

    reissued_old = _invite(admin, "twice@firm.com")
    reissued_new = _invite(admin, "twice@firm.com")
    assert client.post("/auth/invite/accept", json={"token": reissued_old["token"], "password": PASSWORD}).status_code == 400
    assert client.post("/auth/invite/accept", json={"token": reissued_new["token"], "password": PASSWORD}).status_code == 200

    expired = _invite(admin, "expired@firm.com")
    with TestingSessionLocal() as db:
        db.get(UserInvite, expired["id"]).expires_at = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(minutes=1)
        db.commit()
    assert client.post("/auth/invite/accept", json={"token": expired["token"], "password": PASSWORD}).status_code == 400
    assert client.post("/auth/invite/accept", json={"token": "made-up", "password": PASSWORD}).status_code == 400


def test_admin_changes_roles_and_deactivation_cuts_access():
    admin, owner = _register()
    member, joined = _join(admin, "member@firm.com")
    other_admin, _ = _register()

    assert client.patch(f"/org/users/{owner['user_id']}", headers=admin, json={"role": "preparer"}).status_code == 400
    assert client.patch(f"/org/users/{owner['user_id']}", headers=admin, json={"is_active": False}).status_code == 400
    assert client.patch(f"/org/users/{joined['user_id']}", headers=other_admin, json={"role": "admin"}).status_code == 404

    promoted = client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"role": "partner"})
    assert promoted.status_code == 200 and promoted.json()["role"] == "partner"

    assert client.get("/entities", headers=member).status_code == 401  # a role change signs the user out
    login = client.post("/auth/login", json={"email": "member@firm.com", "password": PASSWORD})
    assert login.json()["role"] == "partner"
    member = {"Authorization": f"Bearer {login.json()['access_token']}"}
    assert client.get("/entities", headers=member).status_code == 200
    assert client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"is_active": False}).json()["is_active"] is False
    assert client.get("/entities", headers=member).status_code == 401
    login = client.post("/auth/login", json={"email": "member@firm.com", "password": PASSWORD})
    assert login.status_code == 401 and login.json()["detail"] == INVALID_CREDENTIALS

    client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"is_active": True})
    assert client.post("/auth/login", json={"email": "member@firm.com", "password": PASSWORD}).status_code == 200


def test_admin_issued_password_reset():
    admin, _ = _register()
    _, joined = _join(admin, "forgetful@firm.com")
    reset = client.post(f"/org/users/{joined['user_id']}/password-reset", headers=admin)
    assert reset.status_code == 201
    assert client.post("/auth/invite/inspect", json={"token": reset.json()["token"]}).json()["kind"] == "password_reset"

    res = client.post("/auth/invite/accept", json={"token": reset.json()["token"], "password": "BrandNewPassword"})
    assert res.status_code == 200 and res.json()["user_id"] == joined["user_id"]
    assert client.post("/auth/login", json={"email": "forgetful@firm.com", "password": PASSWORD}).status_code == 401
    assert client.post("/auth/login", json={"email": "forgetful@firm.com", "password": "BrandNewPassword"}).status_code == 200

    client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"is_active": False})
    assert client.post(f"/org/users/{joined['user_id']}/password-reset", headers=admin).status_code == 409


def test_reset_link_dies_when_user_is_deactivated():
    admin, _ = _register()
    _, joined = _join(admin, "leaver@firm.com")
    token = client.post(f"/org/users/{joined['user_id']}/password-reset", headers=admin).json()["token"]
    client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"is_active": False})
    assert client.post("/auth/invite/accept", json={"token": token, "password": "BrandNewPassword"}).status_code == 400


def test_google_sign_in_joins_the_invited_firm_only_when_the_person_picks_it():
    admin, owner = _register()
    _invite(admin, "invitee@gmail.com", "client")
    other_admin, _ = _register()
    other_id = _invite(other_admin, "someone.else@gmail.com")["id"]
    with patch("google.oauth2.id_token.verify_oauth2_token") as verify:
        verify.return_value = {"email": "Invitee@gmail.com", "email_verified": True, "sub": "g-invitee"}
        asked = client.post("/auth/google", json={"id_token": "t"})
        assert asked.status_code == 409, asked.text
        [offer] = asked.json()["invites"]
        assert (offer["organization_name"], offer["role"]) == (owner["organization_name"], "client")
        assert client.post("/auth/google", json={"id_token": "t", "invite_id": other_id}).status_code == 400  # not theirs
        res = client.post("/auth/google", json={"id_token": "t", "invite_id": offer["id"]})
    assert res.status_code == 200, res.text
    assert res.json()["organization_id"] == owner["organization_id"]
    assert res.json()["role"] == "client"
    assert client.get("/org/invites", headers=admin).json() == []


def test_an_invite_from_a_stranger_does_not_capture_a_new_firms_google_sign_up():
    stranger, stranger_firm = _register()
    _invite(stranger, "victim@gmail.com")
    with patch("google.oauth2.id_token.verify_oauth2_token") as verify:
        verify.return_value = {"email": "victim@gmail.com", "email_verified": True, "sub": "g-victim"}
        res = client.post("/auth/google", json={"id_token": "t", "organization_name": "My Own CA Firm"})
    assert res.status_code == 200, res.text
    assert (res.json()["organization_name"], res.json()["role"]) == ("My Own CA Firm", "admin")
    assert res.json()["organization_id"] != stranger_firm["organization_id"]


def test_deactivated_google_user_is_refused():
    admin, _ = _register()
    invite_id = _invite(admin, "gone@gmail.com")["id"]
    with patch("google.oauth2.id_token.verify_oauth2_token") as verify:
        verify.return_value = {"email": "gone@gmail.com", "email_verified": True, "sub": "g-gone"}
        user_id = client.post("/auth/google", json={"id_token": "t", "invite_id": invite_id}).json()["user_id"]
        client.patch(f"/org/users/{user_id}", headers=admin, json={"is_active": False})
        assert client.post("/auth/google", json={"id_token": "t"}).status_code == 401


def test_team_actions_are_in_the_activity_log():
    from app.db.models import AuditActivity

    admin, owner = _register()
    _, joined = _join(admin, "logged@firm.com")
    client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"role": "manager"})
    with TestingSessionLocal() as db:
        actions = [row.action for row in db.query(AuditActivity).filter_by(organization_id=owner["organization_id"]).order_by(AuditActivity.id)]
    assert actions == ["user.invited", "user.role_changed"]


def test_user_management_migration_promotes_first_user_per_org(tmp_path):
    from sqlalchemy import create_engine, text
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "20261107_lowercase_user_emails").returncode == 0
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'A'), (2, 'B')"))
        conn.execute(text(
            "INSERT INTO users (id, organization_id, email, role) VALUES "
            "(1, 1, 'a1@x.com', 'preparer'), (2, 1, 'a2@x.com', 'preparer'), "
            "(3, 2, 'b1@x.com', 'preparer'), (4, 2, 'b2@x.com', 'admin')"
        ))
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with engine.connect() as conn:
        rows = conn.execute(text("SELECT id, role, is_active FROM users ORDER BY id")).fetchall()
    assert [(r[0], r[1], bool(r[2])) for r in rows] == [(1, "admin", True), (2, "preparer", True), (3, "preparer", True), (4, "admin", True)]
    down = _alembic(db_path, "downgrade", "20261107_lowercase_user_emails")
    assert down.returncode == 0, down.stderr
