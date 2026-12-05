import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.routers import auth as auth_router
from app.routers.auth import INVALID_CREDENTIALS

client = TestClient(app)


def test_auth_register_creates_org_and_user():
    # STEP 5 Test 1: register creates org+user and returns a working token
    reg_payload = {
        "organization_name": "Alpha CA Firm",
        "email": "alpha_auditor@alphacafirm.com",
        "password": "Password123!"
    }
    res = client.post("/auth/register", json=reg_payload)
    assert res.status_code == 201
    data = res.json()
    assert "access_token" in data
    assert data["token_type"] == "bearer"
    assert data["organization_name"] == "Alpha CA Firm"
    assert data["email"] == "alpha_auditor@alphacafirm.com"
    assert data["role"] == "admin"

    token = data["access_token"]
    headers = {"Authorization": f"Bearer {token}"}

    # Test working token on protected endpoint
    ent_res = client.get("/entities", headers=headers)
    assert ent_res.status_code == 200
    assert ent_res.json() == []


def test_auth_register_duplicate_email_rejected():
    reg_payload = {
        "organization_name": "Firm One",
        "email": "dup@firm.com",
        "password": "long-enough-password"
    }
    res1 = client.post("/auth/register", json=reg_payload)
    assert res1.status_code == 201

    res2 = client.post("/auth/register", json=reg_payload)
    assert res2.status_code == 400
    assert "already exists" in res2.json()["detail"]


def test_auth_login_credentials():
    # STEP 5 Test 2: login with correct/incorrect credentials
    client.post("/auth/register", json={
        "organization_name": "Beta Firm",
        "email": "beta@betafirm.com",
        "password": "CorrectPassword"
    })

    # Correct login
    login_success = client.post("/auth/login", json={
        "email": "beta@betafirm.com",
        "password": "CorrectPassword"
    })
    assert login_success.status_code == 200
    data = login_success.json()
    assert "access_token" in data
    assert data["email"] == "beta@betafirm.com"
    assert data["role"] == "admin"

    # Wrong password
    login_wrong_pass = client.post("/auth/login", json={
        "email": "beta@betafirm.com",
        "password": "WrongPassword"
    })
    assert login_wrong_pass.status_code == 401
    assert login_wrong_pass.json()["detail"] == INVALID_CREDENTIALS

    # Nonexistent email (must return generic invalid credentials, no leakage)
    login_nonexistent = client.post("/auth/login", json={
        "email": "nonexistent@betafirm.com",
        "password": "CorrectPassword"
    })
    assert login_nonexistent.status_code == 401
    assert login_nonexistent.json()["detail"] == INVALID_CREDENTIALS


def test_protected_routes_unauthenticated():
    # STEP 5 Test 3: accessing any protected route without a token returns 401
    assert client.get("/entities").status_code == 401
    assert client.post("/entities", json={"name": "X", "materiality_threshold": "100"}).status_code == 401
    assert client.delete("/entities/1").status_code == 401
    assert client.get("/entities/1/periods").status_code == 401
    assert client.post("/entities/1/scrutiny-run?period_start=2025-04-01&period_end=2026-03-31").status_code == 401
    assert client.get("/entities/1/exceptions").status_code == 401


