"""P1 audit fixes: H6 inactive re-upload, H7 app-wide IntegrityError 409, H4 one approval path, H8 per-IP lockout."""

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, event, func, select
from sqlalchemy.orm import sessionmaker

from app.audit.evidence import EvidenceFolder
from app.db.base import Base
from app.db.models import AuditActivity
from app.db.session import get_db
from app.main import app
from conftest import TestingSessionLocal
from test_connector_upload import _batches, _setup, _upload, _xml
from test_p0_spec_acceptance import _engagement, _entity, _insert_engagement, _register, _user

client = TestClient(app)
PASSWORD = "Password123!"


GOLDEN = Path(__file__).parent / "fixtures" / "golden_tally.xml"


def _reexport(xml: bytes) -> bytes:
    # Same company and period, different bytes: a later re-export.
    return xml.replace(b"</ENVELOPE>", b"<!-- re-export --></ENVELOPE>")


def _other_export() -> bytes:
    return _reexport(_xml())


def _fail_normalizer(monkeypatch) -> None:
    def boom(*_args, **_kwargs):
        raise ValueError("normalizer exploded")

    monkeypatch.setattr("app.ingestion.pipeline.normalize_tally_data", boom)


def _statuses(entity_id: int) -> dict[int, str]:
    return {batch.id: batch.status for batch in _batches(entity_id)}


# --- H6: web upload ---


def _web_upload(headers, entity_id: int, xml: bytes):
    return client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("tally.xml", xml, "application/xml")})


def test_h6_web_reupload_of_superseded_batch_reactivates_it():
    headers, _ = _register()
    entity_id = _entity(headers)
    first = _web_upload(headers, entity_id, GOLDEN.read_bytes())
    assert first.status_code == 200, first.text
    second = _web_upload(headers, entity_id, _reexport(GOLDEN.read_bytes()))
    assert second.status_code == 200, second.text
    first_id, second_id = first.json()["import_batch_id"], second.json()["import_batch_id"]
    assert _statuses(entity_id) == {first_id: "SUPERSEDED", second_id: "ACTIVE"}

    again = _web_upload(headers, entity_id, GOLDEN.read_bytes())
    assert again.status_code == 200, again.text
    assert again.json()["import_batch_id"] == first_id
    assert again.json()["status"] == "ACTIVE"
    assert _statuses(entity_id) == {first_id: "ACTIVE", second_id: "SUPERSEDED"}


def test_h6_web_reupload_of_failed_batch_is_a_fresh_attempt(monkeypatch):
    headers, _ = _register()
    entity_id = _entity(headers)
    with monkeypatch.context() as patch:
        _fail_normalizer(patch)
        first = _web_upload(headers, entity_id, GOLDEN.read_bytes())
    assert first.status_code == 400, first.text
    batch_id = first.json()["detail"]["failed_batch_id"]
    assert _statuses(entity_id) == {batch_id: "FAILED"}

    again = _web_upload(headers, entity_id, GOLDEN.read_bytes())
    assert again.status_code == 200, again.text
    assert again.json()["import_batch_id"] == batch_id  # the failed row is reused (content-hash unique constraint)
    assert _statuses(entity_id) == {batch_id: "ACTIVE"}


# --- H6: connector upload ---


def test_h6_connector_reupload_of_superseded_batch_reactivates_it():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert first.status_code == 200, first.text
    second = _upload(ctx["token"], xml=_other_export())
    assert second.status_code == 200, second.text
    first_id, second_id = first.json()["import_batch_id"], second.json()["import_batch_id"]
    assert _statuses(ctx["entity_id"]) == {first_id: "SUPERSEDED", second_id: "ACTIVE"}

    again = _upload(ctx["token"])
    assert again.status_code == 200, again.text
    body = again.json()
    assert body["import_batch_id"] == first_id
    assert body["idempotent_replay"] is False
    assert _statuses(ctx["entity_id"]) == {first_id: "ACTIVE", second_id: "SUPERSEDED"}


