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


