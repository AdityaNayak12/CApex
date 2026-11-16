"""A FAILED batch retried with the same bytes is attributed to the new attempt, not the failed one."""

import uuid
from datetime import date
from pathlib import Path

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import hash_password
from app.db.models import Entity, ImportBatch, Organization, User
from app.ingestion.batches import create_import_batch, fail_import_batch, retry_failed_import_batch
from app.main import app
from conftest import TestingSessionLocal

client = TestClient(app)
GOLDEN = (Path(__file__).parent / "fixtures" / "golden_tally.xml").read_bytes()
FY25 = (date(2025, 4, 1), date(2026, 3, 31))


def _failed_batch(db, entity_id: int, user_id: int, contents: bytes, *, source: str, metadata: dict, filename: str) -> int:
    batch = create_import_batch(
        db, entity_id=entity_id, period_start=FY25[0], period_end=FY25[1], source=source, source_family="tally",
        coverage_start=FY25[0], coverage_end=FY25[1], original_filename=filename, contents=contents,
        uploaded_by_user_id=user_id, source_metadata=metadata, validation_report={"parser": "tally_xml"}, activate=False,
    )
    fail_import_batch(db, batch, errors=["first attempt failed"])
    db.commit()
    return batch.id


def test_web_upload_retrying_a_connector_failed_batch_is_attributed_to_the_web_upload():
    register = client.post("/auth/register", json={
        "organization_name": f"Retry {uuid.uuid4().hex}", "email": f"{uuid.uuid4().hex}@example.com", "password": "Password123!",
    })
    assert register.status_code == 201, register.text
    headers = {"Authorization": f"Bearer {register.json()['access_token']}"}
    entity_id = client.post("/entities", headers=headers, json={"name": "Retry Client", "materiality_threshold": "100.00"}).json()["id"]
    with TestingSessionLocal() as db:
        web_user = db.scalar(select(User).where(User.email == register.json()["email"]))
        connector_user = User(organization_id=web_user.organization_id, email=f"{uuid.uuid4().hex}@example.com",
                              hashed_password=hash_password("Password123!"), role="preparer")
        db.add(connector_user)
        db.flush()
        batch_id = _failed_batch(db, entity_id, connector_user.id, GOLDEN, source="tally_connector",
                                 metadata={"connector": "tally_connector", "token_id": 7, "parse_failure": True},
                                 filename="tally-connector-2026-03-31.xml")
        web_user_id = web_user.id

    response = client.post(f"/entities/{entity_id}/upload", headers=headers, files={"file": ("ledger.xml", GOLDEN, "text/xml")})
    assert response.status_code == 200, response.text
    assert response.json()["import_batch_id"] == batch_id
    with TestingSessionLocal() as db:
        batch = db.get(ImportBatch, batch_id)
        assert (batch.status, batch.source, batch.original_filename, batch.uploaded_by_user_id) == (
            "ACTIVE", "tally_xml", "ledger.xml", web_user_id)
        assert batch.source_metadata["parser"] == "tally_xml"
        assert not {"connector", "token_id", "parse_failure"} & set(batch.source_metadata)  # replaced, not merged


def test_retry_replaces_a_stale_parse_failure_flag():
    with TestingSessionLocal() as db:
        org = Organization(name=f"Retry {uuid.uuid4().hex}")
        db.add(org)
        db.flush()
        user = User(organization_id=org.id, email=f"{uuid.uuid4().hex}@example.com", hashed_password="x", role="preparer")
        entity = Entity(organization_id=org.id, name="Flagged", materiality_threshold=100)
        db.add_all([user, entity])
        db.flush()
        batch_id = _failed_batch(db, entity.id, user.id, b"<broken", source="tally_xml",
                                 metadata={"parser": "tally_xml", "parse_failure": True}, filename="broken.xml")
        retried = retry_failed_import_batch(
            db, batch_id, period_start=FY25[0], period_end=FY25[1], source="xlsx_gl",
            original_filename="gl.xlsx", uploaded_by_user_id=user.id, source_metadata=None,
        )
        assert (retried.status, retried.source, retried.original_filename) == ("STAGED", "xlsx_gl", "gl.xlsx")
        assert retried.source_metadata == {}
