import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from app.auth import rate_limit
from app.auth.rate_limit import RateLimiter
from app.main import app

client = TestClient(app)


def test_login_locks_one_email_after_ten_attempts_without_blocking_others():
    client.post("/auth/register", json={"organization_name": "Rate Firm", "email": "rate@firm.com", "password": "CorrectPassword"})
    for _ in range(10):
        assert client.post("/auth/login", json={"email": "rate@firm.com", "password": "wrong"}).status_code == 401

    blocked = client.post("/auth/login", json={"email": "RATE@firm.com", "password": "CorrectPassword"})
    assert blocked.status_code == 429
    assert int(blocked.headers["Retry-After"]) > 0

    other = client.post("/auth/login", json={"email": "someone@else.com", "password": "wrong"})
    assert other.status_code == 401


def test_login_limits_one_ip_across_emails():
    for i in range(20):
        assert client.post("/auth/login", json={"email": f"user{i}@firm.com", "password": "x"}).status_code == 401
    assert client.post("/auth/login", json={"email": "fresh@firm.com", "password": "x"}).status_code == 429


def test_register_limited_per_ip():
    for i in range(5):
        res = client.post("/auth/register", json={"organization_name": f"Org {i}", "email": f"r{i}@firm.com", "password": "Password123!"})
        assert res.status_code == 201
    res = client.post("/auth/register", json={"organization_name": "Org 6", "email": "r6@firm.com", "password": "Password123!"})
    assert res.status_code == 429


def test_heavy_endpoints_share_a_per_user_budget(monkeypatch):
    monkeypatch.setattr(rate_limit, "HEAVY_LIMIT", 2)
    token = client.post("/auth/register", json={"organization_name": "Heavy", "email": "heavy@firm.com", "password": "Password123!"}).json()["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    assert client.get("/engagements/999/workpapers/1/export/pdf", headers=headers).status_code == 404
    assert client.get("/engagements/999/audit-packs/1/export/pdf", headers=headers).status_code == 404
    assert client.get("/engagements/999/workpapers/1/export/pdf", headers=headers).status_code == 429
    # Light endpoints are not counted against the budget.
    assert client.get("/entities", headers=headers).status_code == 200


def test_window_expires_and_idle_keys_are_swept(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: now[0])
    monkeypatch.setattr(rate_limit, "_SWEEP_THRESHOLD", 2)
    limiter = RateLimiter()

    limiter.hit("a", limit=1, window_seconds=10)
    with pytest.raises(HTTPException) as exc:
        limiter.hit("a", limit=1, window_seconds=10)
    assert exc.value.status_code == 429

    now[0] += 10
    limiter.hit("a", limit=1, window_seconds=10)  # oldest hit has left the window
    limiter.hit("b", limit=1, window_seconds=10)
    now[0] += 30
    limiter.hit("c", limit=1, window_seconds=10)  # crosses the threshold, so "a" and "b" are dropped
    assert set(limiter._hits) == {"c"}
