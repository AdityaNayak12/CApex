"""M12: short-lived access tokens, renewed through /auth/refresh up to a fixed session length."""
import time
import uuid

import jwt
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import ACCESS_TOKEN_EXPIRE_MINUTES, ALGORITHM, MAX_SESSION_HOURS, create_access_token, get_secret_key
from app.db.models import User
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)


def _register():
    email = f"{uuid.uuid4().hex}@example.com"
    response = client.post("/auth/register", json={"organization_name": f"Firm {uuid.uuid4().hex}", "email": email, "password": "Password123!"})
    assert response.status_code == 201, response.text
    return response.json()["access_token"], email


def _claims(token: str) -> dict:
    return jwt.decode(token, get_secret_key(), algorithms=[ALGORITHM])


def _refresh(token: str):
    return client.post("/auth/refresh", headers={"Authorization": f"Bearer {token}"})


def _user(email: str):
    with TestingSessionLocal() as db:
        return db.scalar(select(User).where(User.email == email))


def _aged_token(email: str, *, signed_in_hours_ago: float) -> str:
    user = _user(email)
    return create_access_token(user.id, user.organization_id, user.token_version, auth_time=int(time.time() - signed_in_hours_ago * 3600))


def test_access_tokens_live_an_hour_and_record_when_the_user_signed_in():
    token, _ = _register()
    claims = _claims(token)
    assert claims["exp"] - claims["iat"] == ACCESS_TOKEN_EXPIRE_MINUTES * 60 == 3600
    assert claims["auth_time"] == claims["iat"]


def test_refresh_returns_a_working_token_with_the_original_sign_in_time():
    token, email = _register()
    old = _aged_token(email, signed_in_hours_ago=2)
    response = _refresh(old)
    assert response.status_code == 200, response.text
    new = response.json()["access_token"]
    assert _claims(new)["auth_time"] == _claims(old)["auth_time"]  # renewing does not restart the session clock
    assert _claims(new)["exp"] - _claims(new)["iat"] == 3600
    assert response.json()["email"] == email and response.json()["role"] == "admin"
    assert client.get("/entities", headers={"Authorization": f"Bearer {new}"}).status_code == 200


def _hand_made(email: str, *, auth_time, exp_in: int = 600) -> str:
    user = _user(email)
    now = int(time.time())
    return jwt.encode({"sub": str(user.id), "user_id": user.id, "organization_id": user.organization_id, "tv": user.token_version, "iat": now - 60, "auth_time": auth_time, "exp": now + exp_in}, get_secret_key(), algorithm=ALGORITHM)


def test_a_session_cannot_be_extended_past_the_maximum_length():
    _, email = _register()
    now = int(time.time())
    assert _refresh(_hand_made(email, auth_time=now - (MAX_SESSION_HOURS - 1) * 3600)).status_code == 200
    # New tokens are clamped to the cap, so one still valid past it can only predate that change.
    refused = _refresh(_hand_made(email, auth_time=now - (MAX_SESSION_HOURS + 1) * 3600))
    assert refused.status_code == 401
    assert "maximum length" in refused.json()["detail"]


def test_a_token_without_auth_time_counts_from_when_it_was_issued():
    _, email = _register()
    user = _user(email)
    now = int(time.time())

    def legacy(issued_hours_ago):
        issued = now - int(issued_hours_ago * 3600)
        return jwt.encode({"sub": str(user.id), "user_id": user.id, "organization_id": user.organization_id, "tv": user.token_version, "iat": issued, "exp": now + 600}, get_secret_key(), algorithm=ALGORITHM)

    assert _refresh(legacy(1)).status_code == 200
    assert _refresh(legacy(MAX_SESSION_HOURS + 1)).status_code == 401


def test_refresh_needs_a_valid_unexpired_token():
    token, email = _register()
    assert client.post("/auth/refresh").status_code in (401, 403)
    assert _refresh("not-a-token").status_code == 401
    user = _user(email)
    expired = jwt.encode({"sub": str(user.id), "user_id": user.id, "organization_id": user.organization_id, "tv": user.token_version, "iat": int(time.time()) - 7200, "exp": int(time.time()) - 60}, get_secret_key(), algorithm=ALGORITHM)
    assert _refresh(expired).status_code == 401


def test_revoked_and_deactivated_users_cannot_refresh():
    token, email = _register()
    assert client.post("/auth/logout-all", headers={"Authorization": f"Bearer {token}"}).status_code == 204
    assert _refresh(token).status_code == 401  # the old token no longer works anywhere

    other, other_email = _register()
    with TestingSessionLocal() as db:
        db.scalar(select(User).where(User.email == other_email)).is_active = False
        db.commit()
    assert _refresh(other).status_code == 401


def test_refreshing_is_rate_limited_per_user():
    token, _ = _register()
    statuses = [_refresh(token).status_code for _ in range(31)]
    assert statuses[:30] == [200] * 30
    assert statuses[30] == 429


def test_no_token_outlives_the_session_cap_so_a_late_refresh_gets_a_short_one():
    _, email = _register()
    late = _refresh(_aged_token(email, signed_in_hours_ago=MAX_SESSION_HOURS - 0.25))  # 15 minutes left of the session
    assert late.status_code == 200
    claims = _claims(late.json()["access_token"])
    assert claims["exp"] <= claims["auth_time"] + MAX_SESSION_HOURS * 3600
    assert claims["exp"] - claims["iat"] <= 15 * 60 + 5
    # And a fresh login token is the full hour, well inside the cap.
    fresh, _ = _register()
    assert _claims(fresh)["exp"] - _claims(fresh)["iat"] == 3600


def test_the_session_cap_is_eight_hours_the_old_token_lifetime():
    assert MAX_SESSION_HOURS == 8


@pytest.mark.parametrize("auth_time", [0, -5, "yesterday", None, 1.5])
def test_a_nonsense_auth_time_never_extends_a_session(auth_time):
    _, email = _register()
    user = _user(email)
    now = int(time.time())
    claims = {"sub": str(user.id), "user_id": user.id, "organization_id": user.organization_id, "tv": user.token_version, "iat": now - (MAX_SESSION_HOURS + 1) * 3600, "auth_time": auth_time, "exp": now + 600}
    token = jwt.encode(claims, get_secret_key(), algorithm=ALGORITHM)
    assert _refresh(token).status_code == 401  # falls back to iat, which is past the cap


def test_the_endpoint_does_not_check_expiry_a_second_time(monkeypatch):
    """get_current_user already did; a second check could raise on a token that expired in between, which is a 500."""
    token, _ = _register()
    calls = []
    real_decode = jwt.decode

    def recording_decode(*args, **kwargs):
        calls.append(kwargs.get("options"))
        return real_decode(*args, **kwargs)

    monkeypatch.setattr(jwt, "decode", recording_decode)
    assert _refresh(token).status_code == 200
    assert calls[-1] == {"verify_exp": False}
