import logging

from fastapi.testclient import TestClient

from app.db.session import get_db
from app.main import app
from app.observability import error_origin

client = TestClient(app)


def test_every_response_gets_a_request_id_and_one_access_line(caplog):
    with caplog.at_level(logging.INFO, logger="app.access"):
        res = client.get("/health?token=secret-value")
    request_id = res.headers["X-Request-ID"]
    assert len(request_id) == 32
    access = [r for r in caplog.records if r.name == "app.access"]
    assert len(access) == 1 and access[0].request_id == request_id
    assert "GET /health 200" in access[0].getMessage()
    assert "secret-value" not in caplog.text  # query strings are never logged


def test_safe_incoming_request_id_is_reused_and_unsafe_one_replaced():
    assert client.get("/health", headers={"X-Request-ID": "proxy-abc-12345"}).headers["X-Request-ID"] == "proxy-abc-12345"
    replaced = client.get("/health", headers={"X-Request-ID": "bad id\nINJECTED"}).headers["X-Request-ID"]
    assert replaced != "bad id\nINJECTED" and len(replaced) == 32


def test_unhandled_error_is_logged_with_its_request_id(caplog):
    def broken_db():
        raise RuntimeError("database driver exploded")
        yield

    app.dependency_overrides[get_db] = broken_db
    with caplog.at_level(logging.ERROR, logger="app.errors"):
        res = client.post("/auth/login", json={"email": "a@example.com", "password": "whatever-password"})
    assert res.status_code == 500
    body = res.json()
    assert body == {"detail": "Internal server error.", "request_id": res.headers["X-Request-ID"]}
    assert "database driver exploded" not in res.text
    logged = [r for r in caplog.records if r.name == "app.errors" and r.exc_info]
    assert logged and logged[0].request_id == body["request_id"]
    assert res.headers["X-Frame-Options"] == "DENY"  # security headers still wrap the 500


def test_error_origin_names_the_raising_line_without_the_message():
    try:
        raise ValueError("Row 4: ACME Traders balance 12,34,567")
    except ValueError as exc:
        described = error_origin(exc)
    assert described.startswith("ValueError at test_observability.py:")
    assert "ACME" not in described