def test_h6_connector_reupload_of_failed_batch_is_a_fresh_attempt(monkeypatch):
    ctx = _setup()
    with monkeypatch.context() as patch:
        _fail_normalizer(patch)
        first = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert first.status_code == 422, first.text
    batch_id = first.json()["detail"]["failed_batch_id"]
    assert _statuses(ctx["entity_id"]) == {batch_id: "FAILED"}

    again = _upload(ctx["token"], entity_id=ctx["entity_id"])
    assert again.status_code == 200, again.text
    assert again.json()["import_batch_id"] == batch_id
    assert again.json()["idempotent_replay"] is False
    assert _statuses(ctx["entity_id"]) == {batch_id: "ACTIVE"}


def test_h6_connector_reactivation_still_respects_the_engagement_lock():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"])
    second = _upload(ctx["token"], xml=_other_export())
    first_id, second_id = first.json()["import_batch_id"], second.json()["import_batch_id"]
    _insert_engagement(ctx["org_id"], ctx["entity_id"], status="locked")

    again = _upload(ctx["token"])
    assert again.status_code == 409, again.text
    assert again.json()["detail"]["code"] == "engagement_locked"
    assert _statuses(ctx["entity_id"]) == {first_id: "SUPERSEDED", second_id: "ACTIVE"}


def test_h6_connector_active_duplicate_is_still_an_idempotent_replay():
    ctx = _setup()
    first = _upload(ctx["token"], entity_id=ctx["entity_id"]).json()
    again = _upload(ctx["token"])
    assert again.status_code == 200, again.text
    assert again.json()["idempotent_replay"] is True
    assert again.json()["import_batch_id"] == first["import_batch_id"]


# --- H7: app-wide IntegrityError -> 409 ---


@pytest.fixture
def own_db(tmp_path):
    """Per-request sessions on a file DB, so the 409 rollback cannot wipe rows the test committed earlier."""
    engine = create_engine(f"sqlite:///{tmp_path / 'h7.db'}", connect_args={"check_same_thread": False})

    @event.listens_for(engine, "connect")
    def _fk_on(dbapi_connection, _record):
        dbapi_connection.execute("PRAGMA foreign_keys=ON")

    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False)

    def _get_db():
        db = session_factory()
        try:
            yield db
        finally:
            db.close()

    app.dependency_overrides[get_db] = _get_db
    yield session_factory
    app.dependency_overrides.pop(get_db, None)
    engine.dispose()


def _own_register():
    response = client.post("/auth/register", json={
        "organization_name": f"H7 Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": PASSWORD,
    })
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def test_h7_unhandled_integrity_error_is_a_generic_409_and_rolls_back(own_db):
    headers = _own_register()
    engagement_id = _engagement(headers, _entity(headers))
    url = f"/engagements/{engagement_id}/evidence/folders"
    parent = client.post(url, headers=headers, json={"name": "Bank"})
    assert parent.status_code == 201, parent.text
    child = {"name": "Statements", "parent_id": parent.json()["id"]}
    assert client.post(url, headers=headers, json=child).status_code == 201

    duplicate = client.post(url, headers=headers, json=child)
    assert duplicate.status_code == 409, duplicate.text
    assert duplicate.json() == {"detail": "Conflict: the request conflicts with existing data"}
    with own_db() as db:
        assert db.scalar(select(func.count()).select_from(EvidenceFolder).where(EvidenceFolder.engagement_id == engagement_id)) == 2
    assert client.get(url, headers=headers).status_code == 200


# --- H4: one planning approval path ---


def _to_under_review(headers, engagement_id: int) -> None:
    for action in ("prepare", "submit"):
        response = client.post(f"/engagements/{engagement_id}/planning/{action}", headers=headers)
        assert response.status_code == 200, response.text


def test_h4_planning_approve_is_gated_by_blocking_review_points():
    headers, org_id = _register()
    partner, _ = _user(org_id, "partner")
    engagement_id = _engagement(headers, _entity(headers))
    _to_under_review(headers, engagement_id)
    point = client.post(f"/engagements/{engagement_id}/review-queue", headers=headers, json={"title": "Tie out bank", "blocking": True})
    assert point.status_code == 201, point.text

    blocked = client.post(f"/engagements/{engagement_id}/planning/approve", headers=partner)
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["detail"] == "Blocking review points must be resolved before approval"

    resolved = client.patch(
        f"/engagements/{engagement_id}/review-queue/{point.json()['id']}",
        headers=headers,
        json={"status": "resolved", "resolution": "Tied out"},
    )
    assert resolved.status_code == 200, resolved.text
    approved = client.post(f"/engagements/{engagement_id}/planning/approve", headers=partner)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"

    locked = client.post(f"/engagements/{engagement_id}/planning/lock", headers=partner)
    assert locked.status_code == 200, locked.text
    assert locked.json()["status"] == "locked"
    with TestingSessionLocal() as db:
        actions = db.scalars(select(AuditActivity.action).where(AuditActivity.engagement_id == engagement_id)).all()
    assert "engagement.approved" in actions and "engagement.locked" in actions
    assert "engagement.planning_approved" not in actions and "engagement.planning_locked" not in actions


