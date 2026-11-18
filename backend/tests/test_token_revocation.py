import jwt
from fastapi.testclient import TestClient

from app.auth.security import ALGORITHM, get_secret_key
from app.main import app
from test_user_management import PASSWORD, _join, _register

client = TestClient(app)


def _ok(headers: dict[str, str]) -> bool:
    status = client.get("/engagements", headers=headers).status_code
    assert status in (200, 401), status
    return status == 200


def _login(email: str) -> dict[str, str]:
    res = client.post("/auth/login", json={"email": email, "password": PASSWORD})
    assert res.status_code == 200, res.text
    return {"Authorization": f"Bearer {res.json()['access_token']}"}


def _user_id(admin: dict[str, str], email: str) -> int:
    return next(u["id"] for u in client.get("/org/users", headers=admin).json() if u["email"] == email)


def test_token_lives_an_hour_and_carries_version():
    _, body = _register()
    claims = jwt.decode(body["access_token"], get_secret_key(), algorithms=[ALGORITHM])
    assert claims["exp"] - claims["iat"] == 3600  # renewed through /auth/refresh, see test_token_refresh.py
    assert claims["tv"] == 0


def test_token_without_version_is_rejected():
    admin, body = _register()
    claims = jwt.decode(body["access_token"], get_secret_key(), algorithms=[ALGORITHM])
    del claims["tv"]
    legacy = {"Authorization": f"Bearer {jwt.encode(claims, get_secret_key(), algorithm=ALGORITHM)}"}
    assert _ok(admin) and not _ok(legacy)


def test_logout_all_revokes_every_session_including_the_caller():
    first, body = _register()
    second = _login(body["email"])
    assert client.post("/auth/logout-all", headers=second).status_code == 204
    assert not _ok(first) and not _ok(second)
    assert client.post("/auth/logout-all", headers=second).status_code == 401
    assert _ok(_login(body["email"]))


def test_role_change_signs_the_user_out_but_not_the_admin():
    admin, _ = _register()
    member, _ = _join(admin, "role@firm.com")
    res = client.patch(f"/org/users/{_user_id(admin, 'role@firm.com')}", headers=admin, json={"role": "manager"})
    assert res.status_code == 200
    assert not _ok(member) and _ok(admin)
    assert client.post("/auth/login", json={"email": "role@firm.com", "password": PASSWORD}).json()["role"] == "manager"


def test_unchanged_patch_keeps_sessions():
    admin, _ = _register()
    member, _ = _join(admin, "same@firm.com")
    assert client.patch(f"/org/users/{_user_id(admin, 'same@firm.com')}", headers=admin, json={"role": "preparer", "is_active": True}).status_code == 200
    assert _ok(member)


def test_reactivation_does_not_revive_old_tokens():
    admin, _ = _register()
    member, _ = _join(admin, "back@firm.com")
    uid = _user_id(admin, "back@firm.com")
    client.patch(f"/org/users/{uid}", headers=admin, json={"is_active": False})
    client.patch(f"/org/users/{uid}", headers=admin, json={"is_active": True})
    assert not _ok(member)
    assert _ok(_login("back@firm.com"))


def test_redeemed_password_reset_revokes_old_sessions():
    admin, _ = _register()
    member, _ = _join(admin, "reset@firm.com")
    link = client.post(f"/org/users/{_user_id(admin, 'reset@firm.com')}/password-reset", headers=admin).json()
    assert _ok(member)  # issuing alone changes nothing
    res = client.post("/auth/invite/accept", json={"token": link["token"], "password": "Brand-new-password-1"})
    assert res.status_code == 200
    assert not _ok(member)
    assert _ok({"Authorization": f"Bearer {res.json()['access_token']}"})
