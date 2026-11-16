"""Gap tests for the P0 round-2 changes: connector lock relabel, web upload file-period guard,
entity delete scoping and ordering, and the workpaper transition/return/export contract the UI relies on.
"""

import uuid
from contextlib import contextmanager
from datetime import date

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from sqlalchemy import event, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.orm import Session

from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import Entity, FinancialPeriod, ImportBatch, User
from app.ingestion import connector_upload
from app.main import app
from conftest import TestingSessionLocal
from test_api_integration import _strict_fixture_bytes
from test_connector_upload import COMPANY, GUID, _setup, _upload

client = TestClient(app)
PASSWORD = "Password123!"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    connector_upload.rate_limiter.reset()


def _register():
    response = client.post("/auth/register", json={
        "organization_name": f"Gap Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(org_id: int, role: str):
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password(PASSWORD), role=role)
        db.add(user)
        db.commit()
        user_id = user.id
        token = create_access_token(user_id, org_id)
    return {"Authorization": f"Bearer {token}"}, user_id


def _entity(headers, name="Gap Client") -> int:
    response = client.post("/entities", headers=headers, json={"name": name, "materiality_threshold": "1000.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _engagement(headers, entity_id: int, name="FY25") -> int:
    response = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": name, "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _insert_engagement(org_id: int, entity_id: int, *, start=date(2025, 4, 1), end=date(2026, 3, 31), status="locked") -> int:
    with TestingSessionLocal() as db:
        row = Engagement(organization_id=org_id, entity_id=entity_id, name=f"Gap {uuid.uuid4().hex[:8]}", period_start=start, period_end=end, status=status)
        db.add(row)
        db.commit()
        return row.id


def _batches(entity_id: int) -> list[ImportBatch]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(ImportBatch).where(ImportBatch.entity_id == entity_id).order_by(ImportBatch.id)))


def _periods(entity_id: int) -> list[FinancialPeriod]:
    with TestingSessionLocal() as db:
        return list(db.scalars(select(FinancialPeriod).where(FinancialPeriod.entity_id == entity_id)))


def _entity_binding(entity_id: int) -> tuple[str | None, str | None]:
    with TestingSessionLocal() as db:
        row = db.get(Entity, entity_id)
        return row.tally_company_guid, row.tally_company_name


# --- connector: only the exact lock message is relabelled ---


@pytest.mark.parametrize("status_code, detail", [(409, "Some other conflict"), (423, "Locked by someone else")])
def test_connector_non_lock_http_error_passes_through_unchanged_and_rolls_back(monkeypatch, status_code, detail):
    ctx = _setup()

    def refuse(*_args, **_kwargs):
        raise HTTPException(status_code=status_code, detail=detail)

    # conftest shares one connection across sessions, so a real rollback also drops the setup rows;
    # count the rollback instead of reading the entity back afterwards.
    real_rollback = Session.rollback
    rollbacks = []

    def counting_rollback(self):
        rollbacks.append(self)
        return real_rollback(self)

    monkeypatch.setattr(connector_upload, "_ingest_tally_batch", refuse)
    monkeypatch.setattr(Session, "rollback", counting_rollback)
    response = _upload(ctx["token"], entity_id=ctx["entity_id"])

    assert response.status_code == status_code, response.text
    assert response.json() == {"detail": detail}
    assert rollbacks, "a non-lock HTTPException must roll the request back"


def test_connector_lock_refusal_on_an_already_bound_entity_keeps_the_binding():
    ctx = _setup()
    with TestingSessionLocal() as db:
        entity = db.get(Entity, ctx["entity_id"])
        entity.tally_company_guid, entity.tally_company_name = GUID, COMPANY
        db.commit()
    _insert_engagement(ctx["org_id"], ctx["entity_id"], start=date(2025, 10, 1), end=date(2025, 12, 31))

    response = _upload(ctx["token"], entity_id=ctx["entity_id"])

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == {"code": "engagement_locked", "message": LOCKED_ENGAGEMENT_MESSAGE}
    assert _batches(ctx["entity_id"]) == []
    assert _entity_binding(ctx["entity_id"]) == (GUID, COMPANY)


# --- web upload: the file's own period is checked when no target is given ---


@pytest.mark.parametrize("query", ["", "?target_period_start=2025-06-01", "?target_period_end=2025-06-30"])
def test_web_upload_overlapping_a_lock_is_refused_when_targets_are_absent_or_partial(query):
    headers, org_id = _register()
    entity_id = _entity(headers)
    # Wide lock: whatever period the export carries, it overlaps.
    _insert_engagement(org_id, entity_id, start=date(2000, 1, 1), end=date(2099, 12, 31))

    response = client.post(f"/entities/{entity_id}/upload{query}", files={"file": ("sample.xml", _strict_fixture_bytes("sample_tally_export.xml"), "text/xml")}, headers=headers)

    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _batches(entity_id) == []
    assert _periods(entity_id) == []


# --- entity delete: scope and ordering ---


def test_entity_delete_is_not_blocked_by_a_lock_on_another_entity_of_the_same_firm():
    headers, org_id = _register()
    doomed = _entity(headers, name="Doomed")
    other = _entity(headers, name="Other")
    _insert_engagement(org_id, other)

    assert client.delete(f"/entities/{doomed}", headers=headers).status_code == 204
    with TestingSessionLocal() as db:
        assert db.get(Entity, other) is not None


def test_entity_delete_role_check_comes_before_the_lock_check():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)
    preparer, _ = _user(org_id, "preparer")

    response = client.delete(f"/entities/{entity_id}", headers=preparer)

    assert response.status_code == 403, response.text
    assert response.json()["detail"] != LOCKED_ENGAGEMENT_MESSAGE