def test_h4_planning_approve_keeps_partner_role_rule():
    headers, org_id = _register()
    preparer, _ = _user(org_id, "preparer")
    engagement_id = _engagement(headers, _entity(headers))
    _to_under_review(headers, engagement_id)
    assert client.post(f"/engagements/{engagement_id}/planning/approve", headers=preparer).status_code == 403


# --- H8: lockout keyed per (IP, email) ---


def _login_from(ip: str, email: str, password: str):
    with TestClient(app, client=(ip, 50000)) as ip_client:
        return ip_client.post("/auth/login", json={"email": email, "password": password})


def test_h8_attacker_ip_is_locked_but_owner_can_still_sign_in_elsewhere():
    email = f"{uuid.uuid4().hex}@firm.com"
    assert client.post("/auth/register", json={"organization_name": "Lock Firm", "email": email, "password": PASSWORD}).status_code == 201
    for _ in range(5):
        assert _login_from("203.0.113.9", email, "wrong").status_code == 401

    # Same IP: locked, even with the right password.
    assert _login_from("203.0.113.9", email, PASSWORD).status_code == 429
    # Another IP: not locked; the owner signs in.
    assert _login_from("198.51.100.7", email, "wrong").status_code == 401
    assert _login_from("198.51.100.7", email, PASSWORD).status_code == 200
    # The attacker IP stays locked.
    assert _login_from("203.0.113.9", email, PASSWORD).status_code == 429


def test_h8_success_clears_the_pair_counter():
    email = f"{uuid.uuid4().hex}@firm.com"
    assert client.post("/auth/register", json={"organization_name": "Reset Firm", "email": email, "password": PASSWORD}).status_code == 201
    for _ in range(4):
        assert _login_from("192.0.2.1", email, "wrong").status_code == 401
    assert _login_from("192.0.2.1", email, PASSWORD).status_code == 200
    for _ in range(4):
        assert _login_from("192.0.2.1", email, "wrong").status_code == 401
    assert _login_from("192.0.2.1", email, PASSWORD).status_code == 200


def test_h8_email_backstop_locks_distributed_guessing():
    email = f"{uuid.uuid4().hex}@firm.com"
    for i in range(50):
        assert _login_from(f"10.0.{i}.1", email, "wrong").status_code == 401
    assert _login_from("10.9.9.9", email, "wrong").status_code == 429


def test_h4_lock_is_refused_while_a_blocking_review_point_is_unresolved():
    headers, org_id = _register()
    partner, _ = _user(org_id, "partner")
    engagement_id = _engagement(headers, _entity(headers))
    _to_under_review(headers, engagement_id)
    assert client.post(f"/engagements/{engagement_id}/planning/approve", headers=partner).status_code == 200
    point = client.post(f"/engagements/{engagement_id}/review-queue", headers=headers, json={"title": "Raised after approval", "blocking": True})
    assert point.status_code == 201, point.text

    for path in ("planning/lock", "lock"):
        blocked = client.post(f"/engagements/{engagement_id}/{path}", headers=partner)
        assert blocked.status_code == 409, f"{path}: {blocked.text}"
        assert blocked.json()["detail"] == "Blocking review points must be resolved before lock"

    resolved = client.patch(
        f"/engagements/{engagement_id}/review-queue/{point.json()['id']}",
        headers=headers,
        json={"status": "resolved", "resolution": "Cleared"},
    )
    assert resolved.status_code == 200, resolved.text
    locked = client.post(f"/engagements/{engagement_id}/lock", headers=partner)
    assert locked.status_code == 200, locked.text
    assert locked.json()["status"] == "locked"
