"""Acceptance tests for the P1 spec items H6 (re-upload of a SUPERSEDED or FAILED export) and H7 (IntegrityError to 409).

Written from the acceptance criteria. The web Tally route and the connector route are both covered.
"""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError

from datetime import date

from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement
from app.db.models import BalanceCheckpoint, ImportBatch, JournalEntry, TrialBalanceSnapshot, Transaction, User
from app.ingestion import connector_upload
from app.main import app
from app.routers import entities as entities_router
from conftest import TestingSessionLocal
from test_connector_upload import _batches as _connector_batches
from test_connector_upload import _setup as _connector_setup
from test_connector_upload import _upload as _connector_upload
from test_connector_upload import _xml as _connector_xml

client = TestClient(app)
GOLDEN = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes()
# Same financial year, different bytes: a later export that replaces the first one as the active batch.
REVISED = GOLDEN.replace(b"</ENVELOPE>", b"<!-- revised export -->\n</ENVELOPE>", 1)
assert REVISED != GOLDEN
FY25 = {"period_start": "2025-04-01", "period_end": "2026-03-31"}


@pytest.fixture(autouse=True)
def _connector_limits():
    connector_upload.rate_limiter.reset()


def _register():
    response = client.post("/auth/register", json={
        "organization_name": f"H6 Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": "Password123!",
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _entity(headers) -> int:
    response = client.post("/entities", headers=headers, json={"name": "H6 Client", "materiality_threshold": "100.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _web_upload(headers, entity_id: int, contents: bytes, query: str = ""):
    return client.post(f"/entities/{entity_id}/upload{query}", headers=headers, files={"file": ("ready.xml", contents, "text/xml")})


def _statuses(entity_id: int) -> dict[int, str]:
    with TestingSessionLocal() as db:
        return {b.id: b.status for b in db.scalars(select(ImportBatch).where(ImportBatch.entity_id == entity_id)).all()}


def _set_status(batch_id: int, status: str) -> None:
    with TestingSessionLocal() as db:
        db.get(ImportBatch, batch_id).status = status
        db.commit()


def _fail_batch_like_a_rolled_back_import(batch_id: int) -> None:
    """The state a failed import leaves: the savepoint rolled the canonical rows back, the batch row is FAILED."""
    with TestingSessionLocal() as db:
        for model in (JournalEntry, BalanceCheckpoint, TrialBalanceSnapshot, Transaction):
            db.execute(delete(model).where(model.import_batch_id == batch_id))
        db.get(ImportBatch, batch_id).status = "FAILED"
        db.commit()


def _journal_rows(batch_id: int) -> int:
    with TestingSessionLocal() as db:
        return db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.import_batch_id == batch_id))


def _lock_fy25(org_id: int, entity_id: int) -> None:
    with TestingSessionLocal() as db:
        db.add(Engagement(organization_id=org_id, entity_id=entity_id, name=f"Locked {uuid.uuid4().hex[:6]}",
                          period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), status="locked"))
        db.commit()


def _web_batch_pair(headers, entity_id: int) -> tuple[int, int]:
    """A is the first export, then B replaces it: A SUPERSEDED, B ACTIVE."""
    first = _web_upload(headers, entity_id, GOLDEN)
    assert first.status_code == 200, first.text
    second = _web_upload(headers, entity_id, REVISED)
    assert second.status_code == 200, second.text
    a, b = first.json()["import_batch_id"], second.json()["import_batch_id"]
    assert _statuses(entity_id) == {a: "SUPERSEDED", b: "ACTIVE"}
    return a, b


# --- H6, web Tally route ---


def test_web_identical_superseded_export_is_reactivated_and_the_previous_active_batch_is_superseded():
    headers, _ = _register()
    entity_id = _entity(headers)
    a, b = _web_batch_pair(headers, entity_id)
    journal_a = _journal_rows(a)
    assert journal_a > 0

    again = _web_upload(headers, entity_id, GOLDEN)
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["import_batch_id"] == a
    assert body["active_batch_ids"] == [a]
    assert _statuses(entity_id) == {a: "ACTIVE", b: "SUPERSEDED"}
    # No new batch row: reactivation reuses the stored one.
    assert len(_statuses(entity_id)) == 2
    # The reactivated batch still has its journal rows: nothing was re-normalised or deleted.
    assert _journal_rows(a) == journal_a


def test_web_identical_failed_batch_is_retried_and_becomes_active():
    headers, _ = _register()
    entity_id = _entity(headers)
    first = _web_upload(headers, entity_id, GOLDEN)
    assert first.status_code == 200, first.text
    a = first.json()["import_batch_id"]
    journal_a = _journal_rows(a)
    _fail_batch_like_a_rolled_back_import(a)
    assert _journal_rows(a) == 0

    retry = _web_upload(headers, entity_id, GOLDEN)
    assert retry.status_code == 200, retry.text
    assert retry.json()["import_batch_id"] == a
    assert _statuses(entity_id) == {a: "ACTIVE"}
    # The retry re-stages the same rows; it must not double them.
    assert _journal_rows(a) == journal_a


def test_web_identical_active_export_replays_without_changing_anything():
    headers, _ = _register()
    entity_id = _entity(headers)
    first = _web_upload(headers, entity_id, GOLDEN)
    assert first.status_code == 200, first.text
    a = first.json()["import_batch_id"]
    journal_a = _journal_rows(a)
    replay = _web_upload(headers, entity_id, GOLDEN)
    assert replay.status_code == 200, replay.text
    assert replay.json()["import_batch_id"] == a
    assert _statuses(entity_id) == {a: "ACTIVE"}
    assert _journal_rows(a) == journal_a


def test_web_reactivation_is_refused_while_a_locked_engagement_covers_the_period():
    headers, org_id = _register()
    entity_id = _entity(headers)
    a, b = _web_batch_pair(headers, entity_id)
    _lock_fy25(org_id, entity_id)

    response = _web_upload(headers, entity_id, GOLDEN)
    assert response.status_code == 409, response.text
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    assert _statuses(entity_id) == {a: "SUPERSEDED", b: "ACTIVE"}


def test_web_superseded_export_for_a_different_period_is_refused_and_nothing_changes():
    headers, _ = _register()
    entity_id = _entity(headers)
    a, b = _web_batch_pair(headers, entity_id)

    other_period = "?clear_only_period=true&target_period_start=2024-04-01&target_period_end=2025-03-31"
    response = _web_upload(headers, entity_id, GOLDEN, query=other_period)
    assert 400 <= response.status_code < 500, response.text
    assert _statuses(entity_id) == {a: "SUPERSEDED", b: "ACTIVE"}


def test_web_reactivation_of_a_superseded_batch_by_the_same_period_target_is_accepted():
    # The period the user picks equals the batch's own coverage: the reactivation is allowed.
    headers, _ = _register()
    entity_id = _entity(headers)
    a, b = _web_batch_pair(headers, entity_id)
    response = _web_upload(headers, entity_id, GOLDEN, query="?clear_only_period=true&target_period_start=2025-04-01&target_period_end=2026-03-31")
    assert response.status_code == 200, response.text
    assert _statuses(entity_id) == {a: "ACTIVE", b: "SUPERSEDED"}


# --- H6, connector route ---


def test_connector_failed_duplicate_is_retried_and_activated():
    ctx = _connector_setup()
    first = _connector_upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    _fail_batch_like_a_rolled_back_import(first["import_batch_id"])

    retry = _connector_upload(ctx["token"], entity_id=ctx["entity_id"])
    assert retry.status_code == 200, retry.text
    body = retry.json()
    assert body["import_batch_id"] == first["import_batch_id"]
    assert body["idempotent_replay"] is False
    assert {b.id: b.status for b in _connector_batches(ctx["entity_id"])} == {first["import_batch_id"]: "ACTIVE"}


def test_connector_active_duplicate_is_still_an_idempotent_replay():
    ctx = _connector_setup()
    first = _connector_upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    replay = _connector_upload(ctx["token"], entity_id=ctx["entity_id"])
    assert replay.status_code == 200, replay.text
    assert replay.json()["idempotent_replay"] is True
    assert replay.json()["import_batch_id"] == first["import_batch_id"]
    assert len(_connector_batches(ctx["entity_id"])) == 1


def test_connector_superseded_reactivation_keeps_the_journal_and_supersedes_the_other():
    ctx = _connector_setup()
    first = _connector_upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    other = _connector_upload(ctx["token"], xml=_connector_xml().replace(b"</ENVELOPE>", b"<!-- re-export --></ENVELOPE>"))
    assert other.status_code == 200, other.text
    other_id = other.json()["import_batch_id"]
    journal_first = _journal_rows(first["import_batch_id"])

    again = _connector_upload(ctx["token"], entity_id=ctx["entity_id"])
    assert again.status_code == 200, again.text
    assert again.json()["import_batch_id"] == first["import_batch_id"]
    assert {b.id: b.status for b in _connector_batches(ctx["entity_id"])} == {first["import_batch_id"]: "ACTIVE", other_id: "SUPERSEDED"}
    assert _journal_rows(first["import_batch_id"]) == journal_first


def test_connector_reactivation_under_a_lock_is_409_and_statuses_do_not_move():
    ctx = _connector_setup()
    first = _connector_upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    other = _connector_upload(ctx["token"], xml=_connector_xml().replace(b"</ENVELOPE>", b"<!-- re-export --></ENVELOPE>")).json()
    _set_status(first["import_batch_id"], "SUPERSEDED")
    _set_status(other["import_batch_id"], "ACTIVE")
    with TestingSessionLocal() as db:
        db.add(Engagement(organization_id=ctx["org_id"], entity_id=ctx["entity_id"], name="Locked FY25",
                          period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), status="locked"))
        db.commit()

    response = _connector_upload(ctx["token"], entity_id=ctx["entity_id"])
    assert response.status_code == 409, response.text
    assert response.json()["detail"]["code"] == "engagement_locked"
    assert {b.id: b.status for b in _connector_batches(ctx["entity_id"])} == {
        first["import_batch_id"]: "SUPERSEDED", other["import_batch_id"]: "ACTIVE",
    }