def test_cross_organization_entity_access_returns_404():
    # STEP 5 Test 4 & 5: accessing another organization's entity_id returns 404 not entity data,
    # and full lifecycle: register Org A, create entity, register Org B, confirm Org B token cannot see Org A entity.
    
    # 1. Register Org A
    reg_a = client.post("/auth/register", json={
        "organization_name": "Org A CA Firm",
        "email": "auditor_a@orga.com",
        "password": "PasswordA-1234"
    })
    token_a = reg_a.json()["access_token"]
    headers_a = {"Authorization": f"Bearer {token_a}"}

    # 2. Create Entity under Org A
    create_ent = client.post("/entities", json={
        "name": "Org A Client Pvt Ltd",
        "materiality_threshold": "5000.00"
    }, headers=headers_a)
    assert create_ent.status_code == 201
    entity_a_id = create_ent.json()["id"]

    # Org A sees its entity
    list_a = client.get("/entities", headers=headers_a)
    assert list_a.status_code == 200
    assert len(list_a.json()) == 1
    assert list_a.json()[0]["id"] == entity_a_id

    # 3. Register Org B
    reg_b = client.post("/auth/register", json={
        "organization_name": "Org B CA Firm",
        "email": "auditor_b@orgb.com",
        "password": "PasswordB-1234"
    })
    token_b = reg_b.json()["access_token"]
    headers_b = {"Authorization": f"Bearer {token_b}"}

    # 4. Org B lists entities -> empty list (cannot see Org A entity)
    list_b = client.get("/entities", headers=headers_b)
    assert list_b.status_code == 200
    assert len(list_b.json()) == 0

    # 5. Org B tries to access Org A's entity_id -> returns 404 (not 403, no leakage)
    assert client.get(f"/entities/{entity_a_id}/periods", headers=headers_b).status_code == 404
    assert client.delete(f"/entities/{entity_a_id}", headers=headers_b).status_code == 404
    assert client.post(f"/entities/{entity_a_id}/scrutiny-run?period_start=2025-04-01&period_end=2026-03-31", headers=headers_b).status_code == 404
    assert client.get(f"/entities/{entity_a_id}/exceptions", headers=headers_b).status_code == 404
    assert client.patch(f"/entities/{entity_a_id}/exceptions/1", json={"status": "CLEARED"}, headers=headers_b).status_code == 404


def test_secret_key_missing_raises_startup_error(monkeypatch):
    # Genuinely remove SECRET_KEY from OS environment
    monkeypatch.delenv("SECRET_KEY", raising=False)
    
    from app.auth.security import get_secret_key
    from app.main import on_startup
    
    # 1. Verify get_secret_key() raises RuntimeError when env var is missing
    with pytest.raises(RuntimeError) as exc_info:
        get_secret_key()
    assert "SECRET_KEY environment variable is not set" in str(exc_info.value)

    # 2. Verify app on_startup hook fails loud, preventing server from starting up
    with pytest.raises(RuntimeError) as startup_exc_info:
        on_startup()
    assert "SECRET_KEY environment variable is not set" in str(startup_exc_info.value)


def test_google_client_id_missing_raises_startup_error(monkeypatch):
    monkeypatch.delenv("GOOGLE_CLIENT_ID", raising=False)
    
    from app.auth.security import get_google_client_id
    from app.main import on_startup

    with pytest.raises(RuntimeError) as exc_info:
        get_google_client_id()
    assert "GOOGLE_CLIENT_ID environment variable is not set" in str(exc_info.value)

    with pytest.raises(RuntimeError) as startup_exc_info:
        on_startup()
    assert "GOOGLE_CLIENT_ID environment variable is not set" in str(startup_exc_info.value)


def test_auth_login_google_account_password_attempt_rejected():
    from unittest.mock import patch
    
    # 1. Register a Google account via /auth/google
    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "email": "google_user@gmail.com",
            "email_verified": True,
            "sub": "google-sub-password-test",
        }
        
        reg_res = client.post("/auth/google", json={
            "id_token": "valid-mock-id-token",
            "organization_name": "Google User Firm"
        })
        assert reg_res.status_code == 200
        assert reg_res.json()["organization_name"] == "Google User Firm"
        assert reg_res.json()["role"] == "admin"

    # 2. Password login for a Google-only account gets the same generic answer as any other failure
    login_res = client.post("/auth/login", json={
        "email": "google_user@gmail.com",
        "password": "AnyPassword123"
    })
    assert login_res.status_code == 401
    assert login_res.json()["detail"] == INVALID_CREDENTIALS


