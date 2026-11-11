import uuid

from fastapi.testclient import TestClient

from app.auth.security import create_access_token, hash_password
from app.db.models import User
from app.main import app
from conftest import TestingSessionLocal, job_result
from test_api_integration import _strict_fixture_bytes


client = TestClient(app)


def _register(role: str = "preparer") -> tuple[dict[str, str], dict]:
    response = client.post(
        "/auth/register",
        json={
            "organization_name": f"Journey Firm {uuid.uuid4().hex}",
            "email": f"{uuid.uuid4().hex}@example.com",
            "password": "Password123!",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    headers = {"Authorization": f"Bearer {body['access_token']}"}
    with TestingSessionLocal() as db:
        user = db.get(User, body["user_id"])
        user.role = role
        db.commit()
    return headers, {**body, "role": role}


def _same_org_user(owner: dict, role: str) -> tuple[dict[str, str], int]:
    with TestingSessionLocal() as db:
        user = User(
            organization_id=owner["organization_id"],
            email=f"{uuid.uuid4().hex}@example.com",
            hashed_password=hash_password("Password123!"),
            role=role,
            email_verified=True,
        )
        db.add(user)
        db.flush()
        token = create_access_token(user.id, user.organization_id)
        user_id = user.id
        db.commit()
    return {"Authorization": f"Bearer {token}"}, user_id


def _assert_ok(response, expected: int = 200):
    assert response.status_code == expected, response.text
    return response.json()


def test_complete_audit_journey_is_scoped_and_partner_issued(tmp_path, monkeypatch):
    monkeypatch.setenv("EVIDENCE_STORAGE_ROOT", str(tmp_path))
    preparer_headers, owner = _register()
    admin_headers, _ = _same_org_user(owner, "admin")
    partner_headers, partner_id = _same_org_user(owner, "partner")
    manager_headers, manager_id = _same_org_user(owner, "manager")
    foreign_headers, _ = _register()

    entity = _assert_ok(
        client.post(
            "/entities",
            headers=preparer_headers,
            json={"name": "Journey Client", "materiality_threshold": "1000", "rule_pack": "forensic_v1"},
        ),
        201,
    )
    entity_id = entity["id"]
    imported = _assert_ok(
        client.post(
            f"/entities/{entity_id}/upload",
            headers=preparer_headers,
            files={"file": ("sample_tally_export.xml", _strict_fixture_bytes("sample_tally_export.xml"), "text/xml")},
        )
    )
    assert imported["status"] == "ACTIVE"
    assert imported["readiness"] == "READY"
    assert imported["dataset_fingerprint"]

    engagement = _assert_ok(
        client.post(
            "/engagements",
            headers=preparer_headers,
            json={
                "entity_id": entity_id,
                "name": "FY25 complete audit",
                "period_start": "2025-04-01",
                "period_end": "2026-03-31",
            },
        ),
        201,
    )
    engagement_id = engagement["id"]
    assert client.get(f"/engagements/{engagement_id}", headers=foreign_headers).status_code == 404

    _assert_ok(client.post(f"/engagements/{engagement_id}/planning/prepare", headers=preparer_headers))
    _assert_ok(client.post(f"/engagements/{engagement_id}/planning/submit", headers=preparer_headers))
    assert client.post(f"/engagements/{engagement_id}/planning/approve", headers=preparer_headers).status_code == 403
    assert _assert_ok(client.post(f"/engagements/{engagement_id}/planning/approve", headers=partner_headers))["status"] == "approved"

    questionnaire = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/controls/questionnaires",
            headers=manager_headers,
            json={"title": "Financial close controls"},
        ),
        201,
    )
    control = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/controls/questionnaires/{questionnaire['id']}/controls",
            headers=preparer_headers,
            json={"code": "CLOSE-001", "title": "Review manual journal entries", "frequency": "monthly"},
        ),
        201,
    )
    control_test = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/controls/{control['id']}/tests",
            headers=preparer_headers,
            json={"procedure": "Inspect the monthly close review evidence", "result": "passed", "sample_size": 3},
        ),
        201,
    )
    assert control_test["result"] == "passed"
    deficiency = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/controls/{control['id']}/deficiencies",
            headers=preparer_headers,
            json={"title": "Close review evidence was incomplete", "severity": "moderate", "remediation_plan": "Add a signed review checklist"},
        ),
        201,
    )
    assert deficiency["status"] == "open"
    review_point = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/review-queue",
            headers=manager_headers,
            json={
                "title": "Resolve close review deficiency",
                "description": "The partner sign-off is blocked until the deficiency is remediated.",
                "source_type": "control_deficiency",
                "source_id": deficiency["id"],
                "priority": "high",
                "blocking": True,
                "assigned_to_user_id": manager_id,
            },
        ),
        201,
    )
    assert review_point["status"] == "open"
    assert client.patch(
        f"/engagements/{engagement_id}/review-queue/{review_point['id']}",
        headers=preparer_headers,
        json={"status": "open"},
    ).status_code == 403
    assert client.post(f"/engagements/{engagement_id}/approve", headers=manager_headers).status_code == 403
    assert client.post(f"/engagements/{engagement_id}/approve", headers=admin_headers).status_code == 409
    assert client.post(f"/engagements/{engagement_id}/approve", headers=partner_headers).status_code == 409
    _assert_ok(
        client.patch(
            f"/engagements/{engagement_id}/review-queue/{review_point['id']}",
            headers=preparer_headers,
            json={"status": "in_progress"},
        )
    )
    resolved_review_point = _assert_ok(
        client.patch(
            f"/engagements/{engagement_id}/review-queue/{review_point['id']}",
            headers=preparer_headers,
            json={"status": "resolved", "resolution": "Checklist owner assigned and evidence refreshed."},
        )
    )
    assert resolved_review_point["status"] == "resolved"
    assert _assert_ok(
        client.patch(
            f"/engagements/{engagement_id}/controls/deficiencies/{deficiency['id']}",
            headers=preparer_headers,
            json={"status": "remediated", "remediation_plan": "Signed monthly close checklist retained."},
        )
    )["status"] == "remediated"
    assert client.post(f"/engagements/{engagement_id}/approve", headers=manager_headers).status_code == 403
    assert _assert_ok(client.post(f"/engagements/{engagement_id}/approve", headers=partner_headers))["status"] == "approved"

    request = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/evidence/requests",
            headers=preparer_headers,
            json={"title": "Signed engagement support"},
        ),
        201,
    )
    uploaded = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/evidence/requests/{request['id']}/upload",
            headers=preparer_headers,
            files={"file": ("support.pdf", b"%PDF-1.7 journey evidence", "application/pdf")},
        ),
        201,
    )
    file_id = uploaded["id"]
    evidence_version_id = uploaded["versions"][0]["id"]
    _assert_ok(client.post(f"/engagements/{engagement_id}/evidence/requests/{request['id']}/transition", headers=preparer_headers, json={"status": "under_review"}))
    accepted = _assert_ok(client.post(f"/engagements/{engagement_id}/evidence/requests/{request['id']}/transition", headers=preparer_headers, json={"status": "accepted"}))
    assert accepted["status"] == "accepted"
    assert client.get(f"/engagements/{engagement_id}/evidence", headers=foreign_headers).status_code == 404

    scrutiny = job_result(
        client,
        client.post(
            f"/entities/{entity_id}/scrutiny-run",
            headers=preparer_headers,
            params={"period_start": "2025-04-01", "period_end": "2026-03-31", "engagement_id": engagement_id},
        ),
        preparer_headers,
    )
    assert scrutiny["status"] == "success"
    findings = _assert_ok(client.get(f"/engagements/{engagement_id}/findings", headers=preparer_headers))
    assert findings
    finding = findings[0]
    assert finding["entity_id"] == entity_id
    for index, row in enumerate(findings):
        investigating = _assert_ok(
            client.patch(
                f"/engagements/{engagement_id}/findings/{row['id']}",
                headers=preparer_headers,
                json={"status": "investigating", "assignee_id": manager_id if index == 0 else None},
            )
        )
        assert investigating["status"] == "investigating"
        resolved = _assert_ok(
            client.patch(
                f"/engagements/{engagement_id}/findings/{row['id']}",
                headers=preparer_headers,
                json={"status": "resolved", "auditor_notes": "Supported and cleared", "resolution_metadata": {"evidence_version_id": evidence_version_id}},
            )
        )
        assert resolved["status"] == "resolved"
    linked = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/evidence/files/{file_id}/links",
            headers=preparer_headers,
            json={"target_type": "exception", "target_id": finding["id"]},
        ),
        201,
    )
    assert linked["target_id"] == finding["id"]

    reconciliation = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/reconciliations",
            headers=preparer_headers,
            json={
                "kind": "gst_2b_purchases",
                "idempotency_key": "journey-gst-1",
                "source_rows": [{"row_id": "gst-1", "invoice_number": "INV-1", "amount": "100"}],
                "book_rows": [{"row_id": "book-1", "invoice_number": "INV-1", "amount": "100"}],
            },
        ),
        201,
    )
    assert reconciliation["status"] == "matched"
    reconciliation_id = reconciliation["id"]
    _assert_ok(client.patch(f"/engagements/{engagement_id}/reconciliations/{reconciliation_id}", headers=preparer_headers, json={"status": "reviewed"}))
    assert client.patch(f"/engagements/{engagement_id}/reconciliations/{reconciliation_id}", headers=manager_headers, json={"status": "approved"}).status_code == 403
    assert _assert_ok(client.patch(f"/engagements/{engagement_id}/reconciliations/{reconciliation_id}", headers=partner_headers, json={"status": "approved"}))["status"] == "approved"

    workpaper = _assert_ok(
        client.post(
            f"/engagements/{engagement_id}/workpapers",
            headers=preparer_headers,
            json={"workpaper_type": "findings_summary"},
        ),
        201,
    )
    assert workpaper["status"] == "draft"
    workpaper_id = workpaper["id"]
    assert _assert_ok(client.patch(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=preparer_headers, json={"status": "prepared"}))["status"] == "prepared"
    assert client.patch(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=preparer_headers, json={"status": "manager_review"}).status_code == 403
    assert _assert_ok(client.patch(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=manager_headers, json={"status": "manager_review"}))["status"] == "manager_review"
    assert _assert_ok(client.patch(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=partner_headers, json={"status": "partner_review"}))["status"] == "partner_review"
    assert _assert_ok(client.patch(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=partner_headers, json={"status": "approved"}))["status"] == "approved"
    assert _assert_ok(client.get(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=preparer_headers))["status"] == "approved"

    pack = _assert_ok(client.post(f"/engagements/{engagement_id}/audit-packs", headers=partner_headers), 201)
    assert pack["status"] == "draft"
    assert client.patch(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/opinion", headers=admin_headers, json={"opinion_type": "qualified"}).status_code == 403
    assert client.patch(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/opinion", headers=manager_headers, json={"opinion_type": "qualified"}).status_code == 403
    _assert_ok(client.patch(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/opinion", headers=partner_headers, json={"opinion_type": "qualified", "metadata": {"basis": "Partner-authored"}}))
    assert client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/approve", headers=admin_headers).status_code == 403
    assert client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/approve", headers=manager_headers).status_code == 403
    approved = _assert_ok(client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/approve", headers=partner_headers))
    assert client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/issue", headers=admin_headers).status_code == 403
    issued = _assert_ok(client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/issue", headers=partner_headers))
    assert client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/lock", headers=admin_headers).status_code == 403
    locked_pack = _assert_ok(client.post(f"/engagements/{engagement_id}/audit-packs/{pack['id']}/lock", headers=partner_headers))
    assert approved["partner_approved_by_user_id"] == partner_id
    assert issued["status"] == "issued"
    assert issued["opinion_type"] == "qualified"
    assert issued["engagement_id"] == engagement_id
    assert locked_pack["status"] == "locked"
    assert client.post(f"/engagements/{engagement_id}/lock", headers=manager_headers).status_code == 403
    locked_engagement = _assert_ok(client.post(f"/engagements/{engagement_id}/lock", headers=partner_headers))
    assert locked_engagement["status"] == "locked"
    assert _assert_ok(client.get(f"/engagements/{engagement_id}/workpapers/{workpaper_id}", headers=preparer_headers))["status"] == "approved"
    assert _assert_ok(client.get(f"/engagements/{engagement_id}/audit-packs/{pack['id']}", headers=partner_headers))["status"] == "locked"
    assert client.get(f"/engagements/{engagement_id}/audit-packs/{pack['id']}", headers=foreign_headers).status_code == 404
