from urllib.parse import parse_qs, urlparse

import pytest
from fastapi.testclient import TestClient

from app import mailer
from app.main import app
from test_user_management import PASSWORD, _join, _register

client = TestClient(app)
NEW_PASSWORD = "a-brand-new-password-1"


@pytest.fixture
def outbox(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "smtp.test")
    monkeypatch.setenv("SMTP_FROM", "noreply@capex.test")
    monkeypatch.setenv("APP_BASE_URL", "https://app.capex.test/")
    sent: list[tuple[str, str]] = []
    monkeypatch.setattr(mailer, "send_password_reset", lambda to, link: sent.append((to, link)))
    return sent


def _forgot(email: str):
    return client.post("/auth/forgot-password", json={"email": email})


def _token(link: str) -> str:
    assert link.startswith("https://app.capex.test/invite?token=")
    return parse_qs(urlparse(link).query)["token"][0]


def test_known_and_unknown_addresses_get_the_same_answer(outbox):
    _, body = _register()
    known, unknown = _forgot(body["email"]), _forgot("nobody@nowhere.com")
    assert known.status_code == unknown.status_code == 202
    assert known.json() == unknown.json()
    assert [to for to, _ in outbox] == [body["email"]]


def test_emailed_link_sets_a_new_password_and_signs_out_old_sessions(outbox):
    admin, body = _register()
    assert _forgot(body["email"]).status_code == 202
    token = _token(outbox[0][1])

    assert client.post("/auth/invite/inspect", json={"token": token}).json()["kind"] == "password_reset"
    accepted = client.post("/auth/invite/accept", json={"token": token, "password": NEW_PASSWORD})
    assert accepted.status_code == 200
    assert client.get("/entities", headers=admin).status_code == 401
    assert client.post("/auth/login", json={"email": body["email"], "password": PASSWORD}).status_code == 401
    assert client.post("/auth/login", json={"email": body["email"], "password": NEW_PASSWORD}).status_code == 200
    assert client.post("/auth/invite/accept", json={"token": token, "password": NEW_PASSWORD}).status_code == 400  # one use


def test_a_new_request_replaces_the_earlier_link(outbox):
    _, body = _register()
    _forgot(body["email"])
    _forgot(body["email"])
    first, second = (_token(link) for _, link in outbox)
    assert client.post("/auth/invite/accept", json={"token": first, "password": NEW_PASSWORD}).status_code == 400
    assert client.post("/auth/invite/accept", json={"token": second, "password": NEW_PASSWORD}).status_code == 200


def test_deactivated_user_gets_no_email(outbox):
    admin, _ = _register()
    _, joined = _join(admin, "gone@firm.com")
    client.patch(f"/org/users/{joined['user_id']}", headers=admin, json={"is_active": False})
    assert _forgot("gone@firm.com").status_code == 202
    assert outbox == []


def test_one_address_is_limited_to_three_emails_an_hour(outbox):
    _, body = _register()
    assert [_forgot(body["email"]).status_code for _ in range(4)] == [202, 202, 202, 429]
    assert len(outbox) == 3


def test_not_configured_says_to_ask_an_admin(monkeypatch):
    monkeypatch.delenv("SMTP_HOST", raising=False)
    res = _forgot("anyone@firm.com")
    assert res.status_code == 503
    assert "administrator" in res.json()["detail"]


def test_a_failing_mail_server_does_not_raise(monkeypatch):
    monkeypatch.setenv("SMTP_HOST", "127.0.0.1")
    monkeypatch.setenv("SMTP_PORT", "1")  # nothing listens here
    monkeypatch.setenv("SMTP_FROM", "noreply@capex.test")
    mailer.send_password_reset("a@firm.com", "https://app.capex.test/invite?token=x")