def test_auth_google_account_linking_and_new_org_flow():
    from unittest.mock import patch

    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "email": "new_google_auditor@gmail.com",
            "email_verified": True,
            "sub": "google-sub-new-account",
        }

        # 1. First attempt: new account without organization_name -> 422 Unprocessable Entity
        res_no_org = client.post("/auth/google", json={"id_token": "mock-token-1"})
        assert res_no_org.status_code == 422
        assert "organization_name is required" in res_no_org.json()["detail"]

        # 2. Second attempt: provide organization_name -> 200 Created
        res_with_org = client.post("/auth/google", json={
            "id_token": "mock-token-1",
            "organization_name": "New Google Firm Ltd"
        })
        assert res_with_org.status_code == 200
        token = res_with_org.json()["access_token"]
        assert res_with_org.json()["email"] == "new_google_auditor@gmail.com"
        assert res_with_org.json()["organization_name"] == "New Google Firm Ltd"
        assert res_with_org.json()["role"] == "admin"

        # Verify token works on protected endpoints
        ent_res = client.get("/entities", headers={"Authorization": f"Bearer {token}"})
        assert ent_res.status_code == 200

        # 3. Third attempt (Account Linking): sign in again with same Google account -> logs straight in without org_name
        res_relogin = client.post("/auth/google", json={"id_token": "mock-token-1"})
        assert res_relogin.status_code == 200
        assert res_relogin.json()["email"] == "new_google_auditor@gmail.com"
        assert res_relogin.json()["organization_name"] == "New Google Firm Ltd"
        assert res_relogin.json()["role"] == "admin"


def test_auth_google_rejects_unverified_email():
    from unittest.mock import patch

    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "email": "unverified@gmail.com",
            "email_verified": False,
            "sub": "google-sub-unverified",
        }
        response = client.post("/auth/google", json={"id_token": "token"})

    assert response.status_code == 401
    assert response.json()["detail"] == "Invalid Google token: email not verified"


def test_auth_google_takes_over_an_unverified_password_account_safely():
    from unittest.mock import patch

    email = "target@example.com"
    client.post("/auth/register", json={
        "organization_name": "Password Firm",
        "email": email,
        "password": "AttackerPassword123!",
    })

    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "email": email,
            "email_verified": True,
            "sub": "google-sub-real-owner",
        }
        response = client.post("/auth/google", json={"id_token": "token"})

    assert response.status_code == 200
    password_response = client.post("/auth/login", json={
        "email": email,
        "password": "AttackerPassword123!",
    })
    assert password_response.status_code == 401


def test_auth_google_uses_stable_sub_and_rejects_conflicting_sub():
    from unittest.mock import patch

    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {
            "email": "original@example.com",
            "email_verified": True,
            "sub": "google-sub-stable",
        }
        assert client.post("/auth/google", json={
            "id_token": "first-token",
            "organization_name": "Stable Firm",
        }).status_code == 200

        mock_verify.return_value = {
            "email": "renamed@example.com",
            "email_verified": True,
            "sub": "google-sub-stable",
        }
        assert client.post("/auth/google", json={"id_token": "renamed-token"}).status_code == 200

        mock_verify.return_value = {
            "email": "original@example.com",
            "email_verified": True,
            "sub": "google-sub-different",
        }
        conflicting = client.post("/auth/google", json={"id_token": "conflicting-token"})

    assert conflicting.status_code == 401


def test_login_failures_are_indistinguishable(monkeypatch):
    client.post("/auth/register", json={"organization_name": "Enum Firm", "email": "enum@firm.com", "password": "CorrectPassword"})
    from app.db.models import User
    from app.db.session import get_db
    db = next(app.dependency_overrides[get_db]())
    db.add(User(organization_id=db.query(User).first().organization_id, email="googleonly@firm.com", hashed_password=None, google_sub="g-1", email_verified=True))
    db.commit()

    checked = []
    real_verify = auth_router.verify_password
    monkeypatch.setattr(auth_router, "verify_password", lambda pw, h: checked.append(h) or real_verify(pw, h))

    bodies = [
        client.post("/auth/login", json={"email": email, "password": "WrongPassword"})
        for email in ("enum@firm.com", "nobody@firm.com", "googleonly@firm.com")
    ]
    assert [b.status_code for b in bodies] == [401, 401, 401]
    assert len({b.text for b in bodies}) == 1
    # Every failure runs bcrypt once, so response time does not reveal whether the email exists.
    assert len(checked) == 3


def test_email_is_case_insensitive_across_register_and_login():
    res = client.post("/auth/register", json={"organization_name": "Case Firm", "email": "  Mixed.Case@Firm.COM ", "password": "CorrectPassword"})
    assert res.status_code == 201, res.text
    assert res.json()["email"] == "mixed.case@firm.com"

    login = client.post("/auth/login", json={"email": "MIXED.case@firm.com", "password": "CorrectPassword"})
    assert login.status_code == 200, login.text

    dup = client.post("/auth/register", json={"organization_name": "Case Firm 2", "email": "mixed.CASE@firm.com", "password": "CorrectPassword"})
    assert dup.status_code == 400


