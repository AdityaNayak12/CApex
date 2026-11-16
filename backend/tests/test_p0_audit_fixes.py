"""Regression tests for audit P0 fixes C1-C4 and the H7 IntegrityError mapping."""

import io
import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.audit.evidence import EvidenceVersion
from app.audit.immutability import LOCKED_ENGAGEMENT_MESSAGE
from app.audit.planning import Engagement
from app.auth.security import create_access_token, hash_password
from app.db.models import AuditActivity, Entity, ImportBatch, User
from app.ingestion import connector_upload
from app.main import app
from conftest import TestingSessionLocal
from test_api_integration import _baseline_bytes, _gl_bytes, _strict_fixture_bytes
from test_connector_upload import _setup, _upload

client = TestClient(app)
XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    connector_upload.rate_limiter.reset()


def _register() -> tuple[dict[str, str], int]:
    response = client.post("/auth/register", json={
        "organization_name": f"Firm {uuid.uuid4().hex}",
        "email": f"{uuid.uuid4().hex}@example.com",
        "password": "Password123!",
    })
    assert response.status_code == 201, response.text
    with TestingSessionLocal() as db:
        org_id = db.scalar(select(User.organization_id).where(User.email == response.json()["email"]))
    return {"Authorization": f"Bearer {response.json()['access_token']}"}, org_id


def _user(org_id: int, role: str) -> tuple[dict[str, str], int]:
    with TestingSessionLocal() as db:
        user = User(organization_id=org_id, email=f"{uuid.uuid4().hex}@example.com", hashed_password=hash_password("Password123!"), role=role)
        db.add(user)
        db.commit()
        return {"Authorization": f"Bearer {create_access_token(user.id, user.organization_id)}"}, user.id


def _entity(headers, name="P0 Client") -> int:
    response = client.post("/entities", headers=headers, json={"name": name, "materiality_threshold": "1000.00"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _engagement(headers, entity_id: int, name="FY25") -> int:
    response = client.post("/engagements", headers=headers, json={"entity_id": entity_id, "name": name, "period_start": "2025-04-01", "period_end": "2026-03-31"})
    assert response.status_code == 201, response.text
    return response.json()["id"]


def _locked_engagement(org_id: int, entity_id: int, start=date(2025, 4, 1), end=date(2026, 3, 31)) -> int:
    with TestingSessionLocal() as db:
        row = Engagement(organization_id=org_id, entity_id=entity_id, name=f"Locked {uuid.uuid4().hex[:6]}", period_start=start, period_end=end, status="locked")
        db.add(row)
        db.commit()
        return row.id


def _upload_evidence(headers, engagement_id: int) -> dict:
    response = client.post(f"/engagements/{engagement_id}/evidence/files", headers=headers, files={"file": ("invoice.pdf", b"%PDF-1.7 evidence", "application/pdf")})
    assert response.status_code == 201, response.text
    return response.json()


# --- C1 entity delete ---


def test_entity_delete_refused_while_an_engagement_is_locked():
    headers, org_id = _register()
    entity_id = _entity(headers)
    _locked_engagement(org_id, entity_id)
    response = client.delete(f"/entities/{entity_id}", headers=headers)
    assert response.status_code == 409
    assert response.json()["detail"] == LOCKED_ENGAGEMENT_MESSAGE
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None


@pytest.mark.parametrize("role", ["manager", "preparer", "client"])
def test_entity_delete_requires_admin_or_partner(role):
    headers, org_id = _register()
    entity_id = _entity(headers)
    other, _ = _user(org_id, role)
    assert client.delete(f"/entities/{entity_id}", headers=other).status_code == 403
    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is not None


def test_entity_delete_by_partner_logs_surviving_activity_and_removes_evidence_files(tmp_path):
    headers, org_id = _register()
    entity_id = _entity(headers, name="Gone Ltd")
    engagement_id = _engagement(headers, entity_id)
    _upload_evidence(headers, engagement_id)
    with TestingSessionLocal() as db:
        key = db.scalar(select(EvidenceVersion.storage_key).where(EvidenceVersion.engagement_id == engagement_id))
    assert (Path(tmp_path) / key).is_file()

    partner, _ = _user(org_id, "partner")
    assert client.delete(f"/entities/{entity_id}", headers=partner).status_code == 204

    with TestingSessionLocal() as db:
        assert db.get(Entity, entity_id) is None
        activity = db.scalar(select(AuditActivity).where(AuditActivity.action == "entity.deleted", AuditActivity.organization_id == org_id))
        assert activity is not None
        assert activity.object_id == entity_id
        assert activity.metadata_json == {"entity_id": entity_id, "name": "Gone Ltd"}
    assert not (Path(tmp_path) / key).exists()


# --- C2 client scoping ---


def test_client_sees_only_engagements_they_are_a_member_of():
    headers, org_id = _register()
    entity_id = _entity(headers)
    engagement_a = _engagement(headers, entity_id, name="A")
    engagement_b = _engagement(headers, entity_id, name="B")
    file_a = _upload_evidence(headers, engagement_a)
    file_b = _upload_evidence(headers, engagement_b)
    client_headers, client_id = _user(org_id, "client")
    member = client.post(f"/engagements/{engagement_a}/planning/members", headers=headers, json={"user_id": client_id, "role": "client"})
    assert member.status_code == 201, member.text

    listed = client.get("/engagements", headers=client_headers)
    assert listed.status_code == 200
    assert [row["id"] for row in listed.json()] == [engagement_a]
    assert client.get(file_b["download_url"], headers=client_headers).status_code == 404
    assert client.get(f"/engagements/{engagement_b}/evidence", headers=client_headers).status_code == 404
    assert client.get(file_a["download_url"], headers=client_headers).status_code == 200
    assert client.get(f"/engagements/{engagement_a}/evidence", headers=client_headers).status_code == 200
    # Firm staff remain firm-wide.
    assert {row["id"] for row in client.get("/engagements", headers=headers).json()} == {engagement_a, engagement_b}


# --- C4 scrutiny on the minimal GL workbook ---


def test_scrutiny_runs_on_four_column_gl_workbook_with_baseline():
    headers, _ = _register()
    entity_id = _entity(headers)
    gl = client.post(
        f"/entities/{entity_id}/upload-xlsx/confirm",
        data={"column_mapping": "{}", "target_period_start": "2025-04-01", "target_period_end": "2026-03-31"},
        files={"file": ("gl.xlsx", io.BytesIO(_gl_bytes()), XLSX)},
        headers=headers,
    )
    assert gl.status_code == 200, gl.text
    baseline = client.post(
        f"/entities/{entity_id}/upload-xlsx/baseline",
        data={"target_period_start": "2025-04-01", "target_period_end": "2026-03-31", "expected_currency": "INR", "expected_balance_date": "2025-03-31"},
        files={"file": ("baseline.xlsx", io.BytesIO(_baseline_bytes()), XLSX)},
        headers=headers,
    )
    assert baseline.status_code == 200, baseline.text
    run = client.post(f"/entities/{entity_id}/scrutiny-run?period_start=2025-04-01&period_end=2026-03-31", headers=headers)
    assert run.status_code == 200, run.text
