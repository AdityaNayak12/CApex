import io
import uuid

from fastapi.testclient import TestClient
from sqlalchemy import select

from app.auth.security import create_access_token, hash_password
from app.db.models import User
from app.main import app
from conftest import TestingSessionLocal


client = TestClient(app)


def _register() -> dict[str, str]:
    response = client.post(
        "/auth/register",
        json={
            "organization_name": f"Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 201, response.text
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


def _entity_and_engagement(headers):
    entity = client.post("/entities", headers=headers, json={"name": "Client", "materiality_threshold": "100"})
    assert entity.status_code == 201, entity.text
    engagement = client.post(
        "/engagements",
        headers=headers,
        json={"entity_id": entity.json()["id"], "name": "FY25", "period_start": "2025-04-01", "period_end": "2026-03-31"},
    )
    assert engagement.status_code == 201, engagement.text
    return engagement.json()["id"]


def test_reconciliation_api_is_scoped_conserved_and_idempotent():
    headers = _register()
    engagement_id = _entity_and_engagement(headers)
    payload = {
        "kind": "gst_2b_purchases",
        "idempotency_key": "gst-import-1",
        "source_rows": [{"row_id": "2b-1", "invoice_number": "INV-1", "amount": "100"}],
        "book_rows": [{"row_id": "book-1", "invoice_number": "inv-1", "amount": "100"}],
    }
    created = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["status"] == "matched"
    assert body["source_total"] == "100.00"
    assert body["source_total"] == body["matched_total"]
    assert body["conservation_ok"] is True
    repeated = client.post(f"/engagements/{engagement_id}/reconciliations", headers=headers, json=payload)
    assert repeated.status_code == 200, repeated.text
    assert repeated.json()["id"] == body["id"]
    listed = client.get(f"/engagements/{engagement_id}/reconciliations", headers=headers)
    assert listed.status_code == 200
    assert len(listed.json()) == 1


def test_reconciliation_api_rejects_foreign_engagement_and_keeps_pdf_opaque():
    owner = _register()
    engagement_id = _entity_and_engagement(owner)
    foreign = _register()
    assert client.get(f"/engagements/{engagement_id}/reconciliations", headers=foreign).status_code == 404
    pdf = client.post(
        f"/engagements/{engagement_id}/reconciliations/import",
        headers=owner,
        data={"kind": "tds_26as"},
        files={"file": ("statement.pdf", b"%PDF-not-extracted", "application/pdf")},
    )
    assert pdf.status_code == 201, pdf.text
    assert pdf.json()["status"] == "imported"
    assert pdf.json()["sources"][0]["evidence_reference"]["extraction"] == "not_performed"
    assert pdf.json()["sources"][0]["rows"] == []

