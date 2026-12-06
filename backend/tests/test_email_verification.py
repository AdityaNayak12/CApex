"""Password sign-up confirms the email address before the account can sign in."""
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app import mailer
from app.db.models import AuditActivity, Organization, User
from app.main import app
from conftest import EMAIL_ENV, TestingSessionLocal

client = TestClient(app)
PASSWORD = "Password123!-long"


@pytest.fixture
def outbox(monkeypatch):
    for name, value in EMAIL_ENV.items():
        monkeypatch.setenv(name, value)
    sent: list[tuple[str, str, str]] = []
    monkeypatch.setattr(mailer, "send_email_verification", lambda to, link: sent.append(("verify", to, link)))
    monkeypatch.setattr(mailer, "send_password_reset", lambda to, link: sent.append(("reset", to, link)))
    return sent


def _token(link: str) -> str:
    return parse_qs(urlparse(link).query)["token"][0]


def _register(email="owner@firm.com", org="Owner Firm"):
    return client.post("/auth/register", json={"organization_name": org, "email": email, "password": PASSWORD})


def _login(email="owner@firm.com", password=PASSWORD):
    return client.post("/auth/login", json={"email": email, "password": password})


def _google(email, organization_name=None):
    with patch("google.oauth2.id_token.verify_oauth2_token") as verify:
        verify.return_value = {"email": email, "email_verified": True, "sub": f"sub-{email}"}
        return client.post("/auth/google", json={"id_token": "t", "organization_name": organization_name})


def test_without_email_set_up_password_sign_up_is_refused(monkeypatch):
    for name in EMAIL_ENV:
        monkeypatch.delenv(name, raising=False)
    res = _register()
    assert res.status_code == 503 and "Google" in res.json()["detail"]
    with TestingSessionLocal() as db:
        assert db.scalar(select(User)) is None


def test_register_gives_no_session_until_the_emailed_link_is_opened(outbox):
    res = _register()
    assert res.status_code == 202 and "access_token" not in res.json()
    [(kind, to, link)] = outbox
    assert (kind, to) == ("verify", "owner@firm.com") and link.startswith("https://app.capex.test/invite?token=")

    assert _login(password="wrong-password-123").status_code == 401  # wrong password still looks like any failure
    blocked = _login()
    assert blocked.status_code == 403 and "Confirm your email" in blocked.json()["detail"]

    inspected = client.post("/auth/invite/inspect", json={"token": _token(link)}).json()
    assert inspected["kind"] == "email_verification" and inspected["organization_name"] == "Owner Firm"
    verified = client.post("/auth/verify-email", json={"token": _token(link)})
    assert verified.status_code == 200 and verified.json()["role"] == "admin"
    assert _login().status_code == 200
    assert client.post("/auth/verify-email", json={"token": _token(link)}).status_code == 400  # one use


def test_a_verification_link_cannot_set_a_password(outbox):
    _register()
    token = _token(outbox[0][2])
    res = client.post("/auth/invite/accept", json={"token": token, "password": "attacker-chosen-password"})
    assert res.status_code == 400
    assert client.post("/auth/verify-email", json={"token": token}).status_code == 200  # the link still works


def test_resend_answers_alike_and_only_mails_unconfirmed_accounts(outbox):
    _register()
    _register(email="done@firm.com", org="Done Firm")
    client.post("/auth/verify-email", json={"token": _token(outbox[1][2])})
    outbox.clear()

    answers = {client.post("/auth/resend-verification", json={"email": e}).json()["detail"]
               for e in ("owner@firm.com", "done@firm.com", "nobody@firm.com")}
    assert len(answers) == 1
    assert [(kind, to) for kind, to, _ in outbox] == [("verify", "owner@firm.com")]


def test_a_resent_link_replaces_the_earlier_one(outbox):
    _register()
    first = _token(outbox[0][2])
    client.post("/auth/resend-verification", json={"email": "owner@firm.com"})
    assert client.post("/auth/verify-email", json={"token": first}).status_code == 400
    assert client.post("/auth/verify-email", json={"token": _token(outbox[1][2])}).status_code == 200


def test_google_owner_of_a_squatted_address_gets_a_fresh_firm(outbox):
    _register(org="Squatter Firm")
    client.post("/auth/forgot-password", json={"email": "owner@firm.com"})  # leaves no immutable activity row
    res = _google("owner@firm.com", organization_name="Real Firm")
    assert res.status_code == 200 and res.json()["organization_name"] == "Real Firm"
    with TestingSessionLocal() as db:
        assert [o.name for o in db.scalars(select(Organization))] == ["Real Firm"]
        assert db.scalar(select(AuditActivity)) is None
    assert _login().status_code == 401  # the squatter's password is gone with the squat


def test_google_still_links_to_a_confirmed_password_account(outbox):
    _register()
    client.post("/auth/verify-email", json={"token": _token(outbox[0][2])})
    res = _google("owner@firm.com")
    assert res.status_code == 200 and res.json()["organization_name"] == "Owner Firm"
    assert _login().status_code == 200  # password kept: the address was already proven


def test_a_reset_link_also_confirms_the_address(outbox):
    _register()
    client.post("/auth/forgot-password", json={"email": "owner@firm.com"})
    reset_link = next(link for kind, _, link in outbox if kind == "reset")
    new_password = "a-brand-new-password-1"
    assert client.post("/auth/invite/accept", json={"token": _token(reset_link), "password": new_password}).status_code == 200
    assert _login(password=new_password).status_code == 200


def test_migration_marks_existing_users_verified_and_widens_link_kinds(tmp_path):
    from sqlalchemy import create_engine, text
    from test_connector_tokens import _alembic

    db_path = tmp_path / "m.db"
    assert _alembic(db_path, "upgrade", "20261203_reconciliation_discard").returncode == 0
    engine = create_engine(f"sqlite:///{db_path}")
    with engine.begin() as conn:
        conn.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'A')"))
        conn.execute(text("INSERT INTO users (id, organization_id, email, role, email_verified) VALUES (1, 1, 'a@x.com', 'admin', 0)"))
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with engine.begin() as conn:
        assert conn.execute(text("SELECT email_verified FROM users")).scalar() == 1
        conn.execute(text(
            "INSERT INTO user_invites (organization_id, kind, email, user_id, token_hash, expires_at) "
            "VALUES (1, 'email_verification', 'a@x.com', 1, 'h', '2030-01-01')"
        ))
    down = _alembic(db_path, "downgrade", "20261203_reconciliation_discard")
    assert down.returncode == 0, down.stderr


def test_dev_outbox_writes_emails_as_files_instead_of_sending(monkeypatch, tmp_path):
    from app import settings

    for name in EMAIL_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("APP_BASE_URL", "http://127.0.0.1:4180")
    monkeypatch.setenv("EMAIL_OUTBOX_DIR", str(tmp_path / "outbox"))
    assert settings.email_enabled()
    assert _register().status_code == 202
    [mail] = (tmp_path / "outbox").glob("*.txt")
    text = mail.read_text()
    assert text.startswith("To: owner@firm.com\n") and "http://127.0.0.1:4180/invite?token=" in text
