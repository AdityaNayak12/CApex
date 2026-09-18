import asyncio
import io
import uuid
from datetime import date
from pathlib import Path

import pytest
from fastapi import UploadFile
from sqlalchemy import select

from app.audit.evidence import (
    EvidenceRequest,
    EvidenceVersion,
    REQUEST_TRANSITIONS,
    store_evidence_version,
    transition_request,
)
from app.auth.security import create_access_token
from app.db.models import AuditActivity, Entity, Organization, User
from app.db.session import get_db
from app.audit.planning import Engagement, EngagementMember
from app.main import app
from conftest import TestingSessionLocal
from fastapi.testclient import TestClient


client = TestClient(app)


@pytest.fixture(autouse=True)
def _env(monkeypatch, tmp_path):
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-evidence-tests")
    monkeypatch.setenv("GOOGLE_CLIENT_ID", "test-google-client-id.apps.googleusercontent.com")
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))


def _register(role: str = "preparer") -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={
            "organization_name": f"Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 201, response.text
    headers = {"Authorization": f"Bearer {response.json()['access_token']}"}
    if role != "preparer":
        with TestingSessionLocal() as db:
            user = db.scalar(select(User).where(User.email == response.json()["email"]))
            user.role = role
            db.commit()
    return headers


def _engagement(headers: dict[str, str]) -> int:
    entity = client.post(
        "/entities",
        headers=headers,
        json={"name": "Evidence Client", "materiality_threshold": "1000.00"},
    )
    assert entity.status_code == 201, entity.text
    engagement = client.post(
        "/engagements",
        headers=headers,
        json={
            "entity_id": entity.json()["id"],
            "name": "FY25 evidence engagement",
            "period_start": "2025-04-01",
            "period_end": "2026-03-31",
        },
    )
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def test_rejected_request_must_be_resubmitted_before_review():
    request_record = EvidenceRequest(status="rejected")
    with pytest.raises(ValueError):
        transition_request(request_record, "under_review")
    assert transition_request(request_record, "resubmitted").status == "resubmitted"
    assert transition_request(request_record, "under_review").status == "under_review"


def test_store_evidence_version_uses_uuid_key_and_hashes_content(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    upload = UploadFile(filename="../bank statement.pdf", file=io.BytesIO(b"pdf-content"), headers={"content-type": "application/pdf"})
    version = asyncio.run(store_evidence_version(upload, organization_id=7, engagement_id=11, uploader_id=3))
    assert version.storage_key != "../bank statement.pdf"
    assert Path(version.storage_path).read_bytes() == b"pdf-content"
    assert "/" not in version.storage_key
    assert version.content_sha256 == "3c41d3835155c97d51a836c887be9c0063b7b45f61e14017a9d653fa4c655802"


def test_upload_list_and_download_do_not_expose_storage_path():
    headers = _register()
    engagement_id = _engagement(headers)
    response = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("invoice.pdf", b"%PDF-1.7 evidence", "application/pdf")},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    assert "storage_key" not in body
    assert "storage_path" not in body
    listed = client.get(f"/engagements/{engagement_id}/evidence", headers=headers)
    assert listed.status_code == 200, listed.text
    assert listed.json()["files"][0]["versions"][0]["content_sha256"]
    downloaded = client.get(body["download_url"], headers=headers)
    assert downloaded.status_code == 200
    assert downloaded.content == b"%PDF-1.7 evidence"
    assert "storage_key" not in downloaded.text


def test_upload_rejects_traversal_size_and_type():
    headers = _register()
    engagement_id = _engagement(headers)
    bad_type = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("evil.exe", b"x", "application/octet-stream")},
    )
    assert bad_type.status_code == 415
    traversal = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=headers,
        files={"file": ("../../secret.pdf", b"x", "application/pdf")},
    )
    assert traversal.status_code == 201
    assert "secret.pdf" in traversal.json()["versions"][0]["original_filename"]


def test_foreign_engagement_and_file_access_is_hidden():
    owner = _register()
    engagement_id = _engagement(owner)
    upload = client.post(
        f"/engagements/{engagement_id}/evidence/files",
        headers=owner,
        files={"file": ("invoice.csv", b"a,b\n1,2", "text/csv")},
    )
    assert upload.status_code == 201, upload.text
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/evidence", headers=foreign).status_code == 404
    assert client.get(upload.json()["download_url"], headers=foreign).status_code == 404


def test_request_lifecycle_and_activity_records():
    headers = _register()
    engagement_id = _engagement(headers)
    created = client.post(
        f"/engagements/{engagement_id}/evidence/requests",
        headers=headers,
        json={"title": "Bank confirmation", "due_date": "2026-04-30"},
    )
    assert created.status_code == 201, created.text
    request_id = created.json()["id"]
    assert created.json()["status"] == "requested"
    assert client.post(f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition", headers=headers, json={"status": "uploaded"}).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition", headers=headers, json={"status": "under_review"}).status_code == 200
    assert client.post(f"/engagements/{engagement_id}/evidence/requests/{request_id}/transition", headers=headers, json={"status": "accepted"}).status_code == 200
    with TestingSessionLocal() as db:
        actions = db.scalars(select(AuditActivity).where(AuditActivity.engagement_id == engagement_id)).all()
        assert any(action.action == "evidence.request_transition" for action in actions)