# --- H7: an unhandled IntegrityError is a generic 409 with no SQL or constraint text ---


def _raise_integrity(*_args, **_kwargs):
    raise IntegrityError(
        "INSERT INTO entities (organization_id, name, materiality_threshold) VALUES (?, ?, ?)",
        {"name": "Acme"},
        Exception("UNIQUE constraint failed: entities.organization_id, entities.name"),
    )


def test_unhandled_integrity_error_becomes_the_exact_generic_409(monkeypatch):
    headers, _ = _register()
    monkeypatch.setattr(entities_router, "require_auditor", _raise_integrity)
    response = client.get("/entities", headers=headers)
    assert response.status_code == 409, response.text
    assert response.json() == {"detail": "Conflict: the request conflicts with existing data"}
    text = response.text.lower()
    for leaked in ("insert", "unique", "constraint", "entities.", "sql", "organization_id"):
        assert leaked not in text, leaked


def test_unhandled_integrity_error_on_a_write_route_is_the_same_generic_409(monkeypatch):
    headers, _ = _register()
    monkeypatch.setattr(entities_router, "require_auditor", _raise_integrity)
    response = client.post("/entities", headers=headers, json={"name": "Acme", "materiality_threshold": "1"})
    assert response.status_code == 409, response.text
    assert response.json() == {"detail": "Conflict: the request conflicts with existing data"}