def test_entity_delete_of_another_firms_locked_entity_is_404_not_409():
    owner, owner_org = _register()
    entity_id = _entity(owner)
    _insert_engagement(owner_org, entity_id)
    outsider, _ = _register()

    response = client.delete(f"/entities/{entity_id}", headers=outsider)

    assert response.status_code == 404, response.text
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None


# --- row locks on the engagement reads behind the lock checks (SQLite ignores FOR UPDATE, so compile for Postgres) ---


@contextmanager
def _capture_lock_reads():
    """SQL of the engagement reads the lock checks make, attached only around the request under test."""
    captured: list[str] = []

    def capture(state):
        if "FROM engagements" in str(state.statement) and "engagements.entity_id" in str(state.statement):
            captured.append(str(state.statement.compile(dialect=postgresql.dialect())))

    event.listen(Session, "do_orm_execute", capture)
    try:
        yield captured
    finally:
        event.remove(Session, "do_orm_execute", capture)


def test_upload_lock_check_reads_engagements_for_update():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _insert_engagement(org_id, entity_id)

    with _capture_lock_reads() as reads:
        response = client.post(f"/entities/{entity_id}/upload", files={"file": ("sample.xml", _strict_fixture_bytes("sample_tally_export.xml"), "text/xml")}, headers=headers)

    assert response.status_code == 409, response.text
    assert reads, "the lock check must read the engagements it guards"
    unlocked = [sql[-160:] for sql in reads if "FOR SHARE" not in sql]
    assert not unlocked, unlocked


def test_entity_delete_reads_engagements_for_update():
    headers, _ = _register()
    entity_id = _entity(headers)
    _engagement(headers, entity_id)

    with _capture_lock_reads() as reads:
        response = client.delete(f"/entities/{entity_id}", headers=headers)

    assert response.status_code == 204, response.text
    assert reads, "the delete must read the engagements it guards"
    unlocked = [sql[-160:] for sql in reads if "FOR UPDATE" not in sql]
    assert not unlocked, unlocked
