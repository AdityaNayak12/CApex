from datetime import date
from decimal import Decimal

from app.auth.security import hash_password
from app.db.models import AuditException, Entity, Organization, User
from app.audit.planning import Engagement
from app.audit.evidence import EvidenceFile, EvidenceLink


def _user(db, email, org, role="preparer"):
    row = User(email=email, organization_id=org.id, role=role, hashed_password=hash_password("password-123"), email_verified=True)
    db.add(row)
    db.flush()
    return row


def test_findings_api_lists_and_transitions_with_evidence_scope(db_session_fixture):
    # The shared fixture exposes the SQLAlchemy connection through the app override;
    # use its configured session factory through the app dependency in the test setup.
    from conftest import TestingSessionLocal
    db = TestingSessionLocal()
    org = Organization(name="Firm")
    db.add(org)
    db.flush()
    user = _user(db, "auditor@example.com", org, "preparer")
    assignee = _user(db, "reviewer@example.com", org, "manager")
    entity = Entity(organization_id=org.id, name="Client", materiality_threshold=Decimal("100"))
    db.add(entity)
    db.flush()
    engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    db.add(engagement)
    db.flush()
    finding = AuditException(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                             rule_name="analytics_mapping", rule_id="ANALYTICS-MAPPING", rule_version="analytics-v1", severity="warning", message="mapping",
                             explanation="Unmapped account", suggested_action="Review mapping", status="open",
                             fingerprint="a" * 64, source_reference={"dataset_fingerprint": "d" * 64},
                             assignee_id=assignee.id, auditor_notes="Keep this note")
    db.add(finding)
    stale = AuditException(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31),
                           rule_name="FOR-MANUAL", severity="warning", message="stale manual",
                           status="open", source_reference={"source_document_id": "DOC-STALE"})
    db.add(stale)
    db.flush()
    evidence = EvidenceFile(organization_id=org.id, engagement_id=engagement.id, name="support.pdf", created_by_user_id=user.id)
    db.add(evidence)
    db.flush()
    db.add(EvidenceLink(organization_id=org.id, engagement_id=engagement.id, evidence_file_id=evidence.id,
                        target_type="exception", target_id=finding.id, created_by_user_id=user.id))
    db.commit()
    from app.main import app
    from fastapi.testclient import TestClient
    from app.auth.security import create_access_token
    token = create_access_token(user.id, org.id)
    response = TestClient(app).get(f"/engagements/{engagement.id}/findings", headers={"Authorization": f"Bearer {token}"})
    assert response.status_code == 200
    assert response.json()[0]["rule_name"] == "ANALYTICS-MAPPING"
    assert all(row["id"] != stale.id for row in response.json())
    assert response.json()[0]["evidence_refs"]

    invalid = TestClient(app).patch(
        f"/engagements/{engagement.id}/findings/{finding.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "resolved"},
    )
    assert invalid.status_code == 422

    updated = TestClient(app).patch(
        f"/engagements/{engagement.id}/findings/{finding.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "investigating"},
    )
    assert updated.status_code == 200
    assert updated.json()["status"] == "investigating"
    assert updated.json()["assignee_id"] == assignee.id
    assert updated.json()["auditor_notes"] == "Keep this note"

    stale_update = TestClient(app).patch(
        f"/engagements/{engagement.id}/findings/{stale.id}",
        headers={"Authorization": f"Bearer {token}"},
        json={"status": "investigating"},
    )
    assert stale_update.status_code == 404


def test_correction_request_lists_only_unresolved_and_exports_xlsx(db_session_fixture):
    import io
    import openpyxl
    from conftest import TestingSessionLocal
    from fastapi.testclient import TestClient
    from app.auth.security import create_access_token
    from app.main import app
    db = TestingSessionLocal()
    org = Organization(name="Firm CR")
    db.add(org)
    db.flush()
    user = _user(db, "cr-auditor@example.com", org, "preparer")
    client_user = _user(db, "cr-client@example.com", org, "client")
    entity = Entity(organization_id=org.id, name="Client CR", materiality_threshold=Decimal("100"))
    db.add(entity)
    db.flush()
    engagement = Engagement(organization_id=org.id, entity_id=entity.id, name="FY25", period_start=date(2025, 4, 1), period_end=date(2026, 3, 31))
    db.add(engagement)
    db.flush()

    def finding(code, state, action):
        row = AuditException(entity_id=entity.id, period_start=date(2025, 4, 1), period_end=date(2026, 3, 31), rule_name=code, rule_id=code,
                             rule_version="analytics-v1", severity="warning", message=f"{code} issue", suggested_action=action, status=state,
                             journal_refs=[41, 42], fingerprint=code.ljust(64, "0"))
        db.add(row)
        db.flush()
        return row

    open_row = finding("ANALYTICS-VARIANCE", "open", "Explain the movement")
    finding("ANALYTICS-VARIANCE", "resolved", "Already done")
    db.commit()

    http = TestClient(app)
    auth = {"Authorization": f"Bearer {create_access_token(user.id, org.id)}"}
    listed = http.get(f"/engagements/{engagement.id}/findings/correction-request?format=json", headers=auth)
    assert listed.status_code == 200
    assert [item["finding_id"] for item in listed.json()] == [open_row.id]
    assert listed.json()[0]["correction"] == "Explain the movement" and listed.json()[0]["vouchers"] == "41, 42"

    none = http.get(f"/engagements/{engagement.id}/findings/correction-request?format=json&ids=999999", headers=auth)
    assert none.json() == []

    exported = http.get(f"/engagements/{engagement.id}/findings/correction-request", headers=auth)
    assert exported.status_code == 200 and "spreadsheetml" in exported.headers["content-type"]
    sheet = openpyxl.load_workbook(io.BytesIO(exported.content)).active
    assert "Client CR" in sheet["A1"].value and sheet["B5"].value == f"F-{open_row.id}" and sheet.max_row == 5
    assert sheet["I4"].value == "Documents to provide" and sheet["H5"].value == "Explain the movement"

    denied = http.get(f"/engagements/{engagement.id}/findings/correction-request", headers={"Authorization": f"Bearer {create_access_token(client_user.id, org.id)}"})
    assert denied.status_code == 403
