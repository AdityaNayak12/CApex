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