@pytest.mark.parametrize("password, message", [
    ("short-11-ch", "at least 12 characters"),
    ("é" * 37, "at most 72 bytes"),  # 37 characters, 74 bytes
])
def test_register_enforces_password_policy(password, message):
    res = client.post("/auth/register", json={"organization_name": "Policy Firm", "email": "policy@firm.com", "password": password})
    assert res.status_code == 422
    assert message in res.text


def test_login_with_over_long_password_is_plain_invalid_credentials():
    client.post("/auth/register", json={"organization_name": "Long Firm", "email": "long@firm.com", "password": "CorrectPassword"})
    res = client.post("/auth/login", json={"email": "long@firm.com", "password": "x" * 100})
    assert res.status_code == 401
    assert res.json()["detail"] == INVALID_CREDENTIALS


def test_lowercase_email_migration(tmp_path):
    from sqlalchemy import create_engine, text
    from test_connector_tokens import _alembic

    def seeded_db(name, emails):
        db_path = tmp_path / name
        assert _alembic(db_path, "upgrade", "20261106_fs_reclass_overrides").returncode == 0
        engine = create_engine(f"sqlite:///{db_path}")
        with engine.begin() as conn:
            conn.execute(text("INSERT INTO organizations (id, name) VALUES (1, 'Org')"))
            for i, email in enumerate(emails, start=1):
                conn.execute(text("INSERT INTO users (id, organization_id, email) VALUES (:id, 1, :email)"), {"id": i, "email": email})
        return db_path, engine

    db_path, engine = seeded_db("ok.db", ["Alice@Firm.com", "bob@firm.com"])
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    with engine.connect() as conn:
        assert [r[0] for r in conn.execute(text("SELECT email FROM users ORDER BY id"))] == ["alice@firm.com", "bob@firm.com"]

    db_path, engine = seeded_db("clash.db", ["Carol@firm.com", "carol@firm.com"])
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode != 0
    assert "differ only by case" in up.stderr
    with engine.connect() as conn:
        assert [r[0] for r in conn.execute(text("SELECT email FROM users ORDER BY id"))] == ["Carol@firm.com", "carol@firm.com"]


def test_password_hashing_uses_cost_12_unless_overridden(monkeypatch):
    from app.auth.security import hash_password, verify_password
    monkeypatch.delenv("BCRYPT_ROUNDS", raising=False)
    hashed = hash_password("a-long-enough-password")
    assert hashed.startswith("$2b$12$") and verify_password("a-long-enough-password", hashed)


def test_closed_signup_blocks_new_firms_but_not_invites_or_existing_users(monkeypatch):
    from unittest.mock import patch

    payload = {"organization_name": "Open Firm", "email": "admin@openfirm.com", "password": "long-enough-password"}
    admin = client.post("/auth/register", json=payload).json()
    headers = {"Authorization": f"Bearer {admin['access_token']}"}
    invite = client.post("/org/invites", headers=headers, json={"email": "invited@openfirm.com", "role": "preparer"}).json()

    monkeypatch.setenv("ALLOW_REGISTRATION", "0")

    closed = client.post("/auth/register", json={**payload, "email": "late@newfirm.com"})
    assert closed.status_code == 403
    assert "closed" in closed.json()["detail"]
    assert client.post("/auth/login", json={"email": "late@newfirm.com", "password": payload["password"]}).status_code == 401

    with patch("google.oauth2.id_token.verify_oauth2_token") as mock_verify:
        mock_verify.return_value = {"email": "stranger@gmail.com", "email_verified": True, "sub": "sub-stranger"}
        assert client.post("/auth/google", json={"id_token": "t"}).status_code == 403
        assert client.post("/auth/google", json={"id_token": "t", "organization_name": "Nope"}).status_code == 403

    assert client.post("/auth/login", json={"email": payload["email"], "password": payload["password"]}).status_code == 200
    joined = client.post("/auth/invite/accept", json={"token": invite["token"], "password": "long-enough-password"})
    assert joined.status_code == 200
    assert joined.json()["organization_id"] == admin["organization_id"]
