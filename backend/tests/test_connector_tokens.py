import os
import subprocess
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, inspect

from app.auth.connector_auth import get_connector_token, hash_token, mint_token
from app.auth.security import create_access_token, hash_password
from app.db.models import ConnectorToken, Organization, User
from app.db.session import get_db
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
BACKEND_DIR = Path(__file__).resolve().parents[1]
INVALID_BODY = {
    "detail": {
        "code": "token_invalid",
        "message": "Connector token is invalid or revoked. Pair the connector again.",
    }
}


def _naive_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _make_user(role: str, org_id: int | None = None) -> tuple[dict[str, str], int, int]:
    with TestingSessionLocal() as db:
        if org_id is None:
            org = Organization(name=f"Firm {uuid.uuid4().hex}")
            db.add(org)
            db.flush()
            org_id = org.id
        user = User(
            organization_id=org_id,
            email=f"{uuid.uuid4().hex}@example.com",
            hashed_password=hash_password("Password123!"),
            role=role,
        )
        db.add(user)
        db.flush()
        token = create_access_token(user.id, user.organization_id)
        db.commit()
        return {"Authorization": f"Bearer {token}"}, user.id, org_id


def _mint(headers, name="Office PC"):
    return client.post("/connector/tokens", headers=headers, json={"name": name})


def test_mint_returns_plaintext_once_and_db_holds_only_hash():
    headers, user_id, org_id = _make_user("admin")
    response = _mint(headers)
    assert response.status_code == 201, response.text
    body = response.json()
    assert set(body) == {"id", "name", "token", "token_prefix", "created_at"}
    assert body["token"].startswith("tcn_")
    assert body["token_prefix"] == body["token"][4:12]
    with TestingSessionLocal() as db:
        row = db.get(ConnectorToken, body["id"])
        assert row.token_hash == hash_token(body["token"])
        assert row.token_hash != body["token"]
        assert row.organization_id == org_id
        assert row.created_by_user_id == user_id
        assert row.scopes == "ingest"
        assert body["token"] not in {
            str(getattr(row, col.name)) for col in ConnectorToken.__table__.columns
        }


def test_mint_name_validation():
    headers, _, _ = _make_user("admin")
    assert _mint(headers, name="").status_code == 422
    assert _mint(headers, name="x" * 101).status_code == 422


def test_list_hides_secrets_newest_first_org_scoped():
    headers, _, org_id = _make_user("partner")
    other_headers, _, _ = _make_user("admin")
    first = _mint(headers, "first").json()
    second = _mint(headers, "second").json()
    _mint(other_headers, "other-org")
    listing = client.get("/connector/tokens", headers=headers)
    assert listing.status_code == 200
    rows = listing.json()
    assert [r["id"] for r in rows] == [second["id"], first["id"]]
    for row in rows:
        assert set(row) == {
            "id", "name", "token_prefix", "created_at", "last_used_at", "revoked_at", "created_by_email",
        }
        assert row["created_by_email"].endswith("@example.com")
    text = listing.text
    assert first["token"] not in text and second["token"] not in text
    assert "token_hash" not in text


@pytest.mark.parametrize("role", ["preparer", "client"])
def test_non_manager_roles_forbidden(role):
    admin_headers, _, org_id = _make_user("admin")
    token_id = _mint(admin_headers).json()["id"]
    headers, _, _ = _make_user(role, org_id)
    assert _mint(headers).status_code == 403
    assert client.get("/connector/tokens", headers=headers).status_code == 403
    assert client.delete(f"/connector/tokens/{token_id}", headers=headers).status_code == 403


@pytest.mark.parametrize("role", ["admin", "partner", "manager"])
def test_manager_roles_allowed(role):
    headers, _, _ = _make_user(role)
    assert _mint(headers).status_code == 201


def test_revoke_idempotent():
    headers, _, _ = _make_user("manager")
    token_id = _mint(headers).json()["id"]
    assert client.delete(f"/connector/tokens/{token_id}", headers=headers).status_code == 204
    with TestingSessionLocal() as db:
        first_revoked = db.get(ConnectorToken, token_id).revoked_at
    assert first_revoked is not None
    assert client.delete(f"/connector/tokens/{token_id}", headers=headers).status_code == 204
    with TestingSessionLocal() as db:
        assert db.get(ConnectorToken, token_id).revoked_at == first_revoked
    rows = client.get("/connector/tokens", headers=headers).json()
    assert rows[0]["revoked_at"] is not None


def test_cross_org_revoke_404():
    headers, _, _ = _make_user("admin")
    other_headers, _, _ = _make_user("admin")
    token_id = _mint(headers).json()["id"]
    assert client.delete(f"/connector/tokens/{token_id}", headers=other_headers).status_code == 404
    with TestingSessionLocal() as db:
        assert db.get(ConnectorToken, token_id).revoked_at is None
    assert client.delete("/connector/tokens/999999", headers=headers).status_code == 404


def test_requires_jwt():
    assert client.get("/connector/tokens").status_code in (401, 403)


# --- get_connector_token dependency, exercised via a test-only app ---

probe_app = FastAPI()


@probe_app.get("/probe")
def _probe(token: ConnectorToken = Depends(get_connector_token)):
    return {"id": token.id, "org": token.organization_id}


@pytest.fixture
def probe_client():
    def _override():
        db = TestingSessionLocal()
        try:
            yield db
        finally:
            db.close()

    probe_app.dependency_overrides[get_db] = _override
    yield TestClient(probe_app)
    probe_app.dependency_overrides.clear()


def _insert_token(org_id, scopes="ingest", revoked=False, last_used_at=None):
    plaintext, prefix, token_hash = mint_token()
    with TestingSessionLocal() as db:
        row = ConnectorToken(
            organization_id=org_id,
            name="t",
            token_prefix=prefix,
            token_hash=token_hash,
            scopes=scopes,
            revoked_at=_naive_now() if revoked else None,
            last_used_at=last_used_at,
        )
        db.add(row)
        db.commit()
        return plaintext, row.id


def test_mint_token_shape():
    plaintext, prefix, token_hash = mint_token()
    assert plaintext.startswith("tcn_")
    assert prefix == plaintext[4:12] and len(prefix) == 8
    assert token_hash == hash_token(plaintext) and len(token_hash) == 64
    assert mint_token()[0] != plaintext


def test_dependency_valid_token(probe_client):
    _, _, org_id = _make_user("admin")
    plaintext, token_id = _insert_token(org_id)
    response = probe_client.get("/probe", headers={"Authorization": f"Bearer {plaintext}"})
    assert response.status_code == 200
    assert response.json() == {"id": token_id, "org": org_id}


def test_dependency_unknown_and_revoked_identical_401(probe_client):
    _, _, org_id = _make_user("admin")
    revoked, _ = _insert_token(org_id, revoked=True)
    responses = [
        probe_client.get("/probe", headers={"Authorization": "Bearer tcn_unknown"}),
        probe_client.get("/probe", headers={"Authorization": f"Bearer {revoked}"}),
        probe_client.get("/probe"),
        probe_client.get("/probe", headers={"Authorization": "Basic abc"}),
        probe_client.get("/probe", headers={"Authorization": "Bearer "}),
    ]
    for response in responses:
        assert response.status_code == 401
        assert response.json() == INVALID_BODY


def test_dependency_scope_missing_403(probe_client):
    _, _, org_id = _make_user("admin")
    plaintext, _ = _insert_token(org_id, scopes="other")
    response = probe_client.get("/probe", headers={"Authorization": f"Bearer {plaintext}"})
    assert response.status_code == 403
    assert response.json()["detail"]["code"] == "scope_missing"


def test_last_used_throttled(probe_client):
    _, _, org_id = _make_user("admin")
    plaintext, token_id = _insert_token(org_id)
    headers = {"Authorization": f"Bearer {plaintext}"}
    with TestingSessionLocal() as db:
        assert db.get(ConnectorToken, token_id).last_used_at is None
    assert probe_client.get("/probe", headers=headers).status_code == 200
    with TestingSessionLocal() as db:
        first = db.get(ConnectorToken, token_id).last_used_at
    assert first is not None
    assert probe_client.get("/probe", headers=headers).status_code == 200
    with TestingSessionLocal() as db:
        assert db.get(ConnectorToken, token_id).last_used_at == first
        db.get(ConnectorToken, token_id).last_used_at = _naive_now() - timedelta(seconds=120)
        db.commit()
    assert probe_client.get("/probe", headers=headers).status_code == 200
    with TestingSessionLocal() as db:
        assert db.get(ConnectorToken, token_id).last_used_at > _naive_now() - timedelta(seconds=30)


# --- migration ---


def _alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = os.environ.copy()
    env["DATABASE_URL"] = f"sqlite:///{db_path}"
    env["PYTHONPATH"] = str(BACKEND_DIR)
    return subprocess.run(
        [str(Path(sys.executable).with_name("alembic")), *args],
        cwd=BACKEND_DIR, env=env, text=True, capture_output=True, check=False,
    )


def test_migrations_match_the_models(tmp_path):
    """`alembic check` finds nothing to autogenerate at head, so a future --autogenerate starts clean."""
    db_path = tmp_path / "check.db"
    assert _alembic(db_path, "upgrade", "head").returncode == 0
    check = _alembic(db_path, "check")
    assert check.returncode == 0, check.stdout + check.stderr


def test_migration_upgrade_and_downgrade(tmp_path):
    db_path = tmp_path / "m.db"
    up = _alembic(db_path, "upgrade", "head")
    assert up.returncode == 0, up.stderr
    inspector = inspect(create_engine(f"sqlite:///{db_path}"))
    assert inspector.has_table("connector_tokens")
    columns = {c["name"] for c in inspector.get_columns("entities")}
    assert {"tally_company_guid", "tally_company_name"} <= columns
    uniques = {u["name"] for u in inspector.get_unique_constraints("entities")}
    assert "uq_entity_org_tally_company_guid" in uniques

    down = _alembic(db_path, "downgrade", "20261027_ledger_group_path")
    assert down.returncode == 0, down.stderr
    inspector = inspect(create_engine(f"sqlite:///{db_path}"))
    assert not inspector.has_table("connector_tokens")
    columns = {c["name"] for c in inspector.get_columns("entities")}
    assert not ({"tally_company_guid", "tally_company_name"} & columns)
    assert "uq_entity_org_tally_company_guid" not in {
        u["name"] for u in inspector.get_unique_constraints("entities")
    }
